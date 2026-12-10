"""How a patient performs a medical test after an operator handled the request.

    operator HANDLE REQUEST (accept) -> options(req): methods that can really measure the requested tests
    patient chooses a method          -> choose_method(): status TESTING, method + device recorded
    readings arrive                   -> record_test_reading() (existing): validated, saved, operators nudged
    operator reviews                  -> test_requests.complete() (existing) + reviewed_by / reviewed_at

Methods and the source label every reading carries:
    physical   PHYSICAL_DEVICE   a connected device of the patient that measures the test (Bluetooth or USB board)
    phone      PHONE_ESTIMATE    phone camera + flashlight, heart rate only, mobile app only - an estimate
    manual     MANUAL_ENTRY      typed by the patient from their own instrument: temperature, blood pressure, breathing
    simulated  SIMULATED         the existing virtual test devices - demonstration values, never the patient's body
SpO2 is never offered without a pulse oximeter, and a phone camera is never used for temperature or blood pressure.
"""
from django.utils import timezone

from . import services
from .models import IoTDevice, MedicalDevice, MedicalTestRequest as R, VitalSignReading

SOURCE_LABEL = {"bluetooth": "PHYSICAL_DEVICE", "phone": "PHONE_ESTIMATE", "manual": "MANUAL_ENTRY",
                "simulated": "SIMULATED"}
SOURCE_FOR_METHOD = {"physical": "bluetooth", "phone": "phone", "manual": "manual", "simulated": "simulated"}
METHOD_LABEL = {"physical": "Physical measurement (your device)", "phone": "Virtual: phone camera estimate",
                "manual": "Manual entry", "simulated": "Virtual simulation (IoT demo devices)"}
# test code -> device kinds that measure it / USB sensor type
DEVICE_KINDS = {"heart_rate": ("heart_rate", "pulse_oximeter", "blood_pressure"), "temperature": ("thermometer",),
                "spo2": ("pulse_oximeter",), "blood_pressure": ("blood_pressure",), "respiratory": ("respiratory",)}
USB_SENSOR = {"heart_rate": "heart_rate", "temperature": "temperature", "spo2": "spo2"}
PHONE_TESTS = {"heart_rate"}
MANUAL_TESTS = {"temperature", "blood_pressure", "respiratory"}
NO_VIRTUAL = {"spo2": "Oxygen saturation needs a pulse oximeter. A phone cannot measure it.",
              "temperature": "A phone camera cannot measure body temperature: use a thermometer and type the value.",
              "blood_pressure": "A phone camera cannot measure blood pressure: use a monitor and type the values."}


class MethodError(ValueError):
    pass


def _bluetooth(patient, test):
    return [{"id": f"bt-{d.pk}", "name": d.name, "type": d.get_kind_display(), "kind": "bluetooth"}
            for d in patient.medical_devices.filter(connected=True, is_simulated=False, kind__in=DEVICE_KINDS[test])]


def _usb(patient, test):
    sensor = USB_SENSOR.get(test)
    if not sensor:
        return []
    out = []
    for d in IoTDevice.objects.filter(patient=patient, approved=True):
        if d.mode != IoTDevice.Mode.REAL:
            continue  # a simulated board is not a physical measurement
        if (d.sensor_state or {}).get(sensor) in ("VALID", None) and sensor in (d.sensor_state or {sensor: 1}):
            out.append({"id": f"usb-{d.device_id}", "name": d.name or d.device_id, "type": "USB sensor board",
                        "kind": "usb"})
    return out


def options(req):
    """For every requested test: compatible connected devices and which virtual methods can measure it."""
    tests, methods = [], {"physical": False, "phone": False, "manual": False, "simulated": True}
    for t in req.tests:
        devices = _bluetooth(req.patient, t) + _usb(req.patient, t)
        row = {"code": t, "label": R.TESTS[t][0], "devices": devices, "phone": t in PHONE_TESTS,
               "manual": t in MANUAL_TESTS, "note": "" if devices else
               ("No connected device of yours measures this. " + NO_VIRTUAL.get(t, ""))}
        methods["physical"] |= bool(devices)
        methods["phone"] |= row["phone"]
        methods["manual"] |= row["manual"]
        tests.append(row)
    return {"tests": tests, "methods": [{"code": m, "label": METHOD_LABEL[m], "available": ok,
                                         "source": SOURCE_LABEL[SOURCE_FOR_METHOD[m]],
                                         "app_only": m == "phone"} for m, ok in methods.items()]}


def covers(req, method, test):
    if method == "simulated":
        return True
    if method == "phone":
        return test in PHONE_TESTS
    if method == "manual":
        return test in MANUAL_TESTS
    return bool(_bluetooth(req.patient, test) + _usb(req.patient, test))


