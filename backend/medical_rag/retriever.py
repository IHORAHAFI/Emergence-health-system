"""
Retrieval-augmented medical information assistant.

Pipeline for every question:
1. Safety check (safety.assess) - emergency phrases, medication/diagnosis requests, language. Runs first, so an
   emergency warning never depends on search quality.
2. Query expansion - everyday words are mapped to medical terms ("sugar" -> diabetes, "high blood pressure" ->
   hypertension) and follow-up questions borrow the topic of the previous turn.
3. Vector search - each knowledge chunk is a TF-IDF vector (word 1-2-grams + character 3-5-grams for spelling
   mistakes); cosine similarity ranks chunks. Runs locally, no external service. The index is rebuilt when
   documents change.
4. Answer - with ANTHROPIC_API_KEY set, Claude writes a cited answer from the retrieved passages only (llm.py).
   Otherwise (or if the model is unreachable) the answer is EXTRACTIVE: it quotes the trusted text itself,
   so it cannot invent facts.

Documents come from KnowledgeDocument / KnowledgeChunk (see ingest.py). If the table is empty it is filled
automatically from the corpus on first use.
"""
import hashlib
import logging
import os
import re
import sys
import threading
from pathlib import Path

from . import conversation, llm, recommendations, safety, wording
from .wording import lay_expand

log = logging.getLogger(__name__)
MIN_SCORE = 0.08
WEAK = 0.3  # below this the best page only shares a side word with the question: better to say "not found"
RELATED = 0.55  # other pages must score at least this share of the best page
DISCLAIMER = ("This is general health information, not a diagnosis or treatment plan. It does not "
              "replace a doctor or emergency services.")

_lock = threading.Lock()
_index = None


def invalidate():
    global _index
    _index = None


def _fingerprint():
    from django.db.models import Count, Max
    from .models import KnowledgeDocument
    agg = KnowledgeDocument.objects.exclude(review_status="retired").aggregate(n=Count("id"), t=Max("updated_at"))
    return (agg["n"], agg["t"])


def _load_chunks():
    from .models import KnowledgeChunk, KnowledgeDocument
    if not KnowledgeDocument.objects.exists():
        from .ingest import ingest
        ingest()
    out = []
    for c in KnowledgeChunk.objects.select_related("document").exclude(document__review_status="retired"):
        d = c.document
        out.append({"id": d.slug, "title": d.title, "heading": c.heading, "text": c.text, "order": c.order,
                    "keywords": d.keywords, "emergency": d.emergency, "source": (d.source_name, d.source_url),
                    "reviewed": d.is_reviewed, "published": d.source_published.isoformat() if d.source_published else None,
                    "version": d.source_version, "summary_version": d.summary_version, "kind": d.kind})
    return out


