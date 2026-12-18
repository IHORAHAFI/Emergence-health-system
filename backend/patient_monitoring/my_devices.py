"""The patient's own devices: the patient connects and disconnects them; staff only watch the readings.

Two kinds, both already used by the project:
* Bluetooth health devices (MedicalDevice): connected from the patient's phone or browser. The device is registered
  when the patient connects it; its readings go through proactive.record_home_reading (consent required).
* USB sensor boards (IoTDevice, Arduino + serial bridge): the patient asks for a 6-digit pairing code and starts the
  bridge on the computer the board is plugged into with `--pair CODE`. Only someone with the board and the bridge
  can send that code, so a device is never linked to a patient by typing its name alone.

"Connected" is never claimed without data: a device shows RECEIVING only when a reading arrived recently.
Disconnecting stops new readings; readings already stored stay for the medical record and audit.
"""
import hashlib
import hmac
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Max
from django.utils import timezone

from . import services
from .models import IoTDevice, MedicalDevice, SensorReading, VitalSignReading

RECEIVING_WINDOW = timedelta(minutes=10)
PAIRING_TTL = timedelta(minutes=10)
VALUE_FIELDS = (("heart_rate_bpm", "Heart rate", "bpm"), ("temperature_c", "Temperature", "°C"),
                ("spo2_pct", "SpO2", "%"), ("systolic_mmhg", "Blood pressure", "mmHg"),
                ("respiratory_rate", "Breathing rate", "/min"))


class DeviceError(ValueError):
    pass


def _hash(code):
    return hashlib.sha256(code.encode()).hexdigest()


def _values(r):
    out = []
    for f, label, unit in VALUE_FIELDS:
        v = getattr(r, f)
        if v is None:
            continue
        text = f"{v}/{r.diastolic_mmhg}" if f == "systolic_mmhg" else f"{v}"
        out.append({"label": label, "value": text, "unit": unit})
    return out


def _source(r):
    return {"bluetooth": "MEASURED", "manual": "MANUAL", "simulated": "SIMULATED"}.get(r.source, r.source.upper())


def bluetooth_dict(dev, now):
    last = dev.readings.order_by("-measured_at").first()
    count = dev.readings.count()
    if dev.is_simulated:  # virtual devices of the demo simulator: never presented as the patient's own hardware
        state, label = "simulated", "Demonstration device (SIMULATED), not a device of yours"
    elif not dev.connected:
        state, label = "disconnected", "Disconnected by you"
    elif last and now - last.received_at <= RECEIVING_WINDOW:
        state, label = "receiving", "Receiving data"
    elif last:
        state, label = "idle", "No reading in the last 10 minutes"
    else:
        state, label = "waiting", "Connected - waiting for the first measurement"
    return {"id": dev.pk, "kind": "bluetooth", "type": dev.get_kind_display(), "name": dev.name,
            "identifier": dev.device_identifier[-8:], "connected": dev.connected, "state": state,
            "state_display": label, "simulated": dev.is_simulated, "readings_sent": count,
            "latest": {"values": _values(last), "at": last.measured_at.isoformat(), "source": _source(last)}
            if last else None, "battery": None, "paired_at": dev.first_seen.isoformat()}


def usb_dict(dev, now):
    from . import iot_ingest
    base = iot_ingest.device_dict(dev, now)
    latest = {}
    for r in dev.readings.filter(status="VALID").order_by("-measured_at")[:20]:
        latest.setdefault(r.sensor_type, {"label": r.get_sensor_type_display(), "value": str(r.value), "unit": r.unit,
                                          "at": r.measured_at.isoformat()})
    errors = [k for k, v in (dev.sensor_state or {}).items() if v in ("SENSOR_ERROR", "INVALID")]
    wifi = "wifi" in (dev.port or "").lower()       # board posts over Wi-Fi itself (e.g. Wokwi ESP32), no cable/bridge
    if base["online"]:
        state, label = "receiving", "Receiving data"
    elif dev.last_seen:
        state, label = "idle", ("Not sending now (simulation stopped or offline)" if wifi
                                else "Not sending now (board unplugged or bridge stopped)")
    else:
        state, label = "waiting", "Paired - waiting for data from the bridge"
    return {"id": dev.pk, "kind": "usb", "type": "Wi-Fi sensor board" if wifi else "USB sensor board", "name": dev.name or dev.device_id,
            "identifier": dev.device_id, "connected": True, "state": state, "state_display": label,
            "simulated": dev.mode == IoTDevice.Mode.SIMULATED, "readings_sent": dev.readings.count(),
            "latest": {"values": list(latest.values()), "at": max(v["at"] for v in latest.values()),
                       "source": "SIMULATED" if dev.mode == IoTDevice.Mode.SIMULATED else "MEASURED"}
            if latest else None, "errors": errors, "battery": None, "sensors": _sensor_lights(dev),
            "paired_at": dev.paired_at.isoformat() if dev.paired_at else None}


