"""Medical test workflow: operator handles the request, the patient chooses a method that can really measure it."""
import uuid
from datetime import timedelta

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from notifications.models import Notification
from . import test_methods as tm, test_requests as tr
from .models import IoTDevice, MedicalTestRequest as R, VitalSignReading

HR_DEV = {"device_identifier": "HR:01", "kind": "heart_rate", "name": "Polar H10"}
TOKEN = "bridge-test-token"


class TestMethodsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def setUp(self):
        self.p1, self.p2 = User.objects.get(username="patient1"), User.objects.get(username="patient2")
        self.op, self.admin = User.objects.get(username="operator"), User.objects.get(username="admin")
        self.api = APIClient()
        self.api.force_authenticate(self.p1)

    def handled(self, tests, patient=None):
        req = tr.create_request(patient or self.p1, tests)
        tr.accept(req, self.op)  # HANDLE REQUEST
        return req

    def method(self, req, m, device="", api=None):
        return (api or self.api).post(f"/api/tests/{req.reference}/method/", {"method": m, "device": device}, format="json")

    def reading(self, req, body, api=None):
        return (api or self.api).post(f"/api/tests/{req.reference}/readings/", body, format="json")

    def stage(self, req):
        req.refresh_from_db()
        return tm.stage(req)

    # 1. physical heart rate
    def test_physical_heart_rate(self):
        from . import my_devices
        my_devices.register_bluetooth(self.p1, HR_DEV)
        my_devices.register_bluetooth(self.p1, {"device_identifier": "TH:01", "kind": "thermometer", "name": "Therm"})
        req = self.handled(["heart_rate"])
        self.assertEqual(self.stage(req), "WAITING_FOR_PATIENT")
        opts = self.api.get(f"/api/tests/{req.reference}/method/").data["workflow"]
        devices = opts["tests"][0]["devices"]
        self.assertEqual([d["name"] for d in devices], ["Polar H10"])  # the thermometer is filtered out
        methods = {m["code"]: m["available"] for m in opts["methods"]}
        self.assertEqual(methods, {"physical": True, "phone": True, "manual": False, "simulated": True})
        self.assertEqual(self.method(req, "physical").status_code, 200)
        self.assertEqual(self.stage(req), "MEASUREMENT_IN_PROGRESS")
        self.assertEqual(self.reading(req, {"heart_rate_bpm": 900, "device": HR_DEV}).status_code, 400)  # invalid
        r = self.reading(req, {"heart_rate_bpm": 78, "device": HR_DEV})
        self.assertEqual(r.status_code, 201, r.content)
        self.reading(req, {"heart_rate_bpm": 78, "device": HR_DEV})  # double tap
        self.assertEqual(req.readings.count(), 1)
        self.assertEqual(self.stage(req), "AWAITING_OPERATOR_REVIEW")
        self.assertTrue(self.op.notifications.filter(title__startswith="New result").exists())
        d = tr.as_dict(req)
        self.assertEqual(d["summary"]["heart_rate_bpm"]["source_label"], "PHYSICAL_DEVICE")
        tr.complete(req, self.op)  # REVIEW RESULT
        req.refresh_from_db()
        self.assertEqual((self.stage(req), req.reviewed_by), ("REVIEWED", self.op))

    # 2. phone camera heart rate, linked to the test as PHONE_ESTIMATE
    def test_virtual_heart_rate_by_camera(self):
        req = self.handled(["heart_rate"])
        self.assertEqual(self.method(req, "phone").status_code, 200)
        body = {"client_id": str(uuid.uuid4()), "kind": "heart_rate", "status": "estimated", "value": 76,
                "source": "phone_camera", "method": "ppg", "measured_at": timezone.now().isoformat(),
                "quality": {"quality": 0.8}, "test_request": req.reference}
        self.assertIn(self.api.post("/api/measurements/", body, format="json").status_code, (200, 201))
        self.api.post("/api/measurements/", body, format="json")  # retry of the same measurement
        r = req.readings.get()
        self.assertEqual((r.source, r.heart_rate_bpm, r.device), ("phone", 76, None))
        self.assertEqual(tr.as_dict(req)["summary"]["heart_rate_bpm"]["source_label"], "PHONE_ESTIMATE")

    def test_poor_camera_signal_is_a_failure_not_a_value(self):
        req = self.handled(["heart_rate"])
        self.method(req, "phone")
        body = {"client_id": str(uuid.uuid4()), "kind": "heart_rate", "status": "inconclusive", "source": "phone_camera",
                "method": "ppg", "measured_at": timezone.now().isoformat(), "failure_reason": "poor signal",
                "test_request": req.reference}
        self.api.post("/api/measurements/", body, format="json")
        self.assertFalse(req.readings.exists())
        self.assertEqual(self.stage(req), "FAILED")
        self.assertTrue(self.op.notifications.filter(title__startswith="Measurement failed").exists())

    # 3. blood pressure by manual entry
    def test_blood_pressure_manual(self):
        req = self.handled(["blood_pressure"])
        methods = {m["code"]: m["available"] for m in tm.options(req)["methods"]}
        self.assertEqual((methods["phone"], methods["manual"], methods["physical"]), (False, True, False))
        self.assertEqual(self.method(req, "phone").status_code, 400)  # a camera never measures blood pressure
        self.method(req, "manual")
        self.assertEqual(self.reading(req, {"source": "manual", "systolic_mmhg": 80, "diastolic_mmhg": 90}).status_code, 400)
        self.assertEqual(self.reading(req, {"source": "bluetooth", "systolic_mmhg": 120, "diastolic_mmhg": 80,
                                            "device": HR_DEV}).status_code, 400)  # does not match the chosen method
        self.assertEqual(self.reading(req, {"source": "manual", "systolic_mmhg": 121, "diastolic_mmhg": 79}).status_code, 201)
        self.assertEqual(tr.as_dict(req)["summary"]["blood_pressure"]["source_label"], "MANUAL_ENTRY")

    # 4. nothing can measure SpO2 except a pulse oximeter
    def test_no_compatible_device(self):
        req = self.handled(["spo2"])
        o = tm.options(req)
        self.assertIn("pulse oximeter", o["tests"][0]["note"])
        self.assertEqual({m["code"]: m["available"] for m in o["methods"]},
                         {"physical": False, "phone": False, "manual": False, "simulated": True})
        for m in ("physical", "phone", "manual"):
            self.assertEqual(self.method(req, m).status_code, 400, m)

    # 5. device disconnects: no false reading, retry possible
    def test_disconnect_failure_and_switch(self):
        from . import my_devices
        dev = my_devices.register_bluetooth(self.p1, HR_DEV)
        req = self.handled(["heart_rate"])
        self.method(req, "physical")
        my_devices.set_bluetooth(self.p1, dev.pk, False)
        self.api.post(f"/api/tests/{req.reference}/failure/", {"reason": "Device disconnected"}, format="json")
        self.assertEqual(self.reading(req, {"heart_rate_bpm": 70, "device": HR_DEV}).status_code, 400)
        self.assertFalse(req.readings.exists())
        self.assertEqual(self.stage(req), "FAILED")
        self.assertEqual(self.method(req, "phone").status_code, 200)  # patient switches method
        self.assertEqual(self.stage(req), "MEASUREMENT_IN_PROGRESS")

    def test_simulated_method_runs_the_existing_test_devices(self):
        req = self.handled(["temperature"])
        self.method(req, "simulated")
        req.refresh_from_db()
        # Start Simulation only prepares the devices: nothing runs until they are connected and Start Test is pressed
        self.assertEqual(req.session.status, "ready")
        self.assertEqual(self.stage(req), "CONNECT_DEVICES")
        self.client.force_login(self.p1)
        url = reverse("patient_sim_action", args=[req.reference])
        r = self.client.post(url, {"action": "start"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)  # devices not connected yet
        for d in req.session.devices.all():
            self.assertEqual(self.client.post(url, {"action": "connect", "device": d.pk},
                                              content_type="application/json").status_code, 200)
        r = self.client.post(url, {"action": "start"}, content_type="application/json")
        self.assertEqual(r.status_code, 200)
        req.session.refresh_from_db()
        self.assertEqual(req.session.status, "running")
        from . import simulation
        for _ in range(3):  # the virtual thermometer transmits every third step
            req.session.__class__.objects.filter(pk=req.session.pk).update(last_tick_at=timezone.now() - timedelta(seconds=60))
            simulation.tick(req.session)
        self.assertTrue(req.readings.filter(source="simulated").exists())
        self.assertIn("Simulated test started", "".join(Notification.objects.filter(
            recipient__role="operator").values_list("title", flat=True)))
        self.assertEqual(self.client.get(reverse("patient_sim_devices", args=[req.reference])).status_code, 200)
        self.method(req, "manual")  # switching away stops the simulation
        req.session.refresh_from_db()
        self.assertEqual(req.session.status, "stopped")

    # 6. USB board chosen for the test: its readings reach the test
    @override_settings(ARDUINO_BRIDGE_TOKEN=TOKEN)
    def test_usb_board_reading_reaches_the_test(self):
        IoTDevice.objects.create(device_id="B1", name="Board", mode="REAL", approved=True, patient=self.p1,
                                 sensor_state={"heart_rate": "VALID"})
        req = self.handled(["heart_rate"])
        self.assertEqual(self.method(req, "physical", device="usb-B1").status_code, 200)
        msg = {"type": "reading", "device_id": "B1", "sensor_type": "heart_rate", "value": 81, "unit": "bpm",
               "status": "VALID", "source": "REAL", "boot_id": "b", "seq": 1, "received_at": timezone.now().isoformat()}
        APIClient().post("/api/iot/ingest/", {"messages": [msg]}, format="json", HTTP_X_BRIDGE_TOKEN=TOKEN)
        r = req.readings.get()
        self.assertEqual((r.heart_rate_bpm, r.source), (81, "bluetooth"))

    # rules
    def test_permissions_isolation_and_states(self):
        req = self.handled(["heart_rate"], patient=self.p2)
        self.assertEqual(self.method(req, "phone").status_code, 404)  # not mine
        mine = tr.create_request(self.p1, ["temperature"])
        self.assertEqual(self.method(mine, "manual").status_code, 400)  # not handled yet
        tr.accept(mine, self.op)
        tr.cancel(mine, self.p1)
        self.assertEqual(self.method(mine, "manual").status_code, 400)  # cancelled
        op = APIClient()
        op.force_authenticate(self.op)
        self.assertNotEqual(self.method(req, "phone", api=op).status_code, 200)

    def test_operator_retry_and_pages(self):
        req = self.handled(["temperature"])
        self.method(req, "manual")
        self.reading(req, {"source": "manual", "temperature_c": 37.2})
        self.client.force_login(self.op)
        page = self.client.get(reverse("test_request_detail", args=[req.reference]))
        self.assertContains(page, "AWAITING_OPERATOR_REVIEW")
        self.assertContains(page, "MANUAL_ENTRY")
        self.client.post(reverse("test_request_action", args=[req.reference]), {"action": "retry", "note": "again"})
        self.assertEqual(self.stage(req), "WAITING_FOR_PATIENT")
        self.assertEqual(req.readings.count(), 1)  # history kept
        self.assertTrue(self.p1.notifications.filter(title="Please measure again").exists())
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("dashboard")), "waiting for the patient")
        self.client.force_login(self.p1)
        self.assertContains(self.client.get(reverse("patient_test_detail", args=[req.reference])), "Start my test")

    def test_older_app_reading_without_method_still_works(self):
        req = self.handled(["heart_rate"])
        R.objects.filter(pk=req.pk).update(status="testing")
        self.assertEqual(self.reading(req, {"heart_rate_bpm": 72, "device": HR_DEV}).status_code, 201)
        req.refresh_from_db()
        self.assertEqual(req.method, "physical")
        other = self.handled(["temperature"], patient=self.p1)
        R.objects.filter(pk=other.pk).update(status="testing")
        bad = {"device_identifier": "X:9", "kind": "simulator", "name": "Fake"}
        self.assertEqual(self.reading(other, {"temperature_c": 37.0, "device": bad}).status_code, 400)  # unsupported kind


class VirtualSimulationPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def setUp(self):
        self.p1, self.p2 = User.objects.get(username="patient1"), User.objects.get(username="patient2")
        self.op = User.objects.get(username="operator")
        self.req = tr.create_request(self.p1, ["temperature", "blood_pressure"])
        tr.accept(self.req, self.op)
        api = APIClient()
        api.force_authenticate(self.p1)
        api.post(f"/api/tests/{self.req.reference}/method/", {"method": "simulated"}, format="json")
        self.req.refresh_from_db()

    def test_only_the_devices_needed_for_the_tests_are_shown_disconnected(self):
        self.client.force_login(self.p1)
        d = self.client.get(reverse("patient_sim_state", args=[self.req.reference])).json()
        self.assertEqual(sorted(x["kind"] for x in d["devices"]), ["blood_pressure", "thermometer"])
        self.assertFalse(any(x["connected"] for x in d["devices"]))
        self.assertFalse(d["all_connected"])
        self.assertEqual(d["readings"], [])

    def test_other_patients_and_staff_cannot_drive_the_devices(self):
        for u in (self.p2, self.op):
            self.client.force_login(u)
            r = self.client.post(reverse("patient_sim_action", args=[self.req.reference]), {"action": "start"},
                                 content_type="application/json")
            self.assertEqual(r.status_code, 404)

    def test_readings_after_start_reach_the_operator_test_page(self):
        from . import simulation
        self.client.force_login(self.p1)
        url = reverse("patient_sim_action", args=[self.req.reference])
        for dev in self.req.session.devices.all():
            self.client.post(url, {"action": "connect", "device": dev.pk}, content_type="application/json")
        self.client.post(url, {"action": "start"}, content_type="application/json")
        s = self.req.session
        for _ in range(4):
            type(s).objects.filter(pk=s.pk).update(last_tick_at=timezone.now() - timedelta(seconds=60))
            simulation.tick(s)
        self.assertTrue(self.req.readings.filter(source="simulated").exists())
        self.client.force_login(self.op)
        data = self.client.get(reverse("test_data", args=[self.req.reference])).json()
        self.assertTrue(data["readings"] and all(r["simulated"] for r in data["readings"]))