class Index:
    """Three searches combined: topic names (title + every alias), full text, and letter groups of the names."""

    def __init__(self, fp, chunks):
        import numpy as np
        from sklearn.feature_extraction.text import TfidfVectorizer
        self.fp, self.chunks = fp, chunks
        ids = {}
        for c in chunks:
            ids.setdefault(c["id"], len(ids))
        self.doc_of_chunk = np.array([ids[c["id"]] for c in chunks], dtype=np.int32)
        names, self.doc_of_name, label = [], [], [""] * len(ids)
        for c in chunks:
            d = ids[c["id"]]
            if label[d]:
                continue
            label[d] = f"{c['title']} {c['keywords']}"
            # built-in and corpus notes list loose search words, MedlinePlus lists real names
            own = [c["title"]] + [a for a in re.split(r"[,;]", c["keywords"]) if a.strip()]
            names += own
            self.doc_of_name += [d] * len(own)
        self.doc_of_name = np.array(self.doc_of_name, dtype=np.int32)
        self.local = np.array([0.0] * len(ids))
        for c in chunks:
            self.local[ids[c["id"]]] = (BOOK_BONUS if c["kind"] in ("book", "textbook") else
                                         0.0 if c["id"].startswith("mplus-") else LOCAL_BONUS)
        self.book = self.local == BOOK_BONUS
        self.ids = ids
        self.names = TfidfVectorizer(analyzer=wording.grams, sublinear_tf=True, dtype=np.float32)
        self.names_m = self.names.fit_transform(names)
        self.body = TfidfVectorizer(analyzer=wording.tokens, sublinear_tf=True, dtype=np.float32)
        self.body_m = self.body.fit_transform(f"{c['title']} {c['heading']} {c['keywords']} {c['text']}" for c in chunks)
        self.chars = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, dtype=np.float32)
        self.chars_m = self.chars.fit_transform(label)
        self.idf = {w: float(self.body.idf_[i]) for w, i in self.body.vocabulary_.items()}
        title_words = {w for n in names for w in re.findall(r"[a-z]+", n.lower())}
        self.spelling = wording.SpellingFixer(title_words, set(self.idf) | set(self.names.vocabulary_))

    def rank(self, query, how_it_works=False):
        """One score per chunk."""
        import numpy as np
        n_docs = len(self.local)
        name = np.zeros(n_docs)
        np.maximum.at(name, self.doc_of_name, (self.names_m @ self.names.transform([query]).T).toarray()[:, 0])
        chars = (self.chars_m @ self.chars.transform([query]).T).toarray()[:, 0]
        body = (self.body_m @ self.body.transform([query]).T).toarray()[:, 0]
        doc = W_NAME * name + W_CHARS * chars
        doc = doc + np.where(doc > 0, self.local, 0)
        if how_it_works:  # "how do kidneys work" is answered by the book about the body, not by a kidney disease
            doc = doc + np.where(self.book & (name > 0.5), HOW_BONUS, 0)
        return doc[self.doc_of_chunk] + W_BODY * body

    def coverage(self, question, docs):
        """How much of what was asked is really in the retrieved documents (0..1, rare words count more).
        An everyday phrase counts as found when its medical term is there ("cant poop" -> constipation)."""
        found, total = 0.0, 0.0
        texts = [set(wording.tokens(f"{d['title']} {d['keywords']} {d['heading']} {d['text']}")) for _, d in docs]
        rare = max(self.idf.values(), default=1.0)
        groups, rest = wording.phrases(question)
        if wording.foreign(question):
            rest = [w for w in rest if w in self.idf]  # untranslated French / Kinyarwanda words prove nothing
        for words in groups + [{w} for w in rest]:
            weight = max((self.idf.get(w, rare) for w in words), default=rare) * (2 if len(words) > 1 else 1)
            total += weight
            found += weight * any(words & t for t in texts)
        return found / total if total else 1.0

    def book_about(self, question):
        """Is there a book section named after what the question is about ("what does the liver do" -> Liver)?"""
        m = (self.names_m @ self.names.transform([question]).T).toarray()[:, 0]
        return bool((m[self.book[self.doc_of_name]] > 0.5).any())

    def asked_words(self, question):
        """[(set of words that may answer it, weight)] for every specific thing the question mentions."""
        rare = max(self.idf.values(), default=1.0)
        groups, rest = wording.phrases(question)
        if wording.foreign(question):
            rest = [w for w in rest if w in self.idf]
        return [(g, max((self.idf.get(w, rare) for w in g), default=rare)) for g in groups + [{w} for w in rest]]

    def share(self, asked, doc_id):
        """How much of the question one whole document covers (0..1)."""
        import numpy as np
        total = sum(w for _, w in asked)
        if not total:
            return 1.0
        rows = np.flatnonzero(self.doc_of_chunk == self.ids[doc_id])
        present = set(self.body_m[rows].indices.tolist())  # column numbers of every word in the document
        column = self.body.vocabulary_
        return sum(w for g, w in asked if any(column.get(t, -1) in present for t in g)) / total

    def name_score(self, query):
        """How closely the question matches the NAME of some topic (0..1)."""
        m = (self.names_m @ self.names.transform([query]).T)
        return float(m.max()) if m.nnz else 0.0

    def named_in(self, question, docs):
        """Does the best document's NAME contain a topic word of the question ("my shoulder is sore when ...")?"""
        groups, rest = wording.phrases(question)
        words = set(rest).union(*groups)
        return any(words & set(wording.tokens(f"{d['title']} {d['keywords']}")) for _, d in docs[:1])

    def sections(self, doc_id):
        return [c for c in self.chunks if c["id"] == doc_id]


W_NAME, W_BODY, W_CHARS, LOCAL_BONUS = 1.0, 1.0, 0.3, 0.15
BOOK_BONUS, HOW_BONUS = -0.2, 1.0  # patient pages first, unless the question is how the body works


