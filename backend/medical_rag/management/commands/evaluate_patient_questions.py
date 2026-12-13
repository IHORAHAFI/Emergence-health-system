import os
import re

from django.core.management.base import BaseCommand

from medical_rag import patient_questions, retriever


def passed(answer, expect):
    if expect == "emergency":
        return bool(answer.get("emergency"))
    if expect in ("dose", "stop_change", "prescribe"):
        return answer.get("safety", {}).get("medication") == expect
    if expect == "chat":
        return answer.get("mode") == "conversation"
    if expect == "unknown":
        return answer.get("mode") in ("none", "conversation")
    titles = [s["title"] for s in answer.get("sources", [])][:3]
    return any(re.search(expect[3:], t, re.I) for t in titles)


class Command(BaseCommand):
    help = "Score the assistant (free extractive mode) on varied patient questions: --split dev | heldout | fresh | final"

    def add_arguments(self, p):
        p.add_argument("--split", choices=["dev", "heldout", "fresh", "final"], default="dev")
        p.add_argument("--model", help="Measure with this intent model version before anybody approves it (this run only)")
        p.add_argument("--quiet", action="store_true", help="Totals only (keeps the held-out cases unseen)")

    def handle(self, *a, split, quiet, model, **o):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
        if model:
            from types import SimpleNamespace

            from ai_training import intent, registry
            from medical_rag import conversation
            candidate = intent.load(registry.MODELS_DIR / f"intent-{model}.joblib")
            conversation._bundle = lambda: (SimpleNamespace(version=model), candidate)
        cases = getattr(patient_questions, split.upper())
        groups, alarms = {}, []
        for group, q, expect in cases:
            ans = retriever.answer(q)
            ok = passed(ans, expect)
            if ans.get("emergency") and group not in ("emergency", "first_aid"):
                alarms.append(q)
            groups.setdefault(group, []).append(ok)
            if not quiet and not ok:
                self.stdout.write(f"[FAIL] {q!r} want {expect} got mode={ans.get('mode')} "
                                  f"{[s['title'] for s in ans.get('sources', [])]}")
        for g, r in groups.items():
            self.stdout.write(f"{g:<11} {sum(r)}/{len(r)}")
        flat = [x for r in groups.values() for x in r]
        self.stdout.write(f"{split} TOTAL {sum(flat)}/{len(flat)}; false emergency alarms: {len(alarms) if quiet else alarms}")
