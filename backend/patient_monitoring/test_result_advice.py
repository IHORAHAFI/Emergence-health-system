"""Automatic advice on test results: ranges, safety wording, notification and staff alert."""
from django.test import TestCase

from notifications.models import Notification
from . import result_advice as ra
from .models import MedicalTestRequest
from .test_test_requests import Base


def s(key, value, label="X"):
    return {key: {"label": label, "display": str(value), "value": value}}


class RangesTests(TestCase):
    def level(self, key, value):
        return ra.for_summary(s(key, value))["items"][0]["level"]

    def test_temperature(self):
        self.assertEqual([self.level("temperature_c", v) for v in (34.5, 35.5, 36.8, 38.6, 40.3)],
                         ["urgent", "watch", "normal", "see", "urgent"])

    def test_heart_rate(self):
        self.assertEqual([self.level("heart_rate_bpm", v) for v in (35, 50, 75, 115, 150)],
                         ["urgent", "watch", "normal", "see", "urgent"])

    def test_spo2(self):
        self.assertEqual([self.level("spo2_pct", v) for v in (98, 93, 88)], ["normal", "see", "urgent"])

    def test_blood_pressure(self):
        self.assertEqual([self.level("blood_pressure", v) for v in ("115/75", "125/78", "135/85", "150/95", "190/100", "85/55")],
                         ["normal", "watch", "watch", "see", "urgent", "see"])

    def test_breathing(self):
        self.assertEqual([self.level("respiratory_rate", v) for v in (16, 10, 22, 30)], ["normal", "watch", "see", "urgent"])

    def test_overall_is_the_worst_and_wording_is_safe(self):
        a = ra.for_summary({**s("heart_rate_bpm", 75), **s("spo2_pct", 88)}, simulated=True)
        self.assertEqual(a["level"], "urgent")
        self.assertIn("not a diagnosis", a["note"])
        self.assertIn("SIMULATED", a["note"])
        self.assertEqual(ra.for_summary({})["items"], [])

    def test_bad_value_is_skipped(self):
        self.assertEqual(ra.for_summary(s("blood_pressure", "abc"))["items"], [])


class CompleteTests(Base):
    def test_patient_gets_advice_after_results(self):
        self.request_as(self.a, "temperature")
        req = MedicalTestRequest.objects.get(patient=self.a)
        sess = self.accept_and_start(req)
        self.run_minutes(sess, 3)
        from . import test_requests as svc
        svc.complete(req, self.op)
        note = Notification.objects.filter(recipient=self.a, test_request=req, title__startswith="Advice on your results").get()
        self.assertIn("not a diagnosis", note.message)
        self.assertIn("SIMULATED", note.message)
        d = svc.as_dict(req)
        self.assertTrue(d["advice"]["items"])
        # simulated values never raise a staff alert about the patient's body
        self.assertFalse(Notification.objects.filter(test_request=req, title="Test result needs attention").exists())