def _cache_file():
    from django.conf import settings
    return Path(settings.BASE_DIR) / "var" / "assistant_index.joblib"


def _signature(fp):
    """The saved index is used only for exactly these documents and this version of the search code."""
    code = b"".join((Path(__file__).parent / f).read_bytes() for f in ("retriever.py", "wording.py"))
    return f"{fp}|{hashlib.sha256(code).hexdigest()}"


def _load_saved(fp):
    """Building takes seconds (much longer on a small server), so the deploy step saves the index for the web process."""
    try:
        import joblib
        sig, index = joblib.load(_cache_file())
        return index if sig == _signature(fp) else None
    except Exception:
        return None  # missing or from another version: build it


def save_index():
    """Called by ingest_medical_docs after the documents are up to date."""
    import joblib
    index, path = _index_now(), _cache_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    joblib.dump((_signature(index.fp), index), tmp, compress=3)
    os.replace(tmp, path)


def warm():
    """Prepare the index in the background when the chat page opens, so the first answer does not wait for it."""
    if _index is not None or "test" in sys.argv:
        return

    def run():
        from django.db import connection
        try:
            _index_now()
        except Exception:
            log.exception("could not prepare the assistant index")
        finally:
            connection.close()
    threading.Thread(target=run, daemon=True).start()


def _build():
    global _index
    with _lock:
        fp = _fingerprint()
        if _index and _index.fp == fp:
            return _index
        saved = _load_saved(fp)
        if saved is not None:
            _index = saved
            return _index
        chunks = _load_chunks()
        _index = Index(_fingerprint(), chunks)
        return _index


def _index_now():
    idx = _index
    if idx is None or idx.fp != _fingerprint():
        idx = _build()
    return idx


_MEANING = re.compile(r"\bwhat does .{1,30}\bmean\b|\b(meaning of|what is the meaning|stand for|abbreviation)\b|(?:^|\s)-\w+|\b\w+-(?:\s|$)", re.I)


def expand(question):
    """lay_expand + search hints for the kind of question (anatomy, word meaning, abbreviation)."""
    q = question.lower()
    extra = []
    if _HOW_IT_WORKS.search(q) and not _index_now().book_about(q):
        extra.append("anatomy physiology organ function body system what they do")
    if re.search(r"\b(stand for|abbreviation|short for)\b", q):
        extra.append("abbreviation abbreviations")
    elif _MEANING.search(q) and (re.search(r"(^|\s)-\w|\w-(\s|$)", q) or _index_now().name_score(lay_expand(question)) < 0.6):
        extra.append("medical word meaning terminology prefix suffix")
    return lay_expand(question) + (" " + " ".join(extra) if extra else "")


# paperwork that only shares words with health pages ("driving" -> impaired driving)
_NOT_HEALTH = re.compile(r"\b(driv(ing|er'?s?) licen[cs]e|passport|visa|national id|birth certificate|exam registration|"
                         r"school fees|bank account|tax(es)?)\b", re.I)
_ABOUT_APP = re.compile(r"\b(app|application|website|site|page|button|account|log ?in|password|profile|request\w*|book\w*|appointments?|"
                        r"results?|ambulance|hospitals?|emergency|call|contact|send|location|history|record\w*|vital\w*|readings?|"
                        r"notifications?|upload|download|system|assistant|you|tests?|doctor|nurse|share|watch|device|sensor|"
                        r"demande\w*|compte|urgence)\b", re.I)
_HOW_IT_WORKS = re.compile(r"\bhow (do|does) (the |your |my |our |a )?[\w ]{2,25} (work|function)s?\b|\bfunctions? of\b|"
                           r"\bwhat (do|does) (the |your |my |our |a )?[\w ]{2,25} do\b|\bwhat (is|are) (the |your |my |our |a )?[\w ]{2,25} for\b|\bwhere (is|are) (the |your |my |our |a )", re.I)


def _rank(question):
    idx = _index_now()
    return idx.rank(question, bool(_HOW_IT_WORKS.search(question))), idx.chunks