# Same three sensors, colours and default alert bands as the Wokwi board (arduino/wokwi_monitor/sketch).
SENSOR_LIGHTS = [("temperature", "Body temperature", "C", 35.0, 38.0, "Probe unplugged"),
                 ("heart_rate", "Heart rate", "bpm", 50, 120, "No finger on the sensor"),
                 ("spo2", "Oxygen (SpO2)", "%", 92, 100, "No finger on the sensor")]


def _sensor_lights(dev):
    """Latest state of each sensor, like the board's LEDs: VALID (green), INVALID (red), NOT_CONNECTED (yellow).
    A VALID value outside the normal band is flagged 'abnormal' (the board's ABNORMAL VITALS light)."""
    out = []
    for key, label, unit, lo, hi, nc_text in SENSOR_LIGHTS:
        r = dev.readings.filter(sensor_type=key).order_by("-measured_at").first()
        status = (dev.sensor_state or {}).get(key) or (r.status if r else None)   # NOT_CONNECTED is kept here only
        if status is None:
            continue
        if status != "VALID" or (r and r.status != "VALID"):
            r_value = None if status == "NOT_CONNECTED" else (r.value if r and r.status == status else None)
        else:
            r_value = r.value
        value = float(r_value) if r_value is not None else None
        abnormal = status == "VALID" and value is not None and not (lo <= value <= hi)
        note = {"VALID": f"Outside normal {lo:g}-{hi:g} {unit}" if abnormal else f"Normal ({lo:g}-{hi:g} {unit})",
                "INVALID": "Reading out of the sensor's range - check the sensor",
                "NOT_CONNECTED": nc_text}.get(status, status)
        out.append({"key": key, "label": label, "unit": unit, "status": status, "abnormal": abnormal,
                    "value": str(r_value) if r_value is not None else None, "note": note,
                    "at": r.measured_at.isoformat() if r else None})
    return out


def overview(patient):
    from .proactive import home_consent
    now = timezone.now()
    pending = IoTDevice.objects.filter(pairing_patient=patient, pairing_expires__gt=now).first()
    history = VitalSignReading.objects.filter(patient=patient, emergency__isnull=True,
                                              test_request__isnull=True).select_related("device")[:30]
    from . import home_vitals
    home_vitals.tick_running(patient)  # also advanced by the background scheduler when no page is open
    return {
        "consent": home_consent(patient) is not None,
        "virtual": home_vitals.kit_state(patient),
        "devices": [bluetooth_dict(d, now) for d in patient.medical_devices.exclude(kind="simulator")
                    .exclude(manufacturer=home_vitals.MANUFACTURER).order_by("-last_seen")]
        + [usb_dict(d, now) for d in IoTDevice.objects.filter(patient=patient)],
        "pairing": {"device_id": pending.device_id, "expires": pending.pairing_expires.isoformat()} if pending else None,
        "history": [{"at": r.measured_at.isoformat(), "values": _values(r), "source": _source(r),
                     "device": r.device.name if r.device else "", "risk": r.risk} for r in history]
        + [{"at": r.measured_at.isoformat(), "values": [{"label": r.get_sensor_type_display(), "value": str(r.value),
                                                         "unit": r.unit}],
            "source": "SIMULATED" if r.is_simulated else "MEASURED", "device": r.device.name or r.device.device_id,
            "risk": ""} for r in SensorReading.objects.filter(patient=patient, status="VALID").select_related("device")[:30]],
        "series": series(patient),
        "server_time": now.isoformat(),
    }


