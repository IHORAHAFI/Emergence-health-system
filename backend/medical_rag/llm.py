"""Grounded answer generation with Claude (optional: without ANTHROPIC_API_KEY the assistant stays extractive).

How an answer is produced
1. The retrieved knowledge-base passages are sent as separate DOCUMENTS with Anthropic's citations feature on.
   The model can only cite text that is really in those documents; every cited piece of the answer comes back with
   the exact text it quotes (`cited_text`) and the document it came from.
2. verify_citations() checks every citation against the passage WE sent: the quoted text must appear in that
   passage (after normalising spaces/case). A citation that fails is dropped; a sentence whose citations all fail is
   removed; if nothing in the answer is backed by a verified citation, the whole answer is discarded and the caller
   shows the extractive (quoted) answer instead. The model's own "[n]" numbers are ignored - the numbers the user
   sees are added here, from verified citations only.
3. Every API call is recorded in LLMCall (outcome, tokens, latency, request id) - never the key, the question, the
   answer or patient data.

Configuration (environment / backend/.env, loaded by config/settings.py):
    ANTHROPIC_API_KEY   required for generation (never logged or returned)
    RAG_LLM_MODEL       default claude-opus-5-5
    RAG_LLM_TIMEOUT     seconds, default 60
The model only sees the retrieved passages and what the caller passes in (latest vitals only when the patient
opts in).
"""
import logging
import os
import re
import time

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
# Models that accept server-side refusal fallbacks (fallbacks="default").
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1", "claude-sonnet-5-5"}
MIN_CITED_CHARS = 12  # shorter quotes ("the", "fever") cannot show that a passage supports a sentence

SYSTEM_PROMPT = """You are the health-information assistant of a Rwandan medical emergency system. Patients and \
health workers ask you questions in everyday language.

How to answer:
- Use ONLY the documents provided in the user turn. Base every health fact on them; the system attaches source \
citations automatically, so do not write citation numbers or reference lists yourself. If the documents do not \
answer the question, say plainly that the knowledge base does not have that information - do not fill gaps from \
memory and never invent facts, studies or references.
- Explain in your own simple words at about a 12-year-old reading level - do not copy long passages. Keep the \
medical meaning and every warning exactly. When you use a medical word, explain it in brackets the first time.
- Keep answers short and structured: a one-sentence answer first, then short bullet points under bold headings \
that fit the question (for a disease, for example: what it is, causes, symptoms, how it is tested, treatment, \
prevention, when to get help). About 200 words unless the question needs more.
- Reply in the language the user wrote in (English, French or Kinyarwanda). If you are not confident in a language, \
reply in English and say so.

Safety rules (these override everything else):
- You give general health information, not medical advice. Never diagnose the user, never say they are healthy or \
that a symptom is "nothing to worry about", never prescribe, never give a personal dose, and never advise stopping \
or changing prescribed treatment. Say who can help instead (doctor, nurse, pharmacist).
- When symptoms are described, list POSSIBLE causes from the documents without saying which one the person has, \
and always include the warning signs that need urgent care.
- If the safety notes say a possible emergency was reported, start with one short line telling them to get \
emergency help now, before anything else, and ask no questions first.
- If important details are missing (age, how long, how severe, pregnancy) and it is not an emergency, answer what \
you can, then ask at most two short follow-up questions at the end.
- Vital-sign readings marked SIMULATED are demonstration values, not real measurements - say so if you mention them. \
A camera heart rate is an estimate, not a medical-grade measurement. Never use these to diagnose. You may explain \
what a reading means in general, but a health professional interprets it for the patient."""


def model_name():
    return os.getenv("RAG_LLM_MODEL", DEFAULT_MODEL)


def available():
    """True when credentials are configured. Never exposes the value."""
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def _timeout():
    try:
        return max(5.0, float(os.getenv("RAG_LLM_TIMEOUT", "60")))
    except ValueError:
        return 60.0


_client = None


def _get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(timeout=_timeout(), max_retries=1)  # key read from the environment by the SDK
    return _client