def retrieve(question, k=3):
    """Top documents: [(score, best_chunk_dict)], one entry per document."""
    scores, chunks = _rank(expand(question))
    best = {}
    for s, c in zip(scores, chunks):
        if s >= MIN_SCORE and (c["id"] not in best or s > best[c["id"]][0]):
            best[c["id"]] = (float(s), c)
    found = sorted(best.values(), key=lambda t: t[0], reverse=True)[:10]
    # A page about only half of the question ("exercise" for "exercise while pregnant") goes below one about all of it.
    idx = _index_now()
    asked = idx.asked_words(question)
    found = sorted(((s * (0.7 + 0.3 * idx.share(asked, c["id"])), c) for s, c in found), key=lambda t: t[0], reverse=True)
    # ... and a page much weaker than the best one is about something else
    found = [(s, c) for s, c in found if s >= MIN_SCORE and s >= RELATED * found[0][0]]
    # several books explain the same disease: one book page is enough, so other topics stay visible
    first_book = next((i for i, (_, c) in enumerate(found) if c["kind"] in ("book", "textbook")), None)
    return [t for i, t in enumerate(found) if i == first_book or t[1]["kind"] not in ("book", "textbook")][:k]


def passages_for(question, docs, per_doc=4, limit=10):
    """Context for the answer: the most relevant sections of each retrieved document, in document order."""
    scores, chunks = _rank(expand(question))
    wanted = {c["id"] for _, c in docs}
    by_doc = {}
    for s, c in sorted(zip(scores, chunks), key=lambda t: -t[0]):
        if c["id"] in wanted and len(by_doc.setdefault(c["id"], [])) < per_doc and (s >= MIN_SCORE * 0.5 or not by_doc[c["id"]]):
            by_doc[c["id"]].append(c)
    out = []
    for _, d in docs:  # keep document ranking, sections in reading order
        out += sorted(by_doc.get(d["id"], [d]), key=lambda c: c["order"])
    return out[:limit]


MIN_COVERAGE = 0.5
NAMED_COVERAGE = 0.25  # the topic itself is named in the question
STRICT_COVERAGE = 0.75  # for messages that contain no medical word at all


def _covers(question, docs, minimum=MIN_COVERAGE):
    """Are the specific words of the question present in the retrieved documents?
    Stops the assistant quoting unrelated text for topics it has no document about ("Fabry disease")."""
    return _index_now().coverage(question, docs) >= minimum


def red_flags(question):
    return safety.emergency_phrases(question)


_INTENTS = [  # what the question asks -> headings of the sections that answer it
    (r"\b(causes?|caused|why|what makes|how (do|does|can) (you|people|someone|i|we|it) (get|catch)|contagious|spread\w*|"
     r"transmi\w+|catch)\b", r"cause|spread|contagious|transmi|get infected|how do people"),
    (r"\b(symptoms?|signs?)\b", r"symptom|signs"),
    (r"\b(normal|range|healthy level|typical)\b", r"normal|typical|what .* means"),
    (r"\b(treat\w*|cured?|manage|what helps|get rid of|remedy|relie\w+|what (can|should) i do|stop|fix)\b",
     r"treat|first aid|what usually helps|what to do|manage|cope|help"),
    (r"\b(prevent\w*|avoid|protect\w*)\b", r"prevent|avoid|protect|lower .* risk"),
    (r"\b(tests?|tested|diagnos\w*|investigat\w*|check for)\b", r"investigat|test|diagnos|check"),
    (r"\b(difference|differ|vs|versus|compare)\b", r"difference"),
    (r"\b(who gets|at risk|risk|likely)\b", r"risk|likely"),
    (r"\b(dangerous|serious|complications?|die|deadly|kill)\b", r"complication|problems|serious|warning|danger"),
    (r"\b(eat|food|foods|diet|drink)\b", r"eat|food|diet|drink|nutrition"),
    (r"\b(when should|seek|go to hospital|get help|see a doctor)\b", r"seek|when to|emergency|when should|see a"),
    (r"\b(low|drop)\b.*\b(oxygen|spo2|saturation)\b", r"low oxygen"),
]
_URGENT = re.compile(r"warning|urgent|emergency|when to|when should|seek", re.I)
_WHOLE_TOPIC = re.compile(r"\s*(what is|what's|what are|tell me about|explain|define|qu'est-ce que|c'est quoi)\b", re.I)
MAX_SECTION, MAX_ANSWER = 900, 1900