# ------------------------------------------------------------------ Bluetooth
def register_bluetooth(patient, info):
    """Called when the patient connects a device on the phone or in the browser (before readings are sent)."""
    ident = str((info or {}).get("device_identifier") or "").strip()[:128]
    if not ident:
        raise DeviceError("The device did not report an identifier.")
    kind = (info or {}).get("kind")
    if kind not in MedicalDevice.Kind.values or kind == MedicalDevice.Kind.SIMULATOR:
        raise DeviceError("This kind of device is not supported.")
    dev, created = MedicalDevice.objects.update_or_create(
        patient=patient, device_identifier=ident,
        defaults={"kind": kind, "name": str(info.get("name") or "Unknown device")[:100],
                  "manufacturer": str(info.get("manufacturer") or "")[:100], "is_simulated": False,
                  "connected": True, "disconnected_at": None})
    services.audit(patient, None, "device_connected", f"{dev.get_kind_display()} {dev.name}")
    return dev


def set_bluetooth(patient, pk, connected):
    dev = MedicalDevice.objects.filter(patient=patient, pk=pk).first()
    if dev is None:
        raise DeviceError("Device not found.")
    MedicalDevice.objects.filter(pk=dev.pk).update(connected=connected,
                                                   disconnected_at=None if connected else timezone.now())
    services.audit(patient, None, "device_reconnected" if connected else "device_disconnected", dev.name)
    dev.refresh_from_db()
    return dev


# ------------------------------------------------------------------ USB boards
def start_pairing(patient, device_id):
    device_id = str(device_id or "").strip()
    if not device_id or len(device_id) > 64:
        raise DeviceError("Type the device ID printed on the board or shown by the bridge.")
    code = f"{secrets.randbelow(10 ** 6):06d}"
    with transaction.atomic():
        dev, _ = IoTDevice.objects.select_for_update().get_or_create(
            device_id=device_id, defaults={"name": device_id, "approved": False})
        if dev.patient_id and dev.patient_id != patient.pk:
            raise DeviceError("This device belongs to another account. Ask an administrator if it was moved to you.")
        IoTDevice.objects.filter(pairing_patient=patient).exclude(pk=dev.pk).update(
            pairing_patient=None, pairing_code_hash="", pairing_expires=None)
        dev.pairing_patient, dev.pairing_code_hash = patient, _hash(code)
        dev.pairing_expires = timezone.now() + PAIRING_TTL
        dev.save(update_fields=["pairing_patient", "pairing_code_hash", "pairing_expires"])
    services.audit(patient, None, "device_pairing_started", device_id)
    return dev, code


def complete_pairing(code, msgs):
    """The bridge sent a pairing code with messages from one or more boards. Returns the device ids paired."""
    code = str(code or "").strip()
    if len(code) != 6 or not code.isdigit():
        return []
    paired, now = [], timezone.now()
    for msg in msgs:
        if not isinstance(msg, dict) or msg.get("type") not in ("hello", "heartbeat", "reading"):
            continue
        mode = msg.get("mode") if msg.get("type") != "reading" else msg.get("source")
        with transaction.atomic():
            dev = IoTDevice.objects.select_for_update().filter(
                device_id=msg.get("device_id"), pairing_expires__gt=now, pairing_patient__isnull=False).first()
            if dev is None or not hmac.compare_digest(dev.pairing_code_hash, _hash(code)):
                continue
            first = not dev.approved and dev.patient_id is None
            dev.patient, dev.approved, dev.paired_at = dev.pairing_patient, True, now
            if first and mode in IoTDevice.Mode.values:
                dev.mode = mode  # a never-approved board declares REAL or SIMULATED once, at pairing
            dev.pairing_patient, dev.pairing_code_hash, dev.pairing_expires = None, "", None
            dev.save(update_fields=["patient", "approved", "paired_at", "mode", "pairing_patient",
                                    "pairing_code_hash", "pairing_expires"])
        services.audit(dev.patient, None, "device_paired", dev.device_id)
        paired.append(dev.device_id)
    return paired


def unpair(patient, device_id):
    n = IoTDevice.objects.filter(patient=patient, device_id=device_id).update(
        patient=None, approved=False, connected=False, paired_at=None)
    if not n:
        raise DeviceError("Device not found.")
    services.audit(patient, None, "device_unpaired", device_id)


SERIES_FIELDS = ("heart_rate_bpm", "spo2_pct", "temperature_c", "systolic_mmhg", "diastolic_mmhg", "respiratory_rate")
USB_FIELD = {"heart_rate": "heart_rate_bpm", "spo2": "spo2_pct", "temperature": "temperature_c"}


