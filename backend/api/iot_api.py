"""Arduino / USB-serial IoT readings (see patient_monitoring/iot_ingest.py).

POST /api/iot/ingest/        serial bridge only (header X-Bridge-Token = settings.ARDUINO_BRIDGE_TOKEN)
     {"port": "COM3", "messages": [{...one JSON line from the Arduino + "received_at"...}, ...]}
     -> {"results": [{"result": "saved"|"duplicate"|"status"|"rejected", "detail": "..."}]}
POST /api/iot/connection/    serial bridge only: {"device_id", "connected": bool, "port"}
GET  /api/iot/my-readings/   patient (JWT): readings from devices assigned to me only
"""
import hmac

from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from patient_monitoring import iot_ingest

MAX_BATCH = 200


def _bridge_ok(request):
    expected = getattr(settings, "ARDUINO_BRIDGE_TOKEN", "")
    given = request.headers.get("X-Bridge-Token", "")
    return bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def _deny():
    if not getattr(settings, "ARDUINO_BRIDGE_TOKEN", ""):
        return Response({"detail": "Serial bridge disabled: set ARDUINO_BRIDGE_TOKEN in backend/.env."},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response({"detail": "Invalid bridge token."}, status=status.HTTP_403_FORBIDDEN)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def ingest(request):
    if not _bridge_ok(request):
        return _deny()
    msgs = request.data.get("messages")
    if not isinstance(msgs, list) or not 0 < len(msgs) <= MAX_BATCH:
        return Response({"detail": f"messages must be a list of 1..{MAX_BATCH} objects."}, status=400)
    port = str(request.data.get("port") or "")
    paired = []
    if request.data.get("pair_code"):
        from patient_monitoring import my_devices
        paired = my_devices.complete_pairing(request.data.get("pair_code"), msgs)
    return Response({"results": iot_ingest.ingest_batch(msgs, port), "paired": paired})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def connection(request):
    if not _bridge_ok(request):
        return _deny()
    try:
        dev = iot_ingest.set_connection(request.data.get("device_id"), request.data.get("connected"),
                                        request.data.get("port", ""))
    except iot_ingest.Rejected as e:
        return Response({"detail": str(e)}, status=400)
    return Response({"device": iot_ingest.device_dict(dev)})


def _patient(request):
    if request.user.role != "patient":
        raise PermissionDenied("Only patients manage their own devices.")
    return request.user


def _bad(e):
    return Response({"detail": str(e)}, status=400)


@api_view(["GET"])
def my_devices(request):
    from patient_monitoring import my_devices as md
    return Response(md.overview(_patient(request)))


@api_view(["POST"])
def bluetooth_register(request):
    from patient_monitoring import my_devices as md
    try:
        dev = md.register_bluetooth(_patient(request), request.data.get("device") or request.data)
    except md.DeviceError as e:
        return _bad(e)
    return Response({"id": dev.pk, "connected": True}, status=201)


@api_view(["POST"])
def bluetooth_set(request, pk):
    from patient_monitoring import my_devices as md
    if not isinstance(request.data.get("connected"), bool):
        return _bad("connected must be true or false.")
    try:
        dev = md.set_bluetooth(_patient(request), pk, request.data["connected"])
    except md.DeviceError as e:
        return _bad(e)
    return Response({"id": dev.pk, "connected": dev.connected})


@api_view(["POST"])
def usb_pair(request):
    from patient_monitoring import my_devices as md
    try:
        dev, code = md.start_pairing(_patient(request), request.data.get("device_id"))
    except md.DeviceError as e:
        return _bad(e)
    return Response({"device_id": dev.device_id, "code": code, "expires": dev.pairing_expires.isoformat(),
                     "command": f"python manage.py run_arduino_bridge --pair {code}"}, status=201)


@api_view(["DELETE"])
def usb_unpair(request, device_id):
    from patient_monitoring import my_devices as md
    try:
        md.unpair(_patient(request), device_id)
    except md.DeviceError as e:
        return _bad(e)
    return Response(status=204)


@api_view(["POST"])
def virtual_kit(request):
    """{"action": "start", "scenario": "normal"} or {"action": "stop"}: the patient's SIMULATED virtual devices."""
    from patient_monitoring import home_vitals as hv
    u = _patient(request)
    try:
        if request.data.get("action") == "start":
            hv.start_kit(u, request.data.get("scenario") or "normal")
        elif request.data.get("action") == "stop":
            hv.stop_kit(u)
        else:
            return _bad("action must be start or stop.")
    except hv.HomeVitalsError as e:
        return _bad(e)
    return Response(hv.kit_state(u))


@api_view(["POST"])
def virtual_device(request, pk):
    """{"action": "connect" | "disconnect" | "enable" | "disable" | "recharge"} on one of my virtual devices."""
    from patient_monitoring import home_vitals as hv
    u = _patient(request)
    try:
        hv.kit_device_action(u, pk, str(request.data.get("action", "")))
    except hv.HomeVitalsError as e:
        return _bad(e)
    return Response(hv.kit_state(u))


@api_view(["GET"])
def my_readings(request):
    if request.user.role != "patient":
        raise PermissionDenied("Only patients can do this.")
    return Response(iot_ingest.patient_feed(request.user))