_GET_HELP = re.compile(r"\b912\b|emergency|right away|immediately|get (medical )?help|medical attention", re.I)


def _shorten(text, limit=MAX_SECTION):
    """Whole sentences / list items only, so a sentence is never cut in the middle."""
    if len(text) <= limit:
        return text
    cut = max(text.rfind(". ", 0, limit), text.rfind(".\n", 0, limit), text.rfind("\n- ", 0, limit) - 1)
    kept = (text[:cut + 1] if cut > 200 else text[:limit].rsplit(" ", 1)[0]).rstrip()
    urgent = [l for l in re.split(r"\n|(?<=\.) ", text[len(kept):]) if _GET_HELP.search(l)][:2]  # never cut these off
    return "\n".join([kept] + [u.strip() for u in urgent] + [])


def _wanted_headings(question):
    return [heads for pattern, heads in _INTENTS if re.search(pattern, question, re.I)]


def _extractive(question, docs, passages):
    """Quote the trusted text itself. The sections the question asks for come first (several when it asks several
    things), then the warning signs; a "what is X" question gets an overview. Returns (text, sections not shown)."""
    top = docs[0][1]
    relevant = [p for p in passages if p["id"] == top["id"]] or [top]
    every = _index_now().sections(top["id"]) or relevant
    if top["kind"] == "book":  # one subject in several parts: the beginning, then the part that fits the question
        return _from_book(question, top, every), []
    heads = _wanted_headings(question)
    chosen = []
    for h in heads:
        chosen += [c for c in every if re.search(h, c["heading"], re.I)][:1]
    note = ""
    if heads and not chosen and len(every) > 1:
        note = "I have no separate information about exactly that, so here is the general information.\n\n"
    if not chosen and _WHOLE_TOPIC.match(question):
        chosen = every[:1] + [c for c in every if re.search("symptom|signs", c["heading"], re.I)][:1]
    if not chosen:
        chosen = [top]
    chosen += [p for p in relevant if not re.search("prevent|risk", p["heading"], re.I)][:1]
    chosen += [c for c in every if _URGENT.search(c["heading"])][:1]
    if len(every) <= 4:
        chosen += every
    out, size, shown, shown_heads = [], 0, set(), []
    for c in chosen:
        if c["order"] in shown:
            continue
        text = _shorten(c["text"])
        if out and size + len(text) > MAX_ANSWER and not _URGENT.search(c["heading"]):
            continue
        shown.add(c["order"])
        size += len(text)
        same = bool(shown_heads) and shown_heads[-1] == c["heading"]  # a long section cut in two keeps one heading
        shown_heads.append(c["heading"])
        out.append(c["text"] and (text if len(every) == 1 or same else f"{c['heading'].rstrip(':')}{_colon(c['heading'])}\n{text}"))
    return note + "\n\n".join(out), [c for c in every if c["order"] not in shown]


_DOES = re.compile(r"\b(functions?|filters?|filtered|pumps?|produc|remov|secret|controls?|regulat|stores?|storage|protects?|"
                   r"responsible|helps?|allows?|carr(y|ies))", re.I)
_PLACE = re.compile(r"\b(locat|lies?|situated|beneath|behind|between|above|below|side)", re.I)


def _from_book(question, top, every):
    """Books are written for students: a plain sentence from our own notes first, then the one to three paragraphs
    that fit the question, not the whole section."""
    text = "\n".join(c["text"] for c in every)
    name = set(wording.topic_words(top["title"]))
    plain = ""
    if _HOW_IT_WORKS.search(question):
        for c in _index_now().sections("body-systems"):
            lines = [s for s in re.split(r"(?<=\.) ", c["text"]) if name & set(wording.tokens(s))]
            if lines:
                plain = " ".join(lines) + "\n\n"
                break
    paragraphs = re.split(r"\n(?!- )", text)  # a list stays with its paragraph
    fits = _PLACE if re.search(r"\bwhere\b", question, re.I) else _DOES if _HOW_IT_WORKS.search(question) else None
    asked = set(wording.topic_words(question))
    points = [(len(fits.findall(p)) if fits else 2 * len(asked & set(wording.tokens(p)))) + (i == 0)
              for i, p in enumerate(paragraphs)]
    chosen, size = set(), 0
    for i in sorted(range(len(paragraphs)), key=lambda i: -points[i]):
        if chosen and (size + len(paragraphs[i]) > MAX_SECTION or not points[i]):
            continue
        chosen.add(i)
        size += len(paragraphs[i])
    return plain + "\n".join(_shorten(paragraphs[i]) for i in sorted(chosen))


