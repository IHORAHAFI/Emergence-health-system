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
        self.assertNotIn("this analysis only shows how it works", note.message)
        self.assertNotIn("not a measurement of your body", note.message)  # removed from the advice on request
        d = svc.as_dict(req)
        self.assertTrue(d["advice"]["items"])
        # simulated values never raise a staff alert about the patient's body
        self.assertFalse(Notification.objects.filter(test_request=req, title="Test result needs attention").exists())


class AdvisorTests(Base):
    """The analysis engine on real stored readings (manual entries, so not simulated)."""

    def make(self, rows, allergies="", conditions=""):
        from datetime import timedelta
        from django.utils import timezone
        from .models import VitalSignReading
        prof = self.a.patient_profile
        prof.allergies, prof.chronic_conditions = allergies, conditions
        prof.save()
        req = MedicalTestRequest.objects.create(patient=self.a, tests=list(MedicalTestRequest.TESTS), status="completed")
        now = timezone.now()
        for n, values in enumerate(rows):
            VitalSignReading.objects.create(test_request=req, patient=self.a, source="manual",
                                            measured_at=now - timedelta(minutes=len(rows) - n), **values)
        from . import clinical_advisor
        return clinical_advisor.analyze(req)

    NORMAL = {"temperature_c": 36.8, "heart_rate_bpm": 72, "spo2_pct": 98, "systolic_mmhg": 115, "diastolic_mmhg": 75,
              "respiratory_rate": 15}

    def test_normal_values(self):
        a = self.make([self.NORMAL])
        self.assertEqual(a["level"], "normal")
        self.assertFalse(a["patterns"])
        self.assertNotIn("http", str(a))  # no links anywhere

    def test_fever_gives_paracetamol_and_malaria_test(self):
        a = self.make([{**self.NORMAL, "temperature_c": 38.9, "heart_rate_bpm": 110}])
        self.assertEqual(a["level"], "see")
        self.assertIn("Your body may be fighting an infection", [p["title"] for p in a["patterns"]])
        self.assertTrue(any("Paracetamol" in m for m in a["medicines"]))
        self.assertTrue(any("malaria" in h for h in a["health_worker"]))

    def test_paracetamol_allergy_is_respected(self):
        a = self.make([{**self.NORMAL, "temperature_c": 38.9}], allergies="Paracetamol")
        self.assertFalse(any(m.startswith("Paracetamol can") for m in a["medicines"]))
        self.assertTrue(any("allergy to paracetamol" in m for m in a["medicines"]))

    def test_sepsis_pattern_is_urgent(self):
        a = self.make([{**self.NORMAL, "temperature_c": 39.2, "heart_rate_bpm": 125, "respiratory_rate": 24, "spo2_pct": 93}])
        self.assertEqual(a["level"], "urgent")
        self.assertIn("Signs of a serious infection", [p["title"] for p in a["patterns"]])

    def test_persistent_high_blood_pressure_in_known_hypertension(self):
        high = {**self.NORMAL, "systolic_mmhg": 152, "diastolic_mmhg": 96}
        a = self.make([high, high, high], conditions="Hypertension")
        titles = [p["title"] for p in a["patterns"]]
        self.assertTrue(any("despite known high blood pressure" in t for t in titles))
        self.assertTrue(any("Do not start, stop or double" in m for m in a["medicines"]))

    def test_low_oxygen_with_asthma_mentions_inhaler(self):
        a = self.make([{**self.NORMAL, "spo2_pct": 90, "respiratory_rate": 26}], conditions="asthma")
        self.assertEqual(a["level"], "urgent")
        self.assertTrue(any("inhaler" in m for m in a["medicines"]))

    def test_no_prescription_medicine_is_suggested(self):
        a = self.make([{**self.NORMAL, "temperature_c": 39.0, "systolic_mmhg": 160, "diastolic_mmhg": 100}])
        text = " ".join(a["medicines"]).lower()
        for word in ("amoxicillin", "artemether", "amlodipine", "take antibiotics"):
            self.assertNotIn(word, text)

    def test_admin_page(self):
        self.make([{**self.NORMAL, "temperature_c": 39.0}])
        self.client.force_login(self.op)
        r = self.client.get("/dashboard/results-analysis/")
        self.assertContains(r, "Results analysis")
        self.assertContains(r, "Paracetamol")
        self.client.force_login(self.b)
        self.assertNotEqual(self.client.get("/dashboard/results-analysis/").status_code, 200)