def stage(req):
    """One label shown the same way to the patient, the operator and the admin."""
    if req.status == R.Status.PENDING:
        return "REQUESTED"
    if req.status == R.Status.CANCELLED:
        return "CANCELLED"
    if req.status == R.Status.COMPLETED:
        return "REVIEWED"
    if req.status == R.Status.ACCEPTED or not req.method:
        return "WAITING_FOR_PATIENT"
    session = getattr(req, "session", None) if req.method == "simulated" else None
    if session is not None and session.status == "ready":
        return "CONNECT_DEVICES"
    last = req.readings.order_by("-measured_at").first()
    if req.last_failure_at and (last is None or req.last_failure_at > last.received_at):
        return "FAILED"
    if last is None:
        return "MEASUREMENT_IN_PROGRESS"
    have = {f for r in req.readings.all() for f in req.fields if getattr(r, f) is not None}
    return "AWAITING_OPERATOR_REVIEW" if set(req.fields) <= have else "MEASUREMENT_IN_PROGRESS"


STAGE_TEXT = {"REQUESTED": "Waiting for an operator to handle the request.",
              "WAITING_FOR_PATIENT": "Waiting for the patient to choose how to measure.",
              "CONNECT_DEVICES": "Virtual simulation ready - the patient is connecting the virtual IoT devices.",
              "MEASUREMENT_IN_PROGRESS": "Measurement in progress.",
              "FAILED": "The last measurement failed. The patient can retry or choose another method.",
              "AWAITING_OPERATOR_REVIEW": "Completed - awaiting operator review.",
              "REVIEWED": "Reviewed by an operator. Results sent to the patient.", "CANCELLED": "Cancelled."}


def _owner(req, patient):
    if req.patient_id != patient.pk:
        raise MethodError("This is not your test request.")
    req.refresh_from_db()
    if req.status not in (R.Status.ACCEPTED, R.Status.TESTING):
        raise MethodError("You can choose a method once an operator has handled the request and before it is "
                          "reviewed.")


def choose_method(req, patient, method, device=""):
    from . import test_requests as tr
    _owner(req, patient)
    if method not in METHOD_LABEL:
        raise MethodError("Choose a measurement method.")
    opts = options(req)
    if not next(m for m in opts["methods"] if m["code"] == method)["available"]:
        raise MethodError({"physical": "No connected device of yours can measure this test. Connect one in My devices "
                                       "or choose another method.",
                           "phone": "The phone camera can only estimate heart rate.",
                           "manual": "This test cannot be typed in: it needs a measuring device."}.get(method, "Not available."))
    device = str(device or "")[:80]
    if method == "physical":
        ids = {d["id"] for t in opts["tests"] for d in t["devices"]}
        if device not in ids:
            if len(ids) == 1:
                device = next(iter(ids))
            else:
                raise MethodError("Choose which of your devices to use.")
    previous = req.method
    if previous == "simulated" and method != "simulated":
        tr._stop_session(req, patient)
    R.objects.filter(pk=req.pk).update(status=R.Status.TESTING, method=method, method_device=device,
                                       method_chosen_at=timezone.now(), started_at=req.started_at or timezone.now(),
                                       last_failure="", last_failure_at=None)
    req.refresh_from_db()
    if method == "simulated":
        # Start Simulation only prepares the virtual devices. The patient connects them on the IoT devices page
        # and presses Start Test (start_simulated_test) - nothing is generated before that.
        from . import simulation
        session = getattr(req, "session", None)
        if session is None or session.status == "stopped":
            if session is not None:
                session.delete()
            simulation.create_test_session(req, patient, "normal", 1.0, connected=False)
    services.audit(patient, req.emergency, "test_method_chosen", f"{req.reference} {method} {device}")
    tr._tell_operators(req, f"Patient chose a method - {req.reference}",
                       f"{req.patient_code} chose {METHOD_LABEL[method]} for {req.test_names}"
                       + (" (switched)" if previous and previous != method else "") + ".")
    tr.push("operators", "test_request", req, status=req.status)
    tr.push(f"patient_{req.patient_id}", "test_update", req, status=req.status)
    return req


def report_failure(req, patient, reason):
    from . import test_requests as tr
    _owner(req, patient)
    reason = str(reason or "").strip()[:200] or "The measurement did not succeed."
    R.objects.filter(pk=req.pk).update(last_failure=reason, last_failure_at=timezone.now())
    req.refresh_from_db()
    services.audit(patient, req.emergency, "test_measurement_failed", f"{req.reference}: {reason}")
    tr._tell_operators(req, f"Measurement failed - {req.reference}", f"{req.patient_code}: {reason}")
    tr.push("operators", "test_request", req, status=req.status)
    return req


