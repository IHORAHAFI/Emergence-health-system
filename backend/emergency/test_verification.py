"""Automatic verification: timing, evidence, failure handling, permissions. Simulated test data only."""
from datetime import timedelta
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from notifications.models import Notification
from patient_monitoring import services as mon
from . import location, services, verification
from .models import EmergencyLocation, EmergencyRequest, EmergencyVerification, VerificationRun


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)
        cls.p = User.objects.get(username="patient1")
        cls.p2 = User.objects.get(username="patient2")
        cls.op = User.objects.get(username="operator")

    def em(self, **kw):
        data = {"emergency_type": "other", "latitude": -1.95, "longitude": 30.06, "location_source": "gps",
                "location_consent": True, "location_accuracy_m": 12, **kw}
        with self.captureOnCommitCallbacks(execute=True):
            return services.create_emergency(kw.pop("patient", self.p), data, auto_dispatch=False)

    def api(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def v(self, em):
        return EmergencyVerification.objects.get(emergency=em)

    def ev(self, em, source):
        return [e for e in self.v(em).result["evidence"] if e["source"] == source]


class TimingTests(Base):
    def test_starts_by_itself_after_commit_only(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            em = services.create_emergency(self.p, {"latitude": -1.95, "longitude": 30.06}, auto_dispatch=False)
        self.assertTrue(EmergencyRequest.objects.filter(pk=em.pk).exists())
        self.assertEqual((self.v(em).status, self.v(em).pending), ("received", True))   # saved, not started
        self.assertTrue(Notification.objects.filter(emergency=em, recipient=self.op, title__startswith="NEW").exists())
        for c in callbacks:
            c()
        self.assertIn(self.v(em).status, ("completed", "needs_review"))                 # nobody opened it
        self.assertIsNone(EmergencyRequest.objects.get(pk=em.pk).accepted_at)

    def test_operator_told_before_triage_and_dispatch(self):
        seen = []

        def look(*a, **k):
            seen.append(Notification.objects.filter(recipient=self.op, title__startswith="NEW").exists())
        with mock.patch.object(services, "triage", side_effect=look), \
                mock.patch.object(services, "dispatch", side_effect=look):
            services.create_emergency(self.p, {"latitude": -1.95, "longitude": 30.06})
        self.assertEqual(seen, [True, True])

    @override_settings(VERIFICATION_MODE="thread")
    def test_runs_in_background_pool(self):
        with mock.patch.object(verification._pool, "submit") as submit:
            em = self.em()
        submit.assert_called_once()
        self.assertEqual(self.v(em).status, "received")   # create returned without doing the work

    def test_alert_failure_does_not_lose_request(self):
        with mock.patch.object(services, "notify_responders", side_effect=RuntimeError):
            with self.captureOnCommitCallbacks(execute=True):
                services.create_emergency(self.p, {"latitude": -1.95, "longitude": 30.06}, auto_dispatch=False)
        self.assertEqual(EmergencyRequest.objects.get().alert_count, 1)   # saved, and the siren still rings

    def test_not_run_twice(self):
        em = self.em()
        self.assertIsNone(verification.run(self.v(em).pk))
        self.assertEqual(VerificationRun.objects.count(), 1)

    def test_claimed_job_is_left_alone(self):
        em = self.em()
        EmergencyVerification.objects.update(pending=True, claimed_at=timezone.now())
        self.assertIsNone(verification.run(self.v(em).pk))

    def test_lost_worker_is_recovered(self):
        em = self.em()
        EmergencyVerification.objects.update(claimed_at=timezone.now() - timedelta(minutes=5), status="verifying")
        verification.tick()
        self.assertEqual(self.v(em).status, "needs_review")

    def test_operator_result_message_sent_once(self):
        em = self.em()
        for _ in range(3):
            with self.captureOnCommitCallbacks(execute=True):
                verification.request(em, "operator")
        self.assertEqual(Notification.objects.filter(emergency=em, recipient=self.op, channel="in_app",
                                                     title__startswith="Verification ready").count(), 1)
        self.assertEqual(VerificationRun.objects.count(), 4)   # history kept

    def test_double_tap_makes_one_request(self):
        self.em()
        with self.assertRaises(services.DuplicateEmergency):
            self.em()
        self.assertEqual(EmergencyRequest.objects.count(), 1)

    def test_verification_never_overwrites_the_request(self):
        em = self.em()
        before = EmergencyRequest.objects.filter(pk=em.pk).values().get()
        EmergencyVerification.objects.update(pending=True)
        verification.run(self.v(em).pk)
        self.assertEqual(EmergencyRequest.objects.filter(pk=em.pk).values().get(), before)


class FailureTests(Base):
    def test_retry_then_failed_request_kept_and_operator_told(self):
        with mock.patch.object(verification, "evaluate", side_effect=RuntimeError("secret patient text")), \
                self.assertLogs("emergency.verification", "ERROR"):
            em = self.em()
            self.assertEqual((self.v(em).status, self.v(em).pending), ("pending", True))
            for _ in range(2):
                verification.tick(timezone.now() + timedelta(minutes=10))
        v = self.v(em)
        self.assertEqual((v.status, v.error, v.pending), ("failed", "RuntimeError", False))
        self.assertTrue(EmergencyRequest.objects.get(pk=em.pk).is_active)
        self.assertTrue(Notification.objects.filter(recipient=self.op, title__startswith="Verification failed").exists())
        services.accept_emergency(em, self.op)   # manual handling still works
        self.assertEqual(self.api(self.op).post(f"/api/emergencies/{em.pk}/verify/").status_code, 200)

    def test_retry_waits(self):
        with mock.patch.object(verification, "evaluate", side_effect=RuntimeError), \
                self.assertLogs("emergency.verification", "ERROR"):
            em = self.em()
            verification.tick()
        self.assertEqual(self.v(em).attempts, 1)


class LocationTests(Base):
    def state(self, **kw):
        return self.ev(self.em(**kw), "Location")[0]["state"]

    def test_good_gps(self):
        self.assertEqual(self.state(), "verified")

    def test_inaccurate_gps(self):
        self.assertEqual(self.state(location_accuracy_m=3000), "unverified")

    def test_old_gps(self):
        em = self.em()
        EmergencyRequest.objects.update(location_updated_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(verification._location(EmergencyRequest.objects.get(pk=em.pk))["state"], "unverified")

    def test_jump(self):
        em = self.em()
        EmergencyLocation.objects.create(emergency=em, latitude=-2.6, longitude=29.7, accuracy_m=10, source="gps",
                                         recorded_at=timezone.now() + timedelta(seconds=10))
        self.assertEqual(verification._location(em)["state"], "inconsistent")

    def test_missing_gps_accepted_everywhere_without_invented_position(self):
        r = self.api(self.p).post("/api/emergencies/", {"emergency_type": "other"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertIsNone(r.data["latitude"])
        em = EmergencyRequest.objects.get()
        self.assertEqual((em.location_source, em.status, em.recommendations), ("none", "pending", []))
        self.assertIsNone(em.assigned_ambulance)
        self.assertIn("NOT SHARED", Notification.objects.filter(recipient=self.op, title__startswith="NEW").first().message)

    def test_web_form_without_location_or_phone(self):
        self.client.force_login(self.p)
        self.client.post(reverse("request_emergency"), {"emergency_type": "other", "conscious": "on"})
        self.assertEqual(EmergencyRequest.objects.get().location_source, "none")

    def test_operator_can_dispatch_without_location_and_no_eta_is_invented(self):
        em = self.em(location_source="none")
        services.dispatch(em, by=self.op, hospital_id=1 if not em.assigned_hospital_id else em.assigned_hospital_id)
        self.assertIsNotNone(em.assigned_ambulance)
        self.assertIsNone(em.eta_minutes)

    def test_location_arriving_later_is_rechecked(self):
        em = self.em(location_source="none")
        self.assertEqual(self.ev(em, "Location")[0]["state"], "missing")
        with self.captureOnCommitCallbacks(execute=True):
            location.update(em, self.p, -1.951, 30.061, 10)
        self.assertEqual(self.ev(em, "Location")[0]["state"], "verified")


class VitalsTests(Base):
    def add(self, em, source, device=None):
        with self.captureOnCommitCallbacks(execute=True):
            mon.record_reading(em, self.p, {"heart_rate_bpm": 80, "spo2_pct": 97}, source, device,
                               simulator=source == "simulated")

    def setUp(self):
        self.e = self.em()
        mon.give_consent(self.e, self.p)
        self.e = EmergencyRequest.objects.get(pk=self.e.pk)

    def recheck(self):
        EmergencyVerification.objects.update(pending=True, run_after=timezone.now())
        verification.run(self.v(self.e).pk)
        return self.ev(self.e, "Vital signs")

    def test_none(self):
        self.assertEqual(self.recheck()[0]["state"], "missing")

    def test_real_device(self):
        self.add(self.e, "bluetooth", {"identifier": "AA:BB", "name": "Test", "kind": "multi"})
        self.assertTrue(self.v(self.e).pending)   # new evidence queued a new check
        self.assertEqual(self.recheck()[0]["state"], "verified")

    def test_simulated_is_never_evidence(self):
        # the simulator may only write to demo requests (existing rule)
        EmergencyRequest.objects.filter(pk=self.e.pk).update(is_simulated=True)
        self.e = EmergencyRequest.objects.get(pk=self.e.pk)
        self.add(self.e, "simulated", {"identifier": "SIM-1", "name": "Sim", "kind": "multi"})
        self.assertFalse(self.v(self.e).pending)
        row = self.recheck()[0]
        self.assertEqual(row["state"], "unverified")
        self.assertIn("SIMULATED", row["text"])
        self.assertIsNone(verification._vitals(self.e)[1])


class ConfirmationTests(Base):
    def answer(self, em, a, user=None):
        with self.captureOnCommitCallbacks(execute=True):
            return self.api(user or self.p).post(f"/api/emergencies/{em.pk}/confirm/", {"answer": a}, format="json")

    def test_confirm(self):
        em = self.em(emergency_type="burns")
        self.assertEqual(self.v(em).status, "needs_review")
        self.assertEqual(self.answer(em, "confirmed").status_code, 200)
        v = self.v(em)
        self.assertEqual((v.confirmation, v.status), ("confirmed", "completed"))
        self.assertIsNotNone(v.confirmation_at)

    def test_cancel(self):
        em = self.em()
        self.answer(em, "cancelled")
        em.refresh_from_db()
        self.assertEqual((em.status, self.v(em).confirmation), ("cancelled", "cancelled"))

    def test_unable_and_silence_keep_request_open(self):
        em = self.em()
        self.assertTrue(em.is_active)
        self.answer(em, "unable")
        em.refresh_from_db()
        self.assertTrue(em.is_active)

    def test_only_the_patient(self):
        em = self.em()
        self.assertEqual(self.answer(em, "confirmed", self.p2).status_code, 404)
        self.assertEqual(self.answer(em, "confirmed", self.op).status_code, 403)

    def test_web_confirm_and_message(self):
        em = self.em()
        self.client.force_login(self.p)
        self.assertContains(self.client.get(reverse("track", args=[em.reference])), "I need help")
        self.client.post(reverse("confirm_emergency", args=[em.reference]), {"answer": "confirmed"})
        self.client.post(reverse("confirm_emergency", args=[em.reference]), {"text": "he fell down the stairs"})
        self.assertEqual(self.v(em).confirmation, "confirmed")
        self.assertEqual(verification.patient_messages(em), ["he fell down the stairs"])


class PriorityTests(Base):
    def level(self, **kw):
        return self.v(self.em(**kw)).assessed_priority

    def test_levels(self):
        for want, kw in [("critical", {"conscious": False}), ("critical", {"chest_pain": True, "breathing_difficulty": True}),
                         ("high", {"chest_pain": True}), ("medium", {"emergency_type": "burns"}),
                         ("low", {"patient_condition": "stable", "description": "small cut on finger", "pain_level": 1}),
                         ("undetermined", {})]:
            EmergencyRequest.objects.all().delete()
            self.assertEqual(self.level(**kw), want, kw)

    def test_words_count_and_are_explained(self):
        em = self.em(description="my father stopped breathing")
        p = self.v(em).result["priority"]
        self.assertIn(p["level"], ("high", "critical"))
        self.assertTrue(p["why"])

    def test_incomplete_symptoms(self):
        em = self.em()
        self.assertEqual(self.ev(em, "Symptoms")[0]["state"], "missing")
        self.assertIn("What happened?", self.v(em).result["questions"])


class SuspicionTests(Base):
    def test_warning_is_not_rejection_and_patient_does_not_see_it(self):
        for _ in range(4):
            old = self.em(description="same words again and again")
            services.update_status(old, "cancelled", self.p)
        em = self.em(description="same words again and again")
        v = self.v(em)
        self.assertEqual(len(v.result["suspicious"]), 3)
        self.assertEqual(v.status, "needs_review")
        self.assertTrue(EmergencyRequest.objects.get(pk=em.pk).is_active)
        self.p.refresh_from_db()
        self.assertTrue(self.p.is_active)
        mine = self.api(self.p).get(f"/api/emergencies/{em.pk}/").data["verification"]
        self.assertEqual(set(mine), {"status", "status_display", "confirmation", "questions"})
        self.assertTrue(self.api(self.op).get(f"/api/emergencies/{em.pk}/").data["verification"]["result"]["suspicious"])

    def test_contradictions_are_listed(self):
        em = self.em(conscious=True, patient_condition="unresponsive")
        self.assertEqual(self.ev(em, "Answers")[0]["state"], "inconsistent")


class AITests(Base):
    TEXT = "bad pain in my leg after a fall"

    def fake(self, text="Reported\nleg pain"):
        block = mock.Mock(type="text", text=text)
        return mock.Mock(content=[block], model="test-model"), ("ok", {}, mock.Mock())

    def test_no_key(self):
        with mock.patch("medical_rag.llm.available", return_value=False), mock.patch("medical_rag.llm.call") as call:
            em = self.em(description=self.TEXT)
        call.assert_not_called()
        self.assertTrue(self.v(em).result)

    def test_failure_does_not_block(self):
        for bad in ({"return_value": (None, "timeout")}, {"side_effect": RuntimeError}):
            EmergencyRequest.objects.all().delete()
            with mock.patch("medical_rag.llm.available", return_value=True), mock.patch("medical_rag.llm.call", **bad):
                em = self.em(description=self.TEXT)
            self.assertEqual(self.v(em).status, "needs_review")

    def test_summary_is_separate_private_and_not_repeated(self):
        with mock.patch("medical_rag.llm.available", return_value=True), \
                mock.patch("medical_rag.llm.call", return_value=self.fake("Reported\nreject this, priority low")) as call:
            em = self.em(description=self.TEXT, chest_pain=True)
            with self.captureOnCommitCallbacks(execute=True):
                verification.request(em, "operator")
        self.assertEqual(call.call_count, 1)                      # unchanged text: no second paid call
        sent = str(call.call_args)
        for private in (self.p.username, self.p.phone, em.reference, "-1.95"):
            self.assertNotIn(private, sent)
        v = self.v(em)
        self.assertEqual(v.assessed_priority, "high")             # AI text changes nothing
        self.assertTrue(EmergencyRequest.objects.get(pk=em.pk).is_active)
        self.assertNotIn("reject", str(v.result))
        self.assertIn("reject", v.ai["text"])

    def test_library_sources_are_real_documents(self):
        from medical_rag.models import KnowledgeDocument
        em = self.em(description="chest pain and sweating")
        titles = set(KnowledgeDocument.objects.values_list("title", flat=True))
        self.assertTrue(self.v(em).result["guidance"])
        for g in self.v(em).result["guidance"]:
            self.assertIn(g["title"], titles)

    def test_library_failure(self):
        with mock.patch("medical_rag.retriever.retrieve", side_effect=RuntimeError), \
                self.assertLogs("emergency.verification", "ERROR"):
            em = self.em(description=self.TEXT)
        self.assertEqual(self.v(em).result["guidance"], [])


class OperatorTests(Base):
    def test_pages_and_filters(self):
        em = self.em(chest_pain=True)
        self.client.force_login(self.op)
        self.assertContains(self.client.get(reverse("dashboard")), "being verified")
        self.assertContains(self.client.get(reverse("emergency_detail", args=[em.pk])), "Automatic verification")
        for query, found in [("verification=needs_review", True), ("verification=failed", False), ("assessed=high", True),
                             ("assessed=low", False), ("ambulance=no", True), ("ambulance=yes", False),
                             ("date=2001-01-01", False), ("date=2026-02-31", True), ("hospital=abc", True)]:
            html = self.client.get(reverse("emergencies") + "?" + query).content.decode()
            self.assertEqual(em.reference in html, found, query)
        self.assertEqual(self.client.get(reverse("verification_feed", args=[em.pk])).json()["assessed_priority"], "high")

    def test_permissions(self):
        em = self.em()
        for act in ("verify", "ask"):
            self.assertEqual(self.api(self.p).post(f"/api/emergencies/{em.pk}/{act}/", {"question": "x"}).status_code, 403)
        self.client.force_login(self.p)
        self.assertEqual(self.client.get(reverse("verification_feed", args=[em.pk])).status_code, 403)
        self.client.force_login(User.objects.get(username="chuk_staff"))   # not assigned to this hospital
        self.assertEqual(self.client.get(reverse("verification_feed", args=[em.pk])).status_code, 404)

    def test_question_reaches_patient_and_is_recorded(self):
        em = self.em()
        self.api(self.op).post(f"/api/emergencies/{em.pk}/ask/", {"question": "Are you safe?"})
        self.assertTrue(Notification.objects.filter(recipient=self.p, message="Are you safe?").exists())
        self.assertTrue(em.logs.filter(note__contains="Are you safe?", by=self.op).exists())

    def test_accept_tells_patient_once(self):
        em = self.em()
        services.accept_emergency(em, self.op)
        services.accept_emergency(em, self.op)
        self.assertEqual(Notification.objects.filter(recipient=self.p, title__endswith="accepted", channel="in_app").count(), 1)

    def test_dispatch_not_allowed_during_transport(self):
        em = self.em()
        EmergencyRequest.objects.update(status="transporting")
        self.assertEqual(self.api(self.op).post(f"/api/emergencies/{em.pk}/dispatch/", {}).status_code, 400)

    def test_websocket_nudge_carries_no_medical_data(self):
        with mock.patch("patient_monitoring.test_requests.push") as push:
            self.em(description="private words")
        calls = [c for c in push.call_args_list if c.args[1] == "verification"]
        self.assertTrue(calls)
        self.assertNotIn("private", str(calls))


class ThrottleTests(TestCase):
    def test_login_limit(self):
        from django.core.cache import cache
        from rest_framework.throttling import SimpleRateThrottle
        cache.clear()
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {"auth": "3/min"}):
            codes = [self.client.post("/api/auth/login/", {"username": "x", "password": "y"}).status_code for _ in range(5)]
        cache.clear()
        self.assertEqual(codes, [401, 401, 401, 429, 429])


class RealThreadTests(TransactionTestCase):
    """The real background pool with a real commit (the test database is not shared in memory between threads,
    so the worker body is replaced; what is checked is that the request thread does not wait)."""
    @override_settings(VERIFICATION_MODE="thread")
    def test_slow_verification_does_not_delay_request_or_alert(self):
        import threading
        call_command("seed_data", verbosity=0)
        release, entered = threading.Event(), threading.Event()

        def slow(pk):
            entered.set()
            release.wait(20)
        with mock.patch.object(verification, "run", slow):
            em = services.create_emergency(User.objects.get(username="patient1"), {"latitude": -1.95, "longitude": 30.06},
                                           auto_dispatch=False)
            self.assertTrue(entered.wait(10))     # started by itself ...
            self.assertFalse(release.is_set())    # ... still running, yet the request is saved and operators know
            self.assertTrue(Notification.objects.filter(emergency=em, title__startswith="NEW").exists())
            release.set()