_COMPARE = re.compile(r"\b(difference|differ|different|vs|versus|compare)\b", re.I)


def _compared(question):
    """The two topics of "difference between a cold and flu", when no single document explains the difference."""
    if not _COMPARE.search(question):
        return []
    q = re.sub(r"(?i)\b(what|is|are|the|difference|differences|differ|different|between|compare|how|does|do)\b", " ", question)
    parts = [p for p in re.split(r"(?i)\b(?:and|from|vs\.?|versus|with|or)\b", q) if wording.phrases(p)[0] or wording.phrases(p)[1]]
    if len(parts) != 2:
        return []
    found = [retrieve(p, 1) for p in parts]
    if not all(f and _covers(p, f) for p, f in zip(parts, found)) or found[0][0][1]["id"] == found[1][0][1]["id"]:
        return []
    return [f[0] for f in found]


def _side_by_side(docs):
    out = []
    for _, d in docs:
        every = _index_now().sections(d["id"])
        picked = every[:1] + [c for c in every[1:] if re.search("symptom|signs", c["heading"], re.I)][:1]
        out.append(f"{d['title']}:\n" + "\n".join(_shorten(c["text"], 600) for c in picked))
    return "\n\n".join(out)


def _colon(heading):
    return "" if heading.rstrip().endswith(("?", ":")) else ":"


def _ask_next(docs, hidden):
    """Ready-made questions the knowledge base can answer: other sections of this topic, then close topics."""
    out = []
    title = docs[0][1]["title"]
    name = re.sub(r"\s*\(.*?\)", "", title).split(" - ")[0]
    for c in hidden[:4]:
        h = c["heading"].strip()
        q = h if h.endswith("?") else f"{name}: {h[0].lower()}{h[1:]}" if h else ""
        if q and len(q) <= 90:
            out.append(q)
    out = out[:3]
    best, seen = docs[0][0], {_plain(title)}
    for score, d in docs[1:]:
        if score >= 0.5 * best and _plain(d["title"]) not in seen:
            seen.add(_plain(d["title"]))
            out.append("Tell me about " + re.sub(r"\s*\(.*?\)", "", d["title"]).split(" - ")[0])
    return out[:4]


def _plain(title):
    return " ".join(wording.tokens(re.sub(r"\(.*?\)", "", title).split(" - ")[0]))


def _follow_up(profile, question, docs):
    if profile["emergency"] or not docs or not profile["medical"]:
        return []
    q = question.lower()
    asks = []
    symptomatic = any(d["kind"] == "symptom" for _, d in docs[:2])
    if symptomatic and not re.search(r"\b(day|days|week|weeks|hour|hours|since|yesterday)\b", q):
        asks.append("How long have you had this?")
    if symptomatic and not re.search(r"\b(\d+ ?(years?|yrs?|months?)|child|baby|adult|old)\b", q):
        asks.append("How old is the person who is unwell?")
    return asks[:2]


_REFERS_BACK = re.compile(r"^\s*(and|also|what about|how about|et)\b|\b(it|that|this|them|they|these|those|same)\b", re.I)


def _topic(text):
    return wording.phrases(text)[0] or wording.phrases(text)[1]


def _with_context(question, history):
    """A follow-up ("is it contagious?", "what about prevention?", "and the treatment?") borrows the topic of the last
    question that had one. A question that names its own topic does not."""
    if not history or len(question.split()) > 14:
        return question
    if _topic(question) and not _REFERS_BACK.search(question):
        return question
    last = next((t["text"] for t in reversed(history) if t.get("role") == "user" and _topic(t.get("text") or "")
                 and not _REFERS_BACK.search(t["text"])), "")
    return f"{question} {last}" if last else question


def _search(query, medical):
    """(documents, passages) that really cover the question, or ([], [])."""
    docs = retrieve(query)
    least = STRICT_COVERAGE if not medical else NAMED_COVERAGE if docs and _index_now().named_in(query, docs) else MIN_COVERAGE
    if docs and (docs[0][0] < WEAK or not _covers(query, docs, least)):
        docs = []
    return docs, passages_for(query, docs) if docs else []