def check_reading(req, source, device_info):
    """The source of a reading must match the method the patient chose. Raises services.ReadingRejected."""
    if source == VitalSignReading.Source.SIMULATED:
        return  # the simulator checks its own session
    if not req.method and source == "bluetooth" and device_info:
        # older app versions send device readings without choosing a method: the device the patient is holding
        # is registered (same checks as connecting it) and the test continues as a physical measurement
        from . import my_devices
        try:
            dev = my_devices.register_bluetooth(req.patient, device_info)
        except my_devices.DeviceError as e:
            raise services.ReadingRejected(str(e))
        R.objects.filter(pk=req.pk).update(method="physical", method_device=f"bt-{dev.pk}",
                                           method_chosen_at=timezone.now())
        req.refresh_from_db()
    expected = SOURCE_FOR_METHOD.get(req.method)
    if req.method and source != expected:
        raise services.ReadingRejected(f"This reading ({SOURCE_LABEL.get(source, source)}) does not match the method "
                                       f"you chose ({METHOD_LABEL[req.method]}). Choose that method first.")
    if source == "bluetooth":
        ident = str((device_info or {}).get("device_identifier") or "")
        ok = MedicalDevice.objects.filter(patient=req.patient, device_identifier=ident[:128], connected=True,
                                          is_simulated=False).exists() or (
            req.method_device == f"usb-{ident}" and IoTDevice.objects.filter(patient=req.patient, device_id=ident).exists())
        if not ok:
            raise services.ReadingRejected("This device is not connected to your account. Connect it in My devices.")


def operator_retry(req, operator, note=""):
    from . import test_requests as tr
    tr._require_operator(operator)
    req.refresh_from_db()
    if req.status not in (R.Status.TESTING, R.Status.ACCEPTED):
        raise tr.TestRequestError("Only an open test can be retried.")
    tr._stop_session(req, operator)
    R.objects.filter(pk=req.pk).update(status=R.Status.ACCEPTED, method="", method_device="", method_chosen_at=None,
                                       last_failure="", last_failure_at=None)
    req.refresh_from_db()
    tr._tell_patient(req, "Please measure again",
                     f"An operator asks you to repeat {req.test_names} ({req.reference})" + (f": {note}" if note else ".")
                     + " Open the request and choose how to measure.")
    tr.push("operators", "test_request", req, status=req.status)
    return req


def as_dict(req):
    return {"stage": stage(req), "stage_text": STAGE_TEXT[stage(req)], "method": req.method,
            "method_label": METHOD_LABEL.get(req.method, ""), "method_device": req.method_device,
            "last_failure": req.last_failure, "reviewed_by": (req.reviewed_by.get_full_name() or req.reviewed_by.username)
            if req.reviewed_by_id else None, "reviewed_at": req.reviewed_at.isoformat() if req.reviewed_at else None,
            **(options(req) if req.status in (R.Status.ACCEPTED, R.Status.TESTING) else {"tests": [], "methods": []})}


# ------------------------------------------------------------------ virtual simulation (patient side)
def _sim_session(req, patient):
    _owner(req, patient)
    session = getattr(req, "session", None)
    if req.method != "simulated" or session is None:
        raise MethodError("Choose Virtual simulation and press Start Simulation first.")
    return session


def connect_virtual_device(req, patient, device_pk, connect=True):
    """The patient connects (or disconnects) one of the virtual devices required for the test."""
    from . import simulation
    session = _sim_session(req, patient)
    dev = session.devices.filter(pk=device_pk).first()
    if dev is None:
        raise MethodError("This device is not part of your test.")
    try:
        simulation.device_action(dev, "connect" if connect else "disconnect")
    except ValueError as e:
        raise MethodError(str(e))
    return session


def start_simulated_test(req, patient):
    """Start Test: every required virtual device must be connected. Readings then go to the operators."""
    from . import simulation, test_requests as tr
    session = _sim_session(req, patient)
    missing = [d.name for d in session.devices.all() if not d.connected]
    if missing:
        raise MethodError("Connect every device first: " + ", ".join(missing) + ".")
    if session.status == "running":
        return session
    try:
        simulation.control(session, "start", patient)
    except ValueError as e:
        raise MethodError(str(e))
    services.audit(patient, req.emergency, "simulated_test_started", req.reference)
    tr._tell_operators(req, f"Simulated test started - {req.reference}",
                       f"{req.patient_code} connected the virtual devices and started the test ({req.test_names}). "
                       f"SIMULATED readings are arriving now.")
    tr.push("operators", "test_request", req, status=req.status)
    tr.push(f"patient_{req.patient_id}", "test_update", req, status=req.status)
    return session
