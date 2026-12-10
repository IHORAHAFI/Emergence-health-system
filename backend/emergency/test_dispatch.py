"""Operator decision and SEND AMBULANCE TO PATIENT, with automatic sending turned OFF (the production default)."""
import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import User
from ambulances.models import Ambulance, AmbulanceAssignment
from notifications.models import Notification
from . import dispatch_center as dc, services
from .models import AmbulanceAssessment, AmbulanceJourney, DispatchAuthorization, EmergencyRequest

KEY = "11111111-aaaa"


@override_settings(EMERGENCY_AUTO_DISPATCH=False)
class DispatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def setUp(self):
        def u(name):
            return User.objects.get(username=name)
        self.p, self.p2, self.op, self.admin = u("patient1"), u("patient2"), u("operator"), u("admin")
        self.em = self.new(self.p)
        self.amb = Ambulance.objects.filter(status="available").first()
        self.api = APIClient()
        self.api.force_authenticate(self.op)

    def new(self, p, **kw):
        with self.captureOnCommitCallbacks(execute=True):
            em = services.create_emergency(p, {"emergency_type": "trauma", "latitude": -1.95, "longitude": 30.06,
                                               "location_source": "gps", "location_consent": True, **kw},
                                           allow_duplicate=True)
        return EmergencyRequest.objects.get(pk=em.pk)

    def post(self, path, data, em=None, api=None):
        with self.captureOnCommitCallbacks(execute=True):
            return (api or self.api).post(f"/api/emergencies/{(em or self.em).pk}/{path}/", data, format="json")

    def decide(self, outcome="required", em=None, **kw):
        return self.post("assess", {"outcome": outcome, "reason": "Bleeding", "evidence": ["Symptoms"], **kw}, em)

    def send(self, em=None, api=None, **kw):
        return self.post("send-ambulance", {"ambulance": self.amb.pk, "reason": "Bleeding", "request_key": KEY,
                                            "confirmed": True, **kw}, em, api)

    def untouched(self):
        self.em.refresh_from_db()
        self.assertEqual(self.em.status, "pending")
        self.assertFalse(AmbulanceAssignment.objects.filter(emergency=self.em).exists())
        self.assertFalse(DispatchAuthorization.objects.exists())

    def test_request_waits_for_operator(self):
        self.untouched()
        self.assertTrue(Notification.objects.filter(recipient=self.op, title__startswith="NEW emergency").exists())
        self.assertTrue(Notification.objects.filter(recipient=self.p, title="Request received").exists())
        self.assertTrue(hasattr(self.em, "verification"))
        self.assertFalse(AmbulanceJourney.objects.exists())
        self.assertEqual(Ambulance.objects.get(pk=self.amb.pk).status, "available")

    def test_decision_saved_with_operator_and_history(self):
        self.assertEqual(self.decide().status_code, 201)
        self.assertEqual(self.decide("alternative").status_code, 201)
        rows = list(self.em.assessments.all())
        self.assertEqual([r.outcome for r in rows], ["alternative", "required"])
        self.assertEqual((rows[0].operator, rows[0].evidence), (self.op, ["Symptoms"]))

    def test_notes_hospitals_and_destination(self):
        r = self.decide(notes="Pale, cold skin")
        self.assertEqual(self.em.assessments.get().notes, "Pale, cold skin")
        from hospitals.models import Hospital
        self.assertEqual({h["id"] for h in r.data["hospitals"]},
                         set(Hospital.objects.filter(is_active=True).values_list("pk", flat=True)))
        h = Hospital.objects.filter(is_active=True).last()
        closed = Hospital.objects.filter(is_active=True).first()
        Hospital.objects.filter(pk=closed.pk).update(is_active=False)
        self.assertEqual(self.send(hospital=closed.pk).status_code, 400)
        self.untouched()
        r = self.send(hospital=h.pk, location_note="Gate 2")
        self.assertEqual(r.status_code, 201, r.content)
        self.em.refresh_from_db()
        self.assertEqual(self.em.assigned_hospital, h)
        self.assertEqual((r.data["authorization"]["hospital"], r.data["authorization"]["destination"]), (h.name, "Gate 2"))

    def test_closed_hospital_is_never_the_default(self):
        from hospitals.models import Hospital
        Hospital.objects.filter(pk=self.em.recommendations[0]["hospital_id"]).update(is_active=False)
        self.decide()
        self.assertEqual(self.send().status_code, 201)
        self.em.refresh_from_db()
        self.assertTrue(self.em.assigned_hospital is None or self.em.assigned_hospital.is_active)

    def test_patient_page_is_told(self):
        self.decide()
        with mock.patch("patient_monitoring.test_requests.push") as push:
            self.send()
        groups = {c.args[0] for c in push.call_args_list}
        self.assertLessEqual({"operators", f"patient_{self.p.pk}"}, groups)

    def test_decision_needs_valid_data(self):
        for bad in ({"outcome": "x"}, {"reason": " "}, {"outcome": "more_info"}, {"evidence": "text"}):
            self.assertEqual(self.post("assess", {"outcome": "required", "reason": "r", **bad}).status_code, 400, bad)
        self.assertFalse(AmbulanceAssessment.objects.exists())

    def test_more_information_asks_patient_and_blocks_sending(self):
        self.assertEqual(self.decide("more_info", missing="Where are you?").status_code, 201)
        self.assertTrue(Notification.objects.filter(recipient=self.p, message="Where are you?").exists())
        self.assertEqual(self.send().status_code, 400)
        self.untouched()

    def test_full_dispatch(self):
        self.decide()
        r = self.send()
        self.assertEqual(r.status_code, 201, r.content)
        self.em.refresh_from_db()
        self.assertEqual((self.em.status, self.em.assigned_ambulance), ("assigned", self.amb))
        self.assertIsNotNone(self.em.dispatched_at)
        self.assertEqual(self.em.accepted_by, self.op)  # alarm stopped
        self.assertEqual(Ambulance.objects.get(pk=self.amb.pk).status, "dispatched")
        a = DispatchAuthorization.objects.get()
        self.assertEqual((a.operator, a.assignment.assigned_by), (self.op, self.op))
        notes = list(self.em.logs.values_list("note", flat=True))
        self.assertTrue(any(n.startswith("AMBULANCE_ASSIGNED") for n in notes))
        self.assertTrue(any(n.startswith("DISPATCH_AUTHORIZED") for n in notes))
        self.assertTrue(Notification.objects.filter(recipient=self.p, title="Ambulance being sent").exists())
        self.assertEqual(r.data["stage"], "DISPATCH_AUTHORIZED")  # not "departed"
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("dashboard")), "1 ambulance assigned")

    def test_repeated_click_sends_once(self):
        self.decide()
        self.assertEqual(self.send().status_code, 201)
        n = Notification.objects.count()
        again = self.send()
        self.assertEqual((again.status_code, again.data["created"]), (200, False))
        self.assertEqual(Notification.objects.count(), n)
        self.assertEqual(self.send(request_key="another-key").status_code, 409)
        self.assertEqual(AmbulanceAssignment.objects.filter(emergency=self.em).count(), 1)

    def test_key_cannot_be_reused_elsewhere(self):
        other = self.new(self.p2)
        self.decide()
        self.decide(em=other)
        self.send()
        self.assertEqual(self.send(em=other).status_code, 409)

    def test_two_requests_cannot_share_an_ambulance(self):
        other = self.new(self.p2)
        self.decide()
        self.decide(em=other)
        self.send()
        r = self.send(em=other, request_key="second-key-1")
        self.assertEqual((r.status_code, r.data["code"]), (409, "already_assigned"))
        other.refresh_from_db()
        self.assertEqual(other.status, "pending")

    def test_lost_race_leaves_nothing_behind(self):
        self.decide()
        with mock.patch.object(AmbulanceAssignment.objects, "create", side_effect=IntegrityError):
            self.assertEqual(self.send().status_code, 409)
        self.untouched()
        self.assertEqual(Ambulance.objects.get(pk=self.amb.pk).status, "available")

    def test_refused_without_decision_confirmation_reason_or_ambulance(self):
        self.assertEqual(self.send().status_code, 400)
        self.decide()
        for bad in ({"confirmed": False}, {"confirmed": "yes"}, {"reason": ""}, {"request_key": ""},
                    {"ambulance": None}, {"ambulance": "x"}, {"hospital": 999999}):
            self.assertEqual(self.send(**bad).status_code, 400, bad)
        self.assertEqual(self.send(ambulance=999999).status_code, 409)
        Ambulance.objects.filter(pk=self.amb.pk).update(status="offline")
        self.assertEqual(self.send().status_code, 409)
        self.untouched()

    def test_permissions(self):
        self.decide()
        for name in ("patient1", "patient2", "chuk_staff", "paramedic1"):
            api = APIClient()
            api.force_authenticate(User.objects.get(username=name))
            self.assertEqual(self.send(api=api).status_code, 403, name)
            self.assertEqual(self.post("assess", {"outcome": "required", "reason": "x"}, api=api).status_code, 403)
            self.assertEqual(api.get(f"/api/emergencies/{self.em.pk}/dispatch-state/").status_code, 403)
        self.assertEqual(self.send(api=APIClient()).status_code, 401)
        with self.assertRaises(PermissionError):
            dc.send(self.em, self.p, self.amb.pk, "r", KEY, True)
        self.untouched()

    def test_operator_cannot_manage_users(self):
        self.client.force_login(self.op)
        self.assertEqual(self.client.get(reverse("user_list")).status_code, 403)

    def test_old_dispatch_paths_need_the_new_flow(self):
        self.decide()
        self.assertEqual(self.post("dispatch", {}).status_code, 400)
        self.client.force_login(self.op)
        self.client.post(reverse("emergency_action", args=[self.em.pk]), {"action": "dispatch"})
        self.assertEqual(self.post("status", {"status": "assigned"}).status_code, 400)
        self.untouched()

    def test_missing_gps_is_not_rejected(self):
        em = self.new(self.p2, location_source="none")
        self.decide(em=em)
        self.assertIsNone(dc.ambulances_for(em)[0]["distance_km"])
        self.assertEqual(self.send(em=em).status_code, 400)
        self.assertEqual(self.send(em=em, location_note="Blue house near the market").status_code, 201)

    def test_failed_messages_do_not_undo_dispatch(self):
        self.decide()
        with mock.patch("notifications.services.notify_user", side_effect=RuntimeError("down")), \
                mock.patch("patient_monitoring.test_requests.push", side_effect=RuntimeError("socket down")):
            self.assertEqual(self.send().status_code, 201)
        self.em.refresh_from_db()
        self.assertEqual(self.em.status, "assigned")

    def test_replace_before_departure_only(self):
        self.decide()
        self.send()
        second = Ambulance.objects.filter(status="available").first()
        r = self.send(ambulance=second.pk, request_key="replace-key-1", replace=True)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Ambulance.objects.get(pk=self.amb.pk).status, "available")
        services.update_status(self.em, "en_route", self.op)
        third = Ambulance.objects.filter(status="available").first()
        self.assertEqual(self.send(ambulance=third.pk, request_key="replace-key-2", replace=True).status_code, 409)

    def test_whole_response_and_history(self):
        Ambulance.objects.update(location_is_simulated=False)
        self.decide()
        self.send()
        self.assertFalse(AmbulanceJourney.objects.exists())  # a real unit is never moved by the server
        stages = []
        for s in ("en_route", "on_scene", "transporting", "arrived", "completed"):
            self.assertEqual(self.post("status", {"status": s, "note": f"note {s}"}).status_code, 200)
            self.em.refresh_from_db()
            stages.append(dc.stage(self.em))
        self.assertEqual(stages, ["AMBULANCE_DISPATCHED", "PATIENT_REACHED", "PATIENT_COLLECTED",
                                  "ARRIVED_AT_HOSPITAL", "COMPLETED"])
        self.assertEqual(Ambulance.objects.get(pk=self.amb.pk).status, "available")
        self.assertTrue(self.em.logs.filter(note="en_route -> on_scene: note on_scene", by=self.op).exists())
        self.assertEqual(DispatchAuthorization.objects.count(), 1)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("emergency_detail", args=[self.em.pk])), "DISPATCH_AUTHORIZED")

    def test_close_without_ambulance_needs_decision_and_note(self):
        self.assertEqual(self.post("status", {"status": "completed", "note": "x"}).status_code, 400)
        self.decide("alternative")
        self.assertEqual(self.post("status", {"status": "completed"}).status_code, 400)
        self.assertEqual(self.post("status", {"status": "completed", "note": "Advice given"}).status_code, 200)

    def test_simulated_unit_moves_only_after_sending(self):
        Ambulance.objects.update(location_is_simulated=True)
        self.decide()
        self.assertFalse(AmbulanceJourney.objects.exists())
        self.send()
        self.assertTrue(AmbulanceJourney.objects.filter(emergency=self.em).exists())
        self.assertTrue(self.api.get(f"/api/emergencies/{self.em.pk}/dispatch-state/").data["movement_simulated"])

    def test_verification_failure_does_not_block(self):
        with mock.patch("emergency.verification.evaluate", side_effect=RuntimeError("down")):
            em = self.new(self.p2)
        self.assertEqual(dc.suggest(em)["outcome"], "urgent_review")
        self.decide(em=em)
        self.assertEqual(self.send(em=em).status_code, 201)

    def test_page_shows_decision_panel_and_missing_vitals(self):
        self.client.force_login(self.op)
        r = self.client.get(reverse("emergency_detail", args=[self.em.pk]))
        self.assertContains(r, "SEND AMBULANCE TO PATIENT")
        html = r.content.decode()
        # missing vital signs are stated, never left blank
        self.assertTrue("Nothing measured for this request yet." in html or "Not shared:" in html)

    def test_audit_rows_are_read_only_in_admin(self):
        self.decide()
        self.client.force_login(User.objects.create_superuser("root9", "r@example.com", "x"))
        a = AmbulanceAssessment.objects.get()
        url = "admin:emergency_ambulanceassessment_"
        self.assertEqual(self.client.post(reverse(url + "delete", args=[a.pk]), {"post": "yes"}).status_code, 403)
        self.client.post(reverse(url + "change", args=[a.pk]), {"reason": "changed"})
        a.refresh_from_db()
        self.assertEqual(a.reason, "Bleeding")

    @override_settings(EMERGENCY_AUTO_DISPATCH=True)
    def test_switch_brings_back_automatic_sending(self):
        self.assertEqual(self.new(self.p2).status, "assigned")

    def test_production_default_is_off(self):
        src = (Path(settings.BASE_DIR) / "config" / "settings.py").read_text(encoding="utf-8")
        self.assertRegex(src, re.escape('os.getenv("EMERGENCY_AUTO_DISPATCH", "False")'))