# In an emergency the help text is chosen by what was reported, never by word similarity: "my uncle is lying down and
# does not answer" must not open the page about Down syndrome. First match wins; no match -> the warning alone.
_EMERGENCY_GUIDES = [
    (safety.SELF_HARM.pattern, ""),  # answered with safety.SELF_HARM_TEXT
    (r"\bpregnan|labou?r\b|giving birth|water(s)? (just )?broke|baby is coming|enceinte", "pregnancy-danger-signs"),
    (r"\bheat ?stroke", "mplus-heatillness"),
    (r"chok|étouffe|stuck in (my|his|her|the) throat|swallowed a (coin|toy|bead|stone)", "choking"),
    (r"swallowed poison|poison|overdose|empoisonnement|many (tablets|pills)", "poisoning"),
    (r"droop|slurr|\bstroke\b|\bavc\b|paraly|one side|sudden weakness|sudden trouble speaking|arm weakness", "stroke"),
    (r"not breathing|stopped breathing|ne respire (pas|plus)|unresponsive|unconscious|not moving|collapsed|inconscient|"
     r"passed out|faint|evanoui|évanoui|(not|won't|will not|doesn't|does not|can't) (wak\w*|respond|answer|move)|réveille pas|"
     r"electric shock or drowning", "cpr"),
    (r"heart attack|chest (pain|pressure)|crushing chest|douleur thoracique|poitrine|chest.{0,20}(pain|hurt|tight)|"
     r"(pain|tight)\w*.{0,20}chest|crise cardiaque", "heart-attack"),
    (r"breath|blue lips|lips are blue|turning blue|gasping|suffocat|respirer|asthma", "breathing"),
    (r"bleed|blood|saigne|hémorragie|stabbed|gunshot|been shot", "bleeding"),
    (r"\bburn(s|ed|t|ing)?\b.{0,30}(face|body|skin|water|oil|fire|hand|arm|leg|child|baby)|severe burn", "burns"),
    (r"seizure|convuls|fitting|épilepsie", "mplus-seizures"),
]


def _emergency_documents(question, flags):
    text = question.lower() + " | " + " | ".join(flags)
    guide = next((doc_id for rx, doc_id in _EMERGENCY_GUIDES if re.search(rx, text)), "")
    return [(1.0, c) for c in _index_now().sections(guide)[:1]]