class PatientCompleteTests(Base):
    def test_patient_completes_own_running_test(self):
        self.request_as(self.a, "temperature")
        req = MedicalTestRequest.objects.get(patient=self.a)
        sess = self.accept_and_start(req)
        self.client.force_login(self.a)
        url = f"/patient/tests/{req.reference}/complete/"
        self.run_minutes(sess, 2)
        self.assertContains(self.client.get(f"/patient/tests/{req.reference}/"), "Complete my test")
        self.client.post(url)
        req.refresh_from_db()
        self.assertEqual(req.status, "completed")
        self.assertIsNone(req.reviewed_by)
        self.assertTrue(Notification.objects.filter(recipient=self.a, test_request=req,
                                                    title__startswith="Advice on your results").exists())
        page = self.client.get(f"/patient/tests/{req.reference}/")
        self.assertNotContains(page, "All measurements")

    def test_other_patient_cannot_complete(self):
        self.request_as(self.a, "temperature")
        req = MedicalTestRequest.objects.get(patient=self.a)
        self.accept_and_start(req)
        self.client.force_login(self.b)
        self.assertEqual(self.client.post(f"/patient/tests/{req.reference}/complete/").status_code, 404)
        req.refresh_from_db()
        self.assertEqual(req.status, "testing")


class MeasurementAnalysisTests(AdvisorTests):
    """Each recommendation must follow the patient's own numbers."""

    def texts(self, a):
        return [" ".join(m["analysis"]) + m["recommendation"] for m in a["measurements"]]

    def test_different_temperatures_give_different_text(self):
        seen = set()
        for t in (35.5, 36.8, 37.7, 38.4, 39.4, 40.4):
            a = self.make([{"temperature_c": t}])
            m = a["measurements"][0]
            self.assertIn(f"{t:.1f}", m["value"])
            seen.add(m["recommendation"])
        self.assertEqual(len(seen), 6)

    def test_statistics_and_trend_use_the_readings(self):
        a = self.make([{"temperature_c": v} for v in (37.0, 37.2, 37.6, 38.1, 38.5, 38.9)])
        m = a["measurements"][0]
        txt = " ".join(m["analysis"])
        self.assertIn("Over 6 readings it was between 37.0 and 38.9", txt)
        self.assertIn("rose during the test", txt)
        self.assertIn("4 of 6 readings were outside the usual range", txt)

    def test_compares_with_previous_test(self):
        from django.utils import timezone
        from datetime import timedelta
        self.make([{"temperature_c": 38.6}])
        MedicalTestRequest.objects.filter(patient=self.a).update(completed_at=timezone.now() - timedelta(days=2))
        a = self.make([{"temperature_c": 36.8}])
        txt = " ".join(a["measurements"][0]["analysis"])
        self.assertIn("averaged 38.6", txt)
        self.assertIn("come back to normal", txt)

    def test_blood_pressure_uses_both_numbers(self):
        a = self.make([{"systolic_mmhg": 128, "diastolic_mmhg": 92}])
        m = a["measurements"][0]
        self.assertEqual(m["value"], "128/92 mmHg")
        self.assertEqual(m["level"], "see")

    def test_one_dangerous_reading_is_not_hidden_by_a_good_last_one(self):
        a = self.make([{"spo2_pct": 89}, {"spo2_pct": 97}])
        m = a["measurements"][0]
        self.assertIn("At least one reading", " ".join(m["analysis"]))
        self.assertNotEqual(m["level"], "normal")

    def test_patient_message_contains_own_numbers(self):
        from . import clinical_advisor
        a = self.make([{"heart_rate_bpm": 118}, {"heart_rate_bpm": 122}])
        text = clinical_advisor.as_text(a)
        self.assertIn("122", text)
        self.assertIn("Over 2 readings", text)

    def test_blood_pressure_trend(self):
        a = self.make([{"systolic_mmhg": s, "diastolic_mmhg": 80} for s in (120, 125, 135, 145, 150, 158)])
        self.assertIn("rose during the test", " ".join(a["measurements"][0]["analysis"]))


class CompleteButtonTests(Base):
    def test_running_test_has_complete_button_in_list(self):
        self.request_as(self.a, "temperature")
        req = MedicalTestRequest.objects.get(patient=self.a)
        self.accept_and_start(req)
        self.client.force_login(self.a)
        self.assertContains(self.client.get("/patient/tests/"), f"/patient/tests/{req.reference}/complete/")
