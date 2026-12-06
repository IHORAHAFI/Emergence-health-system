"""Patients connect and manage their own devices; operators and admins only watch the readings."""
from datetime import timedelta

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from . import my_devices, proactive
from .models import IoTDevice, MedicalDevice, SensorReading, VitalSignReading

TOKEN = "bridge-test-token"
DEV = {"device_identifier": "AA:BB:CC:01", "kind": "heart_rate", "name": "Polar H10"}


def hello(device_id, mode="SIMULATED"):
    return {"type": "hello", "device_id": device_id, "mode": mode, "fw": "1.0", "interval_ms": 1000,
            "boot_id": "b1", "received_at": timezone.now().isoformat()}


def reading(device_id, seq, value=76, source="SIMULATED"):
    return {"type": "reading", "device_id": device_id, "sensor_type": "heart_rate", "value": value, "unit": "bpm",
            "status": "VALID", "source": source, "boot_id": "b1", "seq": seq, "received_at": timezone.now().isoformat()}


@override_settings(ARDUINO_BRIDGE_TOKEN=TOKEN)
class PatientDevicesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def setUp(self):
        self.p1, self.p2 = User.objects.get(username="patient1"), User.objects.get(username="patient2")
        self.op, self.admin = User.objects.get(username="operator"), User.objects.get(username="admin")
        self.api = self.client_for(self.p1)

    def client_for(self, u):
        c = APIClient()
        c.force_authenticate(u)
        return c

    def bridge(self, msgs, code=None):
        body = {"port": "COM3", "messages": msgs, **({"pair_code": code} if code else {})}
        return APIClient().post("/api/iot/ingest/", body, format="json", HTTP_X_BRIDGE_TOKEN=TOKEN)

    # ------------------------------------------------ Bluetooth
    def test_bluetooth_connect_send_disconnect_reconnect(self):
        self.api.post("/api/home-monitoring/consent/")
        r = self.api.post("/api/devices/bluetooth/", {"device": DEV}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        d = self.api.get("/api/devices/").data["devices"][0]
        self.assertEqual((d["state"], d["readings_sent"], d["latest"]), ("waiting", 0, None))  # not "receiving" yet
        at = timezone.now().isoformat()
        r = self.api.post("/api/home-monitoring/readings/", {"heart_rate_bpm": 76, "measured_at": at, "device": DEV},
                          format="json")
        self.assertEqual(r.status_code, 201, r.content)
        again = self.api.post("/api/home-monitoring/readings/", {"heart_rate_bpm": 76, "measured_at": at, "device": DEV},
                              format="json")
        self.assertTrue(again.data["duplicate"])  # a retry after a lost answer is not stored twice
        self.assertEqual(VitalSignReading.objects.filter(patient=self.p1).count(), 1)
        d = self.api.get("/api/devices/").data["devices"][0]
        self.assertEqual((d["state"], d["readings_sent"], d["latest"]["source"]), ("receiving", 1, "MEASURED"))
        self.assertEqual(d["latest"]["values"][0]["value"], "76")
        pk = d["id"]
        self.assertEqual(self.api.post(f"/api/devices/bluetooth/{pk}/", {"connected": False}, format="json").status_code, 200)
        r = self.api.post("/api/home-monitoring/readings/", {"heart_rate_bpm": 80, "device": DEV}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("disconnected", str(r.data))
        self.assertEqual(VitalSignReading.objects.filter(patient=self.p1).count(), 1)  # history kept
        self.api.post("/api/devices/bluetooth/", {"device": DEV}, format="json")  # connecting again
        self.assertEqual(self.api.post("/api/home-monitoring/readings/", {"heart_rate_bpm": 80, "device": DEV},
                                       format="json").status_code, 201)

    def test_consent_withdrawal_stops_new_readings_and_keeps_old(self):
        self.api.post("/api/home-monitoring/consent/")
        self.api.post("/api/devices/bluetooth/", {"device": DEV}, format="json")
        self.api.post("/api/home-monitoring/readings/", {"heart_rate_bpm": 76, "device": DEV}, format="json")
        self.api.delete("/api/home-monitoring/consent/")
        self.assertFalse(self.api.get("/api/devices/").data["consent"])
        self.assertEqual(self.api.post("/api/home-monitoring/readings/", {"heart_rate_bpm": 77, "device": DEV},
                                       format="json").status_code, 400)
        self.assertEqual(VitalSignReading.objects.filter(patient=self.p1).count(), 1)

    def test_invalid_and_unsupported(self):
        self.assertEqual(self.api.post("/api/devices/bluetooth/", {"device": {"kind": "heart_rate"}}, format="json").status_code, 400)
        self.assertEqual(self.api.post("/api/devices/bluetooth/", {"device": {**DEV, "kind": "simulator"}},
                                       format="json").status_code, 400)
        self.api.post("/api/home-monitoring/consent/")
        self.api.post("/api/devices/bluetooth/", {"device": DEV}, format="json")
        self.assertEqual(self.api.post("/api/home-monitoring/readings/", {"heart_rate_bpm": 900, "device": DEV},
                                       format="json").status_code, 400)

    def test_simulator_devices_are_not_presented_as_own(self):
        from .models import MedicalDevice as MD
        MD.objects.create(patient=self.p1, kind="heart_rate", name="Heart-rate sensor (virtual)", device_identifier="VHR-1",
                          is_simulated=True)
        d = self.api.get("/api/devices/").data["devices"][0]
        self.assertEqual((d["state"], d["simulated"]), ("simulated", True))
        self.assertEqual(my_devices.staff_overview(self.op)["rows"][0]["simulated"], True)

    def test_patients_never_see_or_change_each_other(self):
        self.api.post("/api/devices/bluetooth/", {"device": DEV}, format="json")
        other = self.client_for(self.p2)
        self.assertEqual(other.get("/api/devices/").data["devices"], [])
        pk = MedicalDevice.objects.get(patient=self.p1).pk
        self.assertEqual(other.post(f"/api/devices/bluetooth/{pk}/", {"connected": False}, format="json").status_code, 400)
        self.assertTrue(MedicalDevice.objects.get(pk=pk).connected)
        self.assertEqual(self.client_for(self.op).get("/api/devices/").status_code, 403)  # staff do not pair devices

    # ------------------------------------------------ USB boards
    def test_usb_pairing_with_code(self):
        r = self.api.post("/api/devices/usb/pair/", {"device_id": "BOARD_7"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        code = r.data["code"]
        self.assertEqual(len(code), 6)
        # without the code the board is refused and not linked
        res = self.bridge([hello("BOARD_7"), reading("BOARD_7", 1)]).data
        self.assertEqual(res["results"][1]["result"], "rejected")
        self.assertIsNone(IoTDevice.objects.get(device_id="BOARD_7").patient)
        # a wrong code changes nothing
        self.assertEqual(self.bridge([hello("BOARD_7")], code="000000" if code != "000000" else "111111").data["paired"], [])
        # the right code links the board to this patient and its readings are accepted
        res = self.bridge([hello("BOARD_7"), reading("BOARD_7", 2)], code=code).data
        self.assertEqual(res["paired"], ["BOARD_7"])
        self.assertEqual(res["results"][1]["result"], "saved")
        dev = IoTDevice.objects.get(device_id="BOARD_7")
        self.assertEqual((dev.patient, dev.approved, dev.mode), (self.p1, True, "SIMULATED"))
        self.assertEqual(SensorReading.objects.get().patient, self.p1)
        d = [x for x in self.api.get("/api/devices/").data["devices"] if x["kind"] == "usb"][0]
        self.assertEqual((d["state"], d["simulated"], d["readings_sent"]), ("receiving", True, 1))
        self.assertEqual(self.bridge([hello("BOARD_7")], code=code).data["paired"], [])  # a code works once

    def test_usb_code_expires_and_board_of_another_patient(self):
        code = self.api.post("/api/devices/usb/pair/", {"device_id": "BOARD_8"}, format="json").data["code"]
        IoTDevice.objects.filter(device_id="BOARD_8").update(pairing_expires=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.bridge([hello("BOARD_8")], code=code).data["paired"], [])
        IoTDevice.objects.filter(device_id="BOARD_8").update(patient=self.p2, approved=True)
        r = self.client_for(self.p1).post("/api/devices/usb/pair/", {"device_id": "BOARD_8"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_usb_unpair_keeps_readings(self):
        code = self.api.post("/api/devices/usb/pair/", {"device_id": "BOARD_9"}, format="json").data["code"]
        self.bridge([hello("BOARD_9"), reading("BOARD_9", 1)], code=code)
        self.assertEqual(self.client_for(self.p2).delete("/api/devices/usb/BOARD_9/").status_code, 400)
        self.assertEqual(self.api.delete("/api/devices/usb/BOARD_9/").status_code, 204)
        dev = IoTDevice.objects.get(device_id="BOARD_9")
        self.assertEqual((dev.patient, dev.approved), (None, False))
        self.assertEqual(SensorReading.objects.filter(patient=self.p1).count(), 1)
        self.assertEqual(self.bridge([reading("BOARD_9", 2)]).data["results"][0]["result"], "rejected")

    def test_real_board_cannot_send_simulated_after_pairing(self):
        code = self.api.post("/api/devices/usb/pair/", {"device_id": "BOARD_R"}, format="json").data["code"]
        self.bridge([hello("BOARD_R", mode="REAL")], code=code)
        self.assertEqual(IoTDevice.objects.get(device_id="BOARD_R").mode, "REAL")
        self.assertEqual(self.bridge([reading("BOARD_R", 1, source="SIMULATED")]).data["results"][0]["result"], "rejected")

    # ------------------------------------------------ staff
    def test_staff_overview_and_alert(self):
        self.api.post("/api/home-monitoring/consent/")
        self.api.post("/api/devices/bluetooth/", {"device": DEV}, format="json")
        self.api.post("/api/home-monitoring/readings/", {"heart_rate_bpm": 150, "spo2_pct": 85, "device": DEV}, format="json")
        o = my_devices.staff_overview(self.op)
        self.assertEqual((o["patients"], o["receiving"]), (1, 1))
        self.assertIsNone(my_devices.staff_overview(User.objects.get(username="chuk_staff")))
        self.assertIsNone(my_devices.staff_overview(self.p1))
        self.client.force_login(self.admin)
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "Patient devices")
        self.assertContains(page, "Sending now")
        r = VitalSignReading.objects.get(patient=self.p1)
        self.assertIn(r.risk, ("medium", "high"))  # concerning reading was checked by the existing rules

    def test_patient_page(self):
        self.client.force_login(self.p1)
        r = self.client.get(reverse("my_devices"))
        self.assertContains(r, "Get pairing code")
        self.assertContains(r, proactive.HOME_CONSENT_TEXT[:40])
        self.client.force_login(self.op)
        self.assertEqual(self.client.get(reverse("my_devices")).status_code, 403)


class VirtualKitTests(TestCase):
    """A patient without hardware runs the admin simulator's five virtual devices for themself (SIMULATED)."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def setUp(self):
        self.p1, self.p2 = User.objects.get(username="patient1"), User.objects.get(username="patient2")
        self.api = APIClient()
        self.api.force_authenticate(self.p1)

    def advance(self, steps=6):
        from .models import SimulationSession
        from . import home_vitals
        for _ in range(steps):
            SimulationSession.objects.filter(patient=self.p1, status="running").update(
                last_tick_at=timezone.now() - timedelta(seconds=60))
            home_vitals.tick_running(self.p1)

    def test_start_send_and_label(self):
        r = self.api.post("/api/devices/virtual/", {"action": "start", "scenario": "tachycardia"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(r.data["devices"]), 5)
        self.advance()
        v = self.api.get("/api/devices/").data["virtual"]
        hr = next(d for d in v["devices"] if d["kind"] == "heart_rate")
        self.assertGreater(hr["transmissions"], 0)
        self.assertEqual(hr["values"][0]["unit"], "bpm")
        self.assertLess(hr["battery"], 100)
        rows = VitalSignReading.objects.filter(patient=self.p1, heart_rate_bpm__isnull=False)
        self.assertTrue(rows.exists())
        self.assertFalse(rows.exclude(source="simulated").exists())          # never stored as a real measurement
        self.assertFalse(rows.filter(emergency__isnull=False).exists())      # never attached to an emergency
        hist = self.api.get("/api/devices/").data["history"]
        self.assertTrue(hist and all(h["source"] == "SIMULATED" for h in hist))
        own = [d for d in self.api.get("/api/devices/").data["devices"] if not d["simulated"]]
        self.assertEqual(own, [])                                            # not listed as the patient's hardware

    def test_device_controls_and_stop(self):
        dev = self.api.post("/api/devices/virtual/", {"action": "start"}, format="json").data["devices"][0]
        r = self.api.post(f"/api/devices/virtual/{dev['id']}/", {"action": "disconnect"}, format="json")
        self.assertEqual(next(d for d in r.data["devices"] if d["id"] == dev["id"])["state"], "disconnected")
        before = next(d for d in r.data["devices"] if d["id"] == dev["id"])["transmissions"]
        self.advance()
        after = next(d for d in self.api.get("/api/devices/").data["virtual"]["devices"] if d["id"] == dev["id"])
        self.assertEqual(after["transmissions"], before)                    # a disconnected device sends nothing
        self.assertEqual(self.api.post(f"/api/devices/virtual/{dev['id']}/", {"action": "fly"}, format="json").status_code, 400)
        self.assertFalse(self.api.post("/api/devices/virtual/", {"action": "stop"}, format="json").data["running"])
        n = VitalSignReading.objects.filter(patient=self.p1).count()
        self.advance()
        self.assertEqual(VitalSignReading.objects.filter(patient=self.p1).count(), n)  # stopped: no more readings

    def test_isolation_permissions_and_one_generator(self):
        from .models import SimulationSession
        dev = self.api.post("/api/devices/virtual/", {"action": "start"}, format="json").data["devices"][0]
        other = APIClient()
        other.force_authenticate(self.p2)
        self.assertEqual(other.post(f"/api/devices/virtual/{dev['id']}/", {"action": "disconnect"}, format="json").status_code, 400)
        self.assertFalse(other.get("/api/devices/").data["virtual"]["running"])
        op = APIClient()
        op.force_authenticate(User.objects.get(username="operator"))
        self.assertEqual(op.post("/api/devices/virtual/", {"action": "start"}, format="json").status_code, 403)
        self.api.post("/api/devices/virtual/", {"action": "start", "scenario": "fever"}, format="json")
        self.assertEqual(SimulationSession.objects.filter(patient=self.p1, status="running").count(), 1)
        self.assertEqual(self.api.post("/api/devices/virtual/", {"action": "start", "scenario": "nope"},
                                       format="json").status_code, 400)

    def test_works_with_a_normal_browser_login(self):
        self.client.force_login(self.p1)  # session login: request.user is a lazy object, as in a real browser
        r = self.client.post("/api/devices/virtual/", {"action": "start", "scenario": "normal"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        dev = r.json()["devices"][0]["id"]
        self.assertEqual(self.client.post(f"/api/devices/virtual/{dev}/", {"action": "disconnect"},
                                          content_type="application/json").status_code, 200)
        self.assertEqual(self.client.post("/api/devices/usb/pair/", {"device_id": "BOARD_S"},
                                          content_type="application/json").status_code, 201)
        self.assertEqual(self.client.post("/api/devices/bluetooth/", {"device": DEV},
                                          content_type="application/json").status_code, 201)
        self.assertEqual(self.client.post("/api/devices/virtual/", {"action": "stop"},
                                          content_type="application/json").status_code, 200)

    def test_operator_home_vitals_unchanged(self):
        from . import home_vitals
        s = home_vitals.start(self.p1, User.objects.get(username="operator"), "fever", 10)
        self.assertEqual(s.devices.count(), 2)  # operator demo: thermometer + blood pressure only, no heart rate
        self.assertFalse(self.api.get("/api/devices/").data["virtual"]["running"])


class DeviceChoiceAfterAcceptTests(TestCase):
    """Once an operator accepts a request, the patient is offered: connect a device, or use virtual devices."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def setUp(self):
        from emergency import services
        self.p1, self.op = User.objects.get(username="patient1"), User.objects.get(username="operator")
        with self.captureOnCommitCallbacks(execute=True):
            self.em = services.create_emergency(self.p1, {"emergency_type": "other", "latitude": -1.95, "longitude": 30.06,
                                                          "location_source": "gps", "location_consent": True},
                                                allow_duplicate=True)
        self.client.force_login(self.p1)

    def track(self):
        return self.client.get(reverse("track", args=[self.em.reference]))

    def test_box_appears_only_after_accept_and_starts_virtual(self):
        from emergency import services
        self.assertNotContains(self.track(), "I have no device: use virtual devices")
        services.accept_emergency(self.em, self.op)
        self.assertTrue(self.p1.notifications.filter(message__contains="My devices").exists())
        r = self.track()
        self.assertContains(r, "Connect my own device")
        self.assertContains(r, "I have no device: use virtual devices")
        self.assertContains(self.client.get(reverse("patient_home")), "I have no device: use virtual devices")
        r = self.client.post(reverse("start_virtual_devices"))
        self.assertRedirects(r, reverse("my_devices") + "#t-virtual", fetch_redirect_response=False)
        from . import home_vitals
        self.assertIsNotNone(home_vitals.kit_session(self.p1))
        self.assertContains(self.track(), "See my virtual devices")  # no second start button

    def test_own_device_replaces_the_choice(self):
        from emergency import services
        services.accept_emergency(self.em, self.op)
        my_devices.register_bluetooth(self.p1, DEV)
        r = self.track()
        self.assertContains(r, "Your device is connected")
        self.assertNotContains(r, "I have no device: use virtual devices")

    def test_others_never_see_it_and_get_is_refused(self):
        from emergency import services
        services.accept_emergency(self.em, self.op)
        self.client.force_login(self.op)
        self.assertNotContains(self.client.get(reverse("track", args=[self.em.reference])), "use virtual devices")
        self.assertEqual(self.client.post(reverse("start_virtual_devices")).status_code, 403)
        self.client.force_login(self.p1)
        self.assertEqual(self.client.get(reverse("start_virtual_devices")).status_code, 405)

    def test_accepted_test_request_shows_it(self):
        from . import test_requests as tr
        from .models import MedicalTestRequest as R
        req = R.objects.create(patient=self.p1, tests=["temperature"])
        self.assertNotContains(self.client.get(reverse("patient_test_detail", args=[req.reference])), "use virtual devices")
        tr.accept(req, self.op)
        page = self.client.get(reverse("patient_test_detail", args=[req.reference]))
        self.assertContains(page, "Start my test")  # the method choice for this test (test_methods.py)


class GraphDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_data", verbosity=0)

    def setUp(self):
        self.p1, self.p2 = User.objects.get(username="patient1"), User.objects.get(username="patient2")
        self.op = User.objects.get(username="operator")
        proactive.give_home_consent(self.p1)
        my_devices.register_bluetooth(self.p1, DEV)
        proactive.record_home_reading(self.p1, {"heart_rate_bpm": 71}, "bluetooth", DEV)
        proactive.record_home_reading(self.p1, {"systolic_mmhg": 124, "diastolic_mmhg": 81}, "manual", None, entered_by=self.p1)

    def test_series_has_values_and_sources_oldest_first(self):
        s = my_devices.series(self.p1)
        self.assertEqual([r["source"] for r in s], ["MEASURED", "MANUAL"])
        self.assertEqual((s[0]["heart_rate_bpm"], s[1]["systolic_mmhg"], s[1]["diastolic_mmhg"]), (71.0, 124.0, 81.0))
        self.assertNotIn("temperature_c", s[0])  # nothing invented for what was not measured
        api = APIClient()
        api.force_authenticate(self.p1)
        self.assertEqual(len(api.get("/api/devices/").data["series"]), 2)
        api.force_authenticate(self.p2)
        self.assertEqual(api.get("/api/devices/").data["series"], [])  # never another patient's readings

    def test_staff_graph_endpoint_permissions(self):
        url = reverse("patient_series", args=[self.p1.pk])
        self.client.force_login(self.op)
        self.assertEqual(len(self.client.get(url).json()["series"]), 2)
        self.assertContains(self.client.get(reverse("patient_detail", args=[self.p1.pk])), "vitals-charts")
        for name in ("patient2", "chuk_staff"):
            self.client.force_login(User.objects.get(username=name))
            self.assertEqual(self.client.get(url).status_code, 403, name)