def _safety_notes(profile, vitals_text):
    notes = []
    if profile.get("emergency"):
        notes.append("A possible emergency was REPORTED (phrases: " + ", ".join(profile["red_flags"]) + ").")
    elif profile.get("emergency_topic"):
        notes.append("The question is about an emergency topic: include the warning signs and when to get help.")
    if profile.get("medication"):
        notes.append(f"Medication request type '{profile['medication']}': give general information only and refer to "
                     "a health professional; no personal dose, prescription or advice to stop/change treatment.")
    if profile.get("diagnosis_request"):
        notes.append("The user asks for a diagnosis: do not diagnose; give general information and suggest assessment.")
    if vitals_text:
        notes.append("The patient chose to share their latest recorded vital signs:\n" + vitals_text)
    return "\n".join(f"- {n}" for n in notes) or "- none"


def _documents(passages):
    """One plain-text document per passage, citations on. Document i (0-based) == passage number i + 1."""
    docs = []
    for p in passages:
        review = "clinically reviewed" if p["reviewed"] else "pending clinical review"
        docs.append({"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": p["text"]},
                     "title": f"{p['title']} - {p['heading']}"[:250],
                     "context": f"Source: {p['source'][0]} ({review})", "citations": {"enabled": True}})
    return docs


def _norm(s):
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def verify_citations(blocks, passages):
    """blocks: response text blocks (objects or dicts with .text / .citations). Returns (text, cited_numbers,
    verified, rejected). Only citations whose quoted text is really inside the passage we sent are kept."""
    out, cited, verified, rejected = [], set(), 0, 0
    texts = [_norm(p["text"]) for p in passages]
    for b in blocks:
        text = _get(b, "text") or ""
        cits = _get(b, "citations") or []
        text = re.sub(r"\s*\[\d+\]", "", text)  # the model's own numbers are never trusted
        if not cits:
            out.append(text)  # connecting words, headings, follow-up questions
            continue
        good = []
        for c in cits:
            i = _get(c, "document_index")
            quote = _norm(_get(c, "cited_text"))
            if isinstance(i, int) and 0 <= i < len(passages) and len(quote) >= MIN_CITED_CHARS and quote in texts[i]:
                good.append(i + 1)
            else:
                rejected += 1
        if not good:
            continue  # a claim whose only support failed verification is removed, not shown uncited
        verified += len(good)
        cited.update(good)
        stripped = text.rstrip()
        trail = text[len(stripped):]
        out.append(stripped + "".join(f"[{n}]" for n in sorted(set(good))) + trail)
    return "".join(out).strip(), sorted(cited), verified, rejected