def series(patient, days=7, limit=400):
    """Every stored reading of one patient for the graphs, oldest first: real values only, each with its source."""
    since = timezone.now() - timedelta(days=days)
    rows = []
    for r in (VitalSignReading.objects.filter(patient=patient, measured_at__gte=since).select_related("device")
              .order_by("-measured_at")[:limit]):
        vals = {f: float(getattr(r, f)) for f in SERIES_FIELDS if getattr(r, f) is not None}
        if vals:
            rows.append({"at": r.measured_at.isoformat(), "source": _source(r), **vals,
                         "device": r.device.name if r.device else ""})
    for r in (SensorReading.objects.filter(patient=patient, status="VALID", measured_at__gte=since)
              .select_related("device").order_by("-measured_at")[:limit]):
        rows.append({"at": r.measured_at.isoformat(), "source": "SIMULATED" if r.is_simulated else "MEASURED",
                     USB_FIELD[r.sensor_type]: float(r.value), "device": r.device.name or r.device.device_id})
    rows.sort(key=lambda x: x["at"])
    return rows[-limit:]


def choice_state(patient):
    """For the "send your vital signs" box: does the patient already have a connected device or virtual devices?"""
    from . import home_vitals
    return {"own": patient.medical_devices.filter(connected=True, is_simulated=False).exists()
            or IoTDevice.objects.filter(patient=patient).exists(),
            "virtual": home_vitals.kit_session(patient) is not None}


# ------------------------------------------------------------------ staff overview
def staff_overview(user):
    """Operators and admins: who has devices and whether data is arriving. No values of patients outside their
    access: the existing role check is the same as for the vital-signs board."""
    if not (user.is_superuser or getattr(user, "role", "") in ("operator", "admin")):
        return None
    now = timezone.now()
    recent = now - RECEIVING_WINDOW
    bt = MedicalDevice.objects.exclude(kind="simulator").select_related("patient").annotate(
        n=Count("readings"), last=Max("readings__received_at"))
    usb = IoTDevice.objects.filter(patient__isnull=False).select_related("patient")
    rows = []
    for d in bt:
        kind = d.get_kind_display()
        rows.append({"patient": d.patient, "device": d.name if d.name.lower().startswith(kind.lower()[:6]) else f"{kind} {d.name}",
                     "kind": d.kind, "connected": d.connected,
                     "receiving": bool(d.connected and d.last and d.last >= recent), "last": d.last, "readings": d.n,
                     "simulated": d.is_simulated, "error": False})
    for d in usb:
        last = d.readings.aggregate(m=Max("received_at"))["m"]
        rows.append({"patient": d.patient, "device": f"USB board {d.device_id}", "kind": "usb", "connected": True,
                     "receiving": bool(last and last >= recent), "last": last, "readings": d.readings.count(),
                     "simulated": d.mode == IoTDevice.Mode.SIMULATED,
                     "error": any(v in ("SENSOR_ERROR", "INVALID") for v in (d.sensor_state or {}).values())})
    rows.sort(key=lambda r: (r["last"] is None, -(r["last"].timestamp() if r["last"] else 0)))
    # One card per patient, newest activity first; several devices of the same type are folded into one line.
    by_patient = {}
    for r in rows:
        g = by_patient.setdefault(r["patient"].pk, {"patient": r["patient"], "last": r["last"], "types": {}})
        key = (r["kind"], r["simulated"])
        t = g["types"].get(key)
        if t is None:
            g["types"][key] = {**r, "count": 1}
        else:  # rows are newest first, so the first one seen keeps the latest status
            t["count"] += 1
            t["readings"] += r["readings"]
            t["receiving"] = t["receiving"] or r["receiving"]
            t["error"] = t["error"] or r["error"]
    groups = [{**g, "types": list(g["types"].values())} for g in by_patient.values()]
    return {"rows": rows[:50], "groups": groups,
            "patients": len({r["patient"].pk for r in rows if r["connected"]}),
            "connected": sum(r["connected"] for r in rows), "disconnected": sum(not r["connected"] for r in rows),
            "receiving": sum(r["receiving"] for r in rows), "errors": sum(r["error"] for r in rows)}
