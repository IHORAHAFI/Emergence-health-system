"""Check the Anthropic (Claude) connection with ONE small, real API call.

    python manage.py check_anthropic

Prints whether a key is configured (never the key itself), the model, and the result of the call: success with
request id, token counts and time - or the exact failure (invalid key, timeout, network, rate limit...). The call is
recorded in LLMCall with purpose "check". Exit code 0 = connected, 1 = not configured or failed.
"""
import time

from django.core.management.base import BaseCommand, CommandError

from medical_rag import llm

PROMPT = "This is a connection test. Reply with exactly: CONNECTED"


class Command(BaseCommand):
    help = "Make one real Anthropic API call to verify ANTHROPIC_API_KEY (the key is never displayed)."

    def handle(self, *a, **kw):
        self.stdout.write(f"Model:   {llm.model_name()}  (set RAG_LLM_MODEL to change)")
        self.stdout.write(f"Timeout: {llm._timeout():.0f} s  (set RAG_LLM_TIMEOUT to change)")
        if not llm.available():
            self.stdout.write(self.style.ERROR(
                "API key:  NOT configured.\n\n"
                "The assistant still works, but answers are quoted from the knowledge base instead of being\n"
                "written by Claude. To enable Claude:\n"
                "  1. Create a key at https://console.anthropic.com/ (Settings > API keys).\n"
                "  2. Add this line to backend/.env (never commit that file):\n"
                "       ANTHROPIC_API_KEY=<your key>\n"
                "  3. Restart the Django server and run this command again."))
            raise CommandError("Anthropic is not configured.")
        self.stdout.write("API key:  configured (hidden)")
        started = time.monotonic()
        response, status = llm.call([{"role": "user", "content": PROMPT}], "You are a connection test.",
                                    max_tokens=1024, effort="low", purpose="check")
        if response is None:
            hints = {
                "auth_error": "The key was rejected. Check that it was copied completely and is still active.",
                "timeout": "No answer in time. Check the internet connection or raise RAG_LLM_TIMEOUT.",
                "connection_error": "Could not reach api.anthropic.com. Check the internet connection / proxy.",
                "rate_limited": "Rate limit or quota reached on the account. Try again later.",
                "bad_request": "The request was refused - check RAG_LLM_MODEL is a valid model name.",
                "refusal": "The model declined the test prompt (unexpected).",
                "api_error": "Anthropic returned an error. Try again later.",
            }
            self.stdout.write(self.style.ERROR(f"FAILED: {status} - {hints.get(status, '')}"))
            raise CommandError("Anthropic connection test failed.")
        _ok, usage, done = status
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        done("ok", **usage)
        self.stdout.write(self.style.SUCCESS(
            f"CONNECTED in {(time.monotonic() - started):.1f} s - reply {text[:40]!r}, "
            f"{usage['input_tokens']} input / {usage['output_tokens']} output tokens, "
            f"request id {usage['request_id'] or 'n/a'}"))