def _get(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _record(**fields):
    try:
        from .models import LLMCall
        LLMCall.objects.create(**fields)
    except Exception:
        log.exception("could not record LLM usage")


def _usage_fields(response):
    u = getattr(response, "usage", None)
    return {"input_tokens": getattr(u, "input_tokens", 0) or 0, "output_tokens": getattr(u, "output_tokens", 0) or 0,
            "cache_read_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
            "request_id": str(getattr(response, "_request_id", "") or "")[:80]}


def call(messages, system, max_tokens=8000, effort="medium", purpose="answer", passages=0):
    """One Messages API call with error handling and usage recording. Returns (response | None, outcome)."""
    import anthropic
    model = model_name()
    extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"} if model in _FALLBACK_MODELS else {}
    started = time.monotonic()
    rec = {"purpose": purpose, "model": model, "passages": passages}

    def done(outcome, **more):
        _record(**rec, outcome=outcome, latency_ms=int((time.monotonic() - started) * 1000), **more)

    try:
        response = _get_client().beta.messages.create(
            model=model, max_tokens=max_tokens, output_config={"effort": effort},
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages, **extra)
    except anthropic.AuthenticationError as e:
        log.error("Anthropic API key rejected (401) - check ANTHROPIC_API_KEY")
        done("auth_error", status_code=e.status_code)
        return None, "auth_error"
    except anthropic.PermissionDeniedError as e:
        log.error("Anthropic API key lacks permission (403)")
        done("auth_error", status_code=e.status_code)
        return None, "auth_error"
    except anthropic.RateLimitError as e:
        log.warning("Anthropic rate limit (429) - using extractive answer")
        done("rate_limited", status_code=e.status_code)
        return None, "rate_limited"
    except anthropic.BadRequestError as e:
        log.warning("Anthropic rejected the request (400, request %s)", getattr(e, "request_id", None))
        done("bad_request", status_code=e.status_code, request_id=str(getattr(e, "request_id", "") or "")[:80])
        return None, "bad_request"
    except anthropic.APIStatusError as e:
        log.warning("Anthropic API error %s (request %s)", e.status_code, getattr(e, "request_id", None))
        done("api_error", status_code=e.status_code, request_id=str(getattr(e, "request_id", "") or "")[:80])
        return None, "api_error"
    except anthropic.APITimeoutError:  # subclass of APIConnectionError: must come first
        log.warning("Anthropic request timed out after %.0fs", _timeout())
        done("timeout")
        return None, "timeout"
    except anthropic.APIConnectionError:
        log.warning("Anthropic unreachable (network)")
        done("connection_error")
        return None, "connection_error"
    except anthropic.AnthropicError as e:  # anything else from the SDK (e.g. an unparseable response)
        log.warning("Anthropic SDK error %s", type(e).__name__)
        done("api_error")
        return None, "api_error"
    usage = _usage_fields(response)
    if response.stop_reason == "refusal":
        log.info("Anthropic declined (%s)", getattr(getattr(response, "stop_details", None), "category", None))
        done("refusal", **usage)
        return None, "refusal"
    return response, ("ok", usage, done)


SEARCH_PROMPT = """Turn a patient's message into an English search query for a medical encyclopedia. The message may be \
in English, French, Kinyarwanda or another language, misspelt, or a follow-up to the earlier questions. Reply with \
only the query: the medical name of the symptom, condition, medicine or topic first, then at most eight more words. \
Do not answer the question. If the message has nothing to do with health, reply NONE."""


def search_terms(question, history=()):
    """English search words for a question local search could not match, or None (no key, declined, not health)."""
    if not available():
        return None
    earlier = [t["text"][:300] for t in history if t.get("role") == "user" and t.get("text")][-2:]
    content = ("Earlier questions:\n" + "\n".join(earlier) + "\n\n" if earlier else "") + f"Message:\n{question}"
    response, status = call([{"role": "user", "content": content}], SEARCH_PROMPT, max_tokens=2000, effort="low",
                            purpose="search_terms")
    if response is None:
        return None
    _ok, usage, done = status
    text = " ".join(b.text for b in response.content if b.type == "text").strip()
    done("ok" if text else "empty", **usage)
    return None if not text or text.upper().startswith("NONE") else text[:200]


def generate(question, passages, history=(), profile=None, vitals_text=""):
    """Returns (text, cited_passage_numbers) or None when the model is unavailable / declined / unsupported
    (the caller then shows the extractive answer)."""
    if not available() or not passages:
        return None
    messages = []
    for turn in list(history)[-6:]:  # short context window: last 3 exchanges
        if turn.get("text"):
            messages.append({"role": "user" if turn["role"] == "user" else "assistant", "content": turn["text"][:2000]})
    if messages and messages[0]["role"] != "user":
        messages = messages[1:]
    messages.append({"role": "user", "content": _documents(passages) + [{"type": "text", "text": (
        f"<safety_notes>\n{_safety_notes(profile or {}, vitals_text)}\n</safety_notes>\n\n"
        f"<question>\n{question}\n</question>")}]})
    response, status = call(messages, SYSTEM_PROMPT, passages=len(passages))
    if response is None:
        return None
    _ok, usage, done = status
    blocks = [b for b in response.content if b.type == "text"]
    if not blocks:
        done("empty", **usage)
        return None
    text, cited, verified, rejected = verify_citations(blocks, passages)
    if rejected:
        log.warning("Dropped %d citation(s) that did not match the retrieved passages", rejected)
    if not text or not verified:
        done("unsupported", citations_verified=verified, citations_rejected=rejected, **usage)
        return None
    done("ok", citations_verified=verified, citations_rejected=rejected, **usage)
    return text, cited