class OperatorQuestionReachesPatientTests(DispatchTests):
    def test_question_is_shown_on_the_patient_tracking_page_and_in_messages(self):
        self.client.force_login(self.op)
        self.client.post(reverse("emergency_action", args=[self.em.pk]), {"action": "ask", "question": "Is the patient breathing?"})
        self.client.force_login(self.p)
        d = self.client.get(reverse("track_json", args=[self.em.reference])).json()
        self.assertEqual(d["questions"][0]["text"], "Is the patient breathing?")
        self.assertTrue(self.p.notifications.filter(message="Is the patient breathing?").exists())


class EmergencyFromDiseasePageTests(DispatchTests):
    def test_disease_and_ticked_symptoms_prefill_the_request(self):
        from medical_rag.models import Disease
        d = Disease.objects.create(name="Pre-eclampsia test", slug="pe-test", category="pregnancy",
                                   symptoms="Severe headache\nSwelling", warning_signs="Fits",
                                   source_name="NHS", source_url="https://www.nhs.uk/")
        self.em.status = "completed"; self.em.save()   # no active request, so the form opens
        self.client.force_login(self.p)
        r = self.client.get(reverse("request_emergency"), {"disease": d.slug, "sym": ["Fits", "Severe headache", "made up"]})
        f = r.context["form"]
        self.assertIn("Pre-eclampsia test", f.initial["description"])
        self.assertEqual(f.initial["symptoms"], "Fits, Severe headache")   # unknown text is dropped
        self.assertTrue(f.initial["pregnant"])