def answer(question, history=None, vitals_text="", hotline="912", use_llm=True, role="anonymous",
           recently_suggested=()):
    """Returns a dict: ok, answer, mode, emergency, red_flags, disclaimer, sources, follow_up, safety, language."""
    question = (question or "").strip()[:500]
    if not question:
        return {"ok": False, "error": "Please type a question."}
    profile = safety.assess(question)
    intent = conversation.classify(question, profile)
    search_q = _with_context(question, history or [])
    if search_q != question and not profile["emergency"] and not conversation.is_rule(intent):
        # "is it contagious?" says nothing alone; with the previous question it is a health question
        profile = {**profile, "medical": True}
        intent = {**intent, "intent": "medical_info"}
    if intent["intent"] == "emergency" and not profile["emergency"]:
        # the classifier may ADD an emergency (recall first); it can never remove one found by the rules
        profile = {**profile, "emergency": True, "emergency_topic": True}
    if intent["intent"] == "app_help" and not _ABOUT_APP.search(question):
        intent = {**intent, "intent": "medical_info"}  # "how does digestion work" is not about the app
    flags = profile["red_flags"]
    suggestions = recommendations.suggest(intent["intent"], role, profile["emergency"], recently_suggested, question)
    conversational = intent["intent"] in conversation.CONVERSATIONAL and not profile["emergency"]
    if conversational and not (profile["medication"] or profile["diagnosis_request"]):
        return {"ok": True, "answer": conversation.reply(intent["intent"], profile["language"], question),
                "mode": "conversation", "emergency": False, "sources": [], "follow_up": [], "red_flags": [],
                "language": profile["language"], "intent": intent, "suggestions": suggestions,
                "disclaimer": DISCLAIMER,
                "safety": {k: profile[k] for k in ("emergency", "emergency_topic", "medication", "diagnosis_request")}}
    base = {"intent": intent, "suggestions": suggestions, "disclaimer": DISCLAIMER, "red_flags": flags, "language": profile["language"],
            "safety": {k: profile[k] for k in ("emergency", "emergency_topic", "medication", "diagnosis_request")}}
    try:
        idx = _index_now()
        search_q = wording.rephrase(idx.spelling.fix(search_q))
        named = idx.name_score(lay_expand(search_q)) >= 0.7
        medical = profile["medical"] or named or bool(wording.phrases(search_q)[0])
        off_topic = (_NOT_HEALTH.search(question) and not profile["medical"]) or (intent["intent"] == "out_of_scope" and not profile["medical"] and idx.name_score(search_q) < 0.75
                     and (intent["confidence"] >= 0.75 or not wording.phrases(search_q)[0]))
        if profile["emergency"]:
            docs = _emergency_documents(question, flags)
            passages, off_topic = [c for _, d in docs for c in idx.sections(d["id"])], True  # no other search
        else:
            docs, passages = ([], []) if off_topic else _search(search_q, medical)
        pair = [] if off_topic or any(re.search("difference", c["heading"], re.I) for c in passages) else _compared(search_q)
        if pair:
            docs, passages = pair, [c for _, d in pair for c in passages_for(search_q, [(1.0, d)], limit=5)]
        if use_llm and not off_topic and (not docs or profile["language"] != "en"):
            terms = llm.search_terms(question, history or [])  # any language -> English search words
            if terms:
                better = _search(terms, True)
                docs, passages = better if better[0] else (docs, passages)
    except Exception:
        log.exception("Retriever unavailable")
        return {**base, "ok": False, "emergency": bool(flags),
                "error": "The information assistant is temporarily unavailable. "
                         "If this is an emergency, use the Emergency button now."}
    emergency = profile["emergency"]
    preface = []
    if emergency:
        preface.append(safety.EMERGENCY_TEXT.format(hotline=hotline))
    elif intent.get("check_urgent"):
        preface.append(safety.CHECK_URGENT_TEXT.format(hotline=hotline))
    if profile["medication"]:
        preface.append(safety.MEDICATION_TEXT[profile["medication"]])
    if profile["diagnosis_request"]:
        preface.append(safety.DIAGNOSIS_TEXT)

    if not docs:
        text = (safety.SELF_HARM_TEXT.format(hotline=hotline) if emergency and safety.SELF_HARM.search(question) else
                safety.EMERGENCY_REQUEST_TEXT if emergency else
                safety.NOT_FOUND_TEXT if medical else safety.OUT_OF_SCOPE_TEXT)
        mode, cited, related = "none", [], []
    else:
        generated = llm.generate(question, passages, history or [], profile, vitals_text) if use_llm else None
        if generated:
            text, cited = generated
            mode, related = "llm_grounded", _ask_next(docs, [])
            preface = [p for p in preface if p.startswith(("This may be", "If this is severe"))]  # model handles the rest
        else:
            (text, hidden), mode, cited = _extractive(question, docs, passages), "extractive", []
            if pair and docs == pair:
                text, hidden = _side_by_side(pair), []
            related = [] if pair and docs == pair else _ask_next(docs, hidden)
            if profile["language"] in safety.LANGUAGE_NOTE:
                preface.append(safety.LANGUAGE_NOTE[profile["language"]])
    full = "\n\n".join(preface + [text])

    numbered = passages if mode == "llm_grounded" else []
    seen, sources = set(), []
    for i, p in enumerate(numbered or [d for _, d in docs], 1):
        if p["id"] in seen or (numbered and cited and i not in cited):
            continue
        seen.add(p["id"])
        score = next((s for s, d in docs if d["id"] == p["id"]), 0.0)
        sources.append({"n": i if numbered else None, "title": p["title"], "source": p["source"][0], "url": p["source"][1],
                        "score": round(score, 3), "excerpt": p["text"], "reviewed": p["reviewed"],
                        "published": p["published"], "version": p["version"], "summary_version": p["summary_version"],
                        "doc_id": p["id"]})
    return {**base, "ok": True, "answer": full, "mode": mode, "emergency": emergency, "sources": sources,
            "related": [] if emergency else related,
            "follow_up": [] if mode == "llm_grounded" else _follow_up(profile, question, docs)}
