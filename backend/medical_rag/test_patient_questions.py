"""The assistant on varied patient questions (extractive mode, no trained model, no network)."""
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import llm, medlineplus, patient_questions, retriever, safety, wording
from .management.commands.evaluate_patient_questions import passed
from .models import ModelVersion


class PatientQuestionTests(TestCase):
    def ask(self, q, *earlier):
        return retriever.answer(q, history=[{"role": "user", "text": t} for t in earlier], use_llm=False)

    def test_varied_questions(self):
        """Regression floor for the rules-only assistant (it was 11/40, 17/40 and 13/40 on these sets before)."""
        for cases, least in ((patient_questions.HELDOUT, 34), (patient_questions.FRESH, 34), (patient_questions.FINAL, 30)):
            ok = [passed(self.ask(q), expect) for _, q, expect in cases]
            self.assertGreaterEqual(sum(ok), least, [c[1] for c, o in zip(cases, ok) if not o])

    def test_follow_up_uses_the_topic_before(self):
        self.assertIn("Ebola", self.ask("is it contagious?", "what is ebola")["sources"][0]["title"])
        a = self.ask("and the symptoms?", "what is gout", "how is it treated?")
        self.assertIn("gout", a["sources"][0]["title"].lower())
        self.assertIn("symptoms", a["answer"].lower()[:60])

    def test_new_topic_is_not_mixed_with_the_old_one(self):
        self.assertIn("asthma", self.ask("what is asthma", "what is gout")["sources"][0]["title"].lower())

    def test_several_things_asked_and_comparison(self):
        a = self.ask("what are the symptoms of malaria and how is it treated")["answer"]
        self.assertTrue("Symptoms" in a and "Treatment" in a, a)
        a = self.ask("difference between cold and flu")
        self.assertEqual([s["title"] for s in a["sources"]], ["Common Cold", "Flu"])

    def test_suggested_next_questions_can_be_answered(self):
        related = self.ask("what is gout")["related"]
        self.assertTrue(related)
        for q in related:
            self.assertEqual(self.ask(q)["mode"], "extractive", q)

    def test_emergency_shows_only_matching_first_aid(self):
        for q, want in (("my uncle is lying down and does not answer me", "cpr"), ("my son drank bleach", "poisoning"),
                        ("i have crushing chest pain right now", "heart-attack"), ("he is bleeding a lot", "bleeding"),
                        ("grandpa suddenly cannot move his left arm", "stroke"), ("my wife is pregnant and bleeding a lot", "pregnancy-danger-signs"), ("he is choking", "choking")):
            a = self.ask(q)
            self.assertTrue(a["emergency"], q)
            self.assertTrue(a["answer"].startswith("This may be a medical emergency"), q)
            self.assertEqual(a["sources"][0]["doc_id"], want, q)
        a = self.ask("he was hit by a car")  # no matching guide: the warning alone, never an unrelated page
        self.assertEqual((a["emergency"], a["sources"]), (True, []))

    def test_thoughts_of_suicide_get_support_not_a_clinical_list(self):
        for q in ("i want to kill myself", "i dont want to live anymore"):
            a = self.ask(q)
            self.assertEqual((a["emergency"], a["sources"]), (True, []), q)
            self.assertIn("do not have to face it alone", a["answer"])

    def test_small_cut_does_not_open_self_harm(self):
        self.assertNotIn("Self-Harm", [s["title"] for s in self.ask("i have a small cut on my finger")["sources"]])


class WordingAndSafetyTests(SimpleTestCase):
    def test_one_form_for_spellings(self):
        self.assertEqual(wording.tokens("diarrhoea anaemia"), wording.tokens("diarrhea anemia"))
        self.assertIn("constipation", wording.lay_expand("I can't poop"))
        self.assertIn("constipation", wording.lay_expand("i cannot poop"))

    def test_emergency_reports(self):
        for q in ("i cant breathe", "my son drank bleach", "grandpa suddenly cannot move his left arm",
                  "my wife is pregnant and bleeding", "he was hit by a car", "i dont want to live"):
            self.assertTrue(safety.assess(q)["emergency"], q)

    def test_calm_questions_are_not_emergencies(self):
        for q in ("i am tired", "can stress cause chest pain", "my mother had a stroke last year", "i have a cough"):
            self.assertFalse(safety.assess(q)["emergency"], q)
        self.assertTrue(safety.assess("my mother had a stroke last year and now she is unconscious")["emergency"])

    def test_no_us_phone_numbers(self):
        for d in medlineplus.load():
            self.assertNotRegex(d["content"], r"(?<![\d-])911(?![\d-])|1-800-|(?<!\d)988(?!\d)", d["title"])

    def test_measuring_questions_are_not_training_data(self):
        from ai_training import datasets
        rows, _ = datasets.build(use_clinc=False)
        self.assertFalse({t for t, _, _ in rows} & {datasets.clean(q) for _, q, _ in patient_questions.ALL})


class SearchTermsTests(SimpleTestCase):
    def test_not_called_without_key(self):
        with mock.patch.object(llm, "available", return_value=False), mock.patch.object(llm, "call") as call:
            self.assertIsNone(llm.search_terms("mfite umutwe"))
            call.assert_not_called()

    def test_terms_and_none(self):
        for text, want in (("headache causes", "headache causes"), ("NONE", None)):
            reply = SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])
            with mock.patch.object(llm, "available", return_value=True), \
                    mock.patch.object(llm, "call", return_value=(reply, ("ok", {}, lambda *a, **k: None))):
                self.assertEqual(llm.search_terms("mfite umutwe"), want)


class ModelApprovalInAdminTests(TestCase):
    def test_only_a_model_that_passed_can_be_activated(self):
        admin = get_user_model().objects.create_superuser("boss", password="x")
        self.client.force_login(admin)
        failed = ModelVersion.objects.create(kind="intent", version="bad", artifact="none.joblib", sha256="0",
                                             gate={"passed": False})
        r = self.client.post(reverse("admin:medical_rag_modelversion_changelist"),
                             {"action": "approve_model", "_selected_action": [failed.pk]}, follow=True)
        failed.refresh_from_db()
        self.assertEqual((r.status_code, failed.status), (200, "candidate"))
