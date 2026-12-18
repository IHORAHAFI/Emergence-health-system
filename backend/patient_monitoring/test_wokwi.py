"""The Wokwi ESP32 project (arduino/wokwi_monitor) speaks the protocol the backend accepts.

The lines below are written exactly as sketch.ino prints them, then pass through the real serial parser and
the real ingest code - the same path as the bridge (option A) and the Wi-Fi post (option B)."""
import json
import re
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path

from django.test import TestCase

from .bridge.serial_parser import parse_line
from .iot_ingest import ingest_batch
from .models import IoTDevice, SensorReading

WOKWI = Path(__file__).resolve().parents[2] / "arduino" / "wokwi_monitor"
BOOT = "1A2B3C4D"


def line(seq, sensor, value, unit, status="VALID"):  # format of sendReading() in sketch.ino
    return (f'{{"type":"reading","device_id":"WOKWI_ESP32_01","boot_id":"{BOOT}","seq":{seq},"uptime_ms":{seq * 5000},'
            f'"sensor_type":"{sensor}","value":{value},"unit":"{unit}","source":"SIMULATED","status":"{status}"}}')


HELLO = ('{"type":"hello","device_id":"WOKWI_ESP32_01","boot_id":"1A2B3C4D","fw":"1.0.0","mode":"SIMULATED",'
         '"interval_ms":5000,"sensors":["temperature","heart_rate","spo2"],"hardware":"wokwi-esp32"}')


def via_bridge(*lines, at=None):
    msgs = []
    for raw in lines:
        m = parse_line(raw.encode())
        m["received_at"] = at or datetime.now(timezone.utc).isoformat()  # what the bridge adds
        msgs.append(m)
    return [r["result"] for r in ingest_batch(msgs, port="rfc2217://localhost:4000")]


class WokwiProtocolTests(TestCase):
    def setUp(self):
        self.dev = IoTDevice.objects.create(device_id="WOKWI_ESP32_01", mode="SIMULATED", approved=True)

    def test_readings_are_stored_as_simulated(self):
        res = via_bridge(HELLO, line(1, "temperature", "36.8", "C"), line(2, "heart_rate", "76", "bpm"),
                         line(3, "spo2", "98", "%"))
        self.assertEqual(res, ["status", "saved", "saved", "saved"])
        self.assertEqual(SensorReading.objects.filter(device=self.dev, source="SIMULATED").count(), 3)
        self.assertFalse(SensorReading.objects.filter(device=self.dev, source="REAL").exists())

    def test_no_finger_sends_no_value_and_stores_nothing(self):
        res = via_bridge(line(1, "heart_rate", "null", "bpm", "NOT_CONNECTED"), line(2, "spo2", "null", "%", "NOT_CONNECTED"))
        self.assertEqual(res, ["status", "status"])
        self.assertFalse(SensorReading.objects.exists())
        self.dev.refresh_from_db()
        self.assertEqual(self.dev.sensor_state["spo2"], "NOT_CONNECTED")

    def test_out_of_range_temperature_is_stored_as_invalid_without_value(self):
        self.assertEqual(via_bridge(line(1, "temperature", "null", "C", "INVALID")), ["saved"])
        r = SensorReading.objects.get()
        self.assertEqual((r.status, r.value), ("INVALID", None))

    def test_a_device_registered_as_real_refuses_wokwi_data(self):
        self.dev.mode = "REAL"
        self.dev.save()
        self.assertEqual(via_bridge(line(1, "temperature", "36.8", "C")), ["rejected"])

    def test_wifi_mode_timestamp_is_accepted(self):  # option B adds "received_at" as ...Z from NTP
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(via_bridge(line(1, "spo2", "97", "%"), at=at), ["saved"])

    def test_project_files_match(self):
        diagram = json.loads((WOKWI / "diagram.json").read_text(encoding="utf-8"))
        wired = {b.split(":")[1] for a, b, *_ in diagram["connections"] if b.startswith("esp:")}
        sketch = (WOKWI / "sketch" / "sketch.ino").read_text(encoding="utf-8")
        pins = dict(re.findall(r"PIN_(\w+) = (\d+)", sketch))
        self.assertTrue(set(pins.values()) <= wired, (pins, wired))
        self.assertIn('const char MODE[] = "SIMULATED"', sketch)
        self.assertRegex(sketch, r'const char BRIDGE_TOKEN\[\] = "";')  # never commit a token

    def test_lines_captured_from_a_real_wokwi_run(self):  # copied from the Wokwi serial monitor, 2026-12-16
        captured = [
            '{"type":"hello","device_id":"WOKWI_ESP32_01","boot_id":"B2D0EACE","fw":"1.0.0","mode":"SIMULATED","interval_ms":5000,"sensors":["temperature","heart_rate","spo2"],"hardware":"wokwi-esp32"}\r',
            '{"type":"reading","device_id":"WOKWI_ESP32_01","boot_id":"B2D0EACE","seq":1,"uptime_ms":5517,"sensor_type":"temperature","value":36.8,"unit":"C","source":"SIMULATED","status":"VALID"}\r',
            '{"type":"reading","device_id":"WOKWI_ESP32_01","boot_id":"B2D0EACE","seq":2,"uptime_ms":5530,"sensor_type":"heart_rate","value":76,"unit":"bpm","source":"SIMULATED","status":"VALID"}\r',
            '{"type":"reading","device_id":"WOKWI_ESP32_01","boot_id":"B2D0EACE","seq":3,"uptime_ms":5543,"sensor_type":"spo2","value":98,"unit":"%","source":"SIMULATED","status":"VALID"}\r',
            '{"type":"heartbeat","device_id":"WOKWI_ESP32_01","boot_id":"B2D0EACE","mode":"SIMULATED","uptime_ms":5556}\r',
        ]
        self.assertEqual(via_bridge(*captured), ["status", "saved", "saved", "saved", "status"])
        self.assertEqual(sorted(SensorReading.objects.values_list("sensor_type", "value")),
                         sorted([("temperature", Decimal("36.8")), ("heart_rate", Decimal("76")), ("spo2", Decimal("98"))]))

    def test_card_shows_each_sensor_like_the_board_leds(self):
        from . import my_devices
        via_bridge(line(1, "temperature", "null", "C", "NOT_CONNECTED"), line(2, "heart_rate", 140, "bpm"),
                   line(3, "spo2", "null", "%", "INVALID"))
        self.dev.refresh_from_db()
        lights = {s["key"]: s for s in my_devices._sensor_lights(self.dev)}
        self.assertEqual(lights["temperature"]["status"], "NOT_CONNECTED")
        self.assertEqual(lights["temperature"]["note"], "Probe unplugged")
        self.assertTrue(lights["heart_rate"]["abnormal"])          # 140 bpm is outside the board's 50-120 band
        self.assertEqual(lights["spo2"]["status"], "INVALID")
