"""Web pages for patients and ambulance crews (the mobile app offers the same via /api/)."""
from django.utils.translation import gettext as _
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseForbidden, JsonResponse
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ai_recommendation.geo import haversine_km
from ai_recommendation.recommender import recommend_hospitals
from ambulances.models import Ambulance
from hospitals.models import Hospital
from notifications.models import Notification
from . import location, services, verification
from .forms import EmergencyRequestForm
from .models import EmergencyRequest


def role_required(*roles):
    def deco(view):
        @login_required
        def wrapper(request, *a, **kw):
            if request.user.role not in roles:
                return HttpResponseForbidden("You do not have access to this page.")
            return view(request, *a, **kw)
        return wrapper
    return deco


def landing(request):
    if request.user.is_authenticated:                 # the public landing page is only for visitors
        return redirect("home")                       # home sends each role to its own dashboard
    return render(request, "portal/landing.html", {
        "hospital_count": Hospital.objects.filter(is_active=True).count(),
        "ambulance_free": Ambulance.objects.filter(status="available").count(),
        "hotline": settings.EMERGENCY_HOTLINE,
        "services": [
            ("bi-truck-front", "Ambulance dispatch", "Nearest free ambulance, tracked live."),
            ("bi-geo-alt", "Location", "GPS with your permission, or tap the map."),
            ("bi-hospital", "Best hospital", "Ranked by distance, services and capacity."),
            ("bi-activity", "Vital signs", "Bluetooth and IoT devices, live to the team."),
            ("bi-bell", "Alerts", "In-app and SMS updates."),
            ("bi-shield-check", "Private", "Only your care team sees your data."),
        ],
    })


VITAL_CARDS = [  # key, label, icon, unit, fields
    ("temperature_c", "Temperature", "bi-thermometer-half", "°C", ("temperature_c",)),
    ("heart_rate_bpm", "Heart rate", "bi-heart-pulse", "bpm", ("heart_rate_bpm",)),
    ("spo2_pct", "Oxygen (SpO₂)", "bi-lungs", "%", ("spo2_pct",)),
    ("blood_pressure", "Blood pressure", "bi-activity", "mmHg", ("systolic_mmhg", "diastolic_mmhg")),
    ("respiratory_rate", "Breathing", "bi-wind", "/min", ("respiratory_rate",)),
]


def _vitals(user, limit=60):
    """Latest value + trend of each vital sign from the patient's own stored readings (real or simulated)."""
    from patient_monitoring import services as mon
    from patient_monitoring.models import VitalSignReading
    rows = list(VitalSignReading.objects.filter(patient=user).order_by("-measured_at")[:limit])[::-1]
    cards = []
    for key, label, icon, unit, fields in VITAL_CARDS:
        have = [r for r in rows if getattr(r, fields[0]) is not None]
        if not have:
            cards.append({"key": key, "label": label, "icon": icon, "unit": unit, "value": None})
            continue
        last = have[-1]
        value = f"{last.systolic_mmhg}/{last.diastolic_mmhg}" if key == "blood_pressure" else (
            float(last.temperature_c) if key == "temperature_c" else getattr(last, key))
        flags = mon.threshold_flags(last)
        cards.append({"key": key, "label": label, "icon": icon, "unit": unit, "value": value, "at": last.measured_at,
                      "simulated": last.is_simulated, "abnormal": any(f in flags for f in fields),
                      "series": [float(getattr(r, fields[0])) for r in have[-20:]]})
    return cards


def _latest_test(user):
    """Most recent medical test request and its latest values, for the patient dashboard."""
    from patient_monitoring import test_requests as tests
    t = user.test_requests.first()
    return {"latest_test": t, "latest_results": tests.summary(t) if t else {},
            "open_tests": user.test_requests.filter(status__in=["pending", "accepted", "testing"]).count()}


@role_required("patient")
def patient_home(request):
    qs = request.user.emergencies.select_related("assigned_hospital", "assigned_ambulance",
                                                 "assigned_ambulance__driver")
    from patient_monitoring.my_devices import choice_state
    active = qs.exclude(status__in=["completed", "cancelled"]).first()
    accepted_test = request.user.test_requests.filter(status__in=["accepted", "testing"]).exists()
    return render(request, "portal/patient_home.html", {
        "devices": choice_state(request.user) if (active and active.accepted_at) or accepted_test else None,
        "active": active,
        "history": qs.filter(status__in=["completed", "cancelled"])[:10],
        "total_requests": qs.count(),
        **_latest_test(request.user),
        "vitals": (v := _vitals(request.user)),
        "vm": {c["key"]: c for c in v},
        "recent_tests": request.user.test_requests.all()[:5],
        "notifications": request.user.notifications.filter(channel="in_app")[:5],
        "profile": getattr(request.user, "patient_profile", None),
        "hotline": settings.EMERGENCY_HOTLINE,
        **_my_alerts(request.user),
    })


def own_alerts(user):
    """Alerts a patient may see: the reading is theirs AND, when linked, the emergency and the test are theirs too.
    Any record that mixes two patients is hidden from both."""
    from django.db.models import Q
    from patient_monitoring.models import EmergencyAlert
    return (EmergencyAlert.objects.filter(reading__patient=user)
            .filter(Q(emergency__isnull=True) | Q(emergency__patient=user))
            .filter(Q(test_request__isnull=True) | Q(test_request__patient=user)))


@role_required("patient")
def my_alerts(request):
    alerts = own_alerts(request.user).order_by("-created_at")
    return render(request, "portal/my_alerts.html", {"alerts": alerts[:100],
                                                      "open_count": alerts.filter(status="open").count()})


@role_required("patient")
def my_alert_detail(request, pk):
    from patient_monitoring import clinical_advisor
    alert = get_object_or_404(own_alerts(request.user).select_related("reading", "reading__device", "test_request",
                                                                    "acknowledged_by"),
                              pk=pk)                                  # another patient's alert -> 404
    return render(request, "portal/my_alert_detail.html", {
        "a": alert, "r": alert.reading, "advice": clinical_advisor.for_reading(alert.reading),
        "hotline": settings.EMERGENCY_HOTLINE})


def _my_alerts(user):
    """The patient's own vital-sign alerts (only readings of this patient - never other patients')."""
    from patient_monitoring.models import EmergencyAlert
    mine = own_alerts(user)
    return {"my_alerts_open": mine.filter(status=EmergencyAlert.Status.OPEN).count(),
            "my_alerts_recent": list(mine.order_by("-created_at")[:5])}


@role_required("patient")
@require_POST
def start_virtual_devices(request):
    """One click from the "send your vital signs" box: start the patient's SIMULATED virtual devices."""
    from patient_monitoring import home_vitals
    try:
        home_vitals.start_kit(request.user, "normal")
        messages.success(request, "Virtual devices started. They send SIMULATED values, not measurements of your body.")
    except home_vitals.HomeVitalsError as e:
        messages.error(request, str(e))
    return redirect(reverse("my_devices") + "#t-virtual")


@role_required("patient")
def my_devices(request):
    from patient_monitoring.proactive import HOME_CONSENT_TEXT
    return render(request, "portal/devices.html", {"consent_text": HOME_CONSENT_TEXT})


@role_required("patient")
def request_emergency(request):
    existing = services.find_duplicate(request.user)
    if existing and request.method == "GET":
        messages.info(request, f"You already have an active emergency ({existing.reference}).")
        return redirect("track", ref=existing.reference)
    profile = getattr(request.user, "patient_profile", None)
    # Came from a disease page: carry the condition and the symptoms the patient ticked into the request
    from_disease = {}
    if request.method == "GET" and request.GET.get("disease"):
        from medical_rag.models import Disease
        dz = Disease.objects.filter(slug=request.GET["disease"]).first()
        if dz:
            known = set(dz.symptom_list() + dz.warning_list())
            picked = [s for s in request.GET.getlist("sym") if s in known]  # only text from that entry
            from_disease = {"description": f"Patient was reading about: {dz.name}"[:500],
                            "symptoms": ", ".join(picked)[:1000] if picked else ""}
            if dz.category == "pregnancy":
                from_disease["pregnant"] = True
    form = EmergencyRequestForm(request.POST or None, initial={**from_disease,
        "contact_phone": request.user.phone,
        "emergency_type": "other",  # nothing to choose under stress; staff can reclassify
        "patient_name": request.user.get_full_name(),
        "gender": (profile.gender or "").lower() if profile else "",
        "age": profile.age if profile else None})
    if request.method == "POST" and form.is_valid():
        try:
            em = services.create_emergency(request.user, form.to_emergency_data(),
                                           auto_dispatch=form.cleaned_data["location_source"] != "none")
        except services.DuplicateEmergency as dup:
            messages.warning(request, f"{dup} Your earlier request is still being handled.")
            return redirect("track", ref=dup.existing.reference)
        messages.success(request, f"Emergency request sent. Your reference number is {em.reference}.")
        return redirect("track", ref=em.reference)
    return render(request, "portal/request.html", {
        "form": form, "hotline": settings.EMERGENCY_HOTLINE, "from_disease": bool(from_disease),
        "severity": [form[n] for n in ("conscious", "breathing_difficulty", "severe_bleeding", "chest_pain",
                                       "seizure", "head_injury", "pregnant")],
        "hospitals": Hospital.objects.filter(is_active=True)})


def _can_view(user, em):
    if user.role in ("admin", "operator") or user.is_superuser:
        return True
    if user.role == "patient":
        return em.patient_id == user.id
    if user.role == "paramedic":
        return em.assigned_ambulance is not None and em.assigned_ambulance.driver_id == user.id
    if user.role == "hospital":
        return user.is_approved and user.hospital_id and em.assigned_hospital_id == user.hospital_id
    return False


@login_required
def track(request, ref):
    em = get_object_or_404(EmergencyRequest.objects.select_related(
        "assigned_hospital", "assigned_ambulance", "patient"), reference=ref)
    if not _can_view(request.user, em):
        return HttpResponseForbidden("You cannot view this emergency.")
    from patient_monitoring.my_devices import choice_state
    return render(request, "portal/track.html", {
        "em": em, "hotline": settings.EMERGENCY_HOTLINE, "verification": verification.for_patient(em),
        "devices": choice_state(request.user) if request.user.pk == em.patient_id else None})


@login_required
def track_json(request, ref):
    em = get_object_or_404(EmergencyRequest.objects.select_related(
        "assigned_hospital", "assigned_ambulance"), reference=ref)
    if not _can_view(request.user, em):
        return JsonResponse({"error": "forbidden"}, status=403)
    a, h = em.assigned_ambulance, em.assigned_hospital
    return JsonResponse({
        "reference": em.reference, "status": em.status, "status_display": em.get_status_display(),
        "priority": em.priority, "eta_minutes": em.eta_minutes,
        "patient": [em.latitude, em.longitude] if em.location_source != "none" else None,
        "patient_location": location.status(em),
        "ambulance": a and {"plate": a.plate_number, "type": a.get_ambulance_type_display(),
                            "pos": [a.latitude, a.longitude], "status": a.get_status_display(),
                            "simulated": a.location_is_simulated,
                            "phone": a.contact_phone or (a.driver.phone if a.driver else "")},
        "hospital": h and {"name": h.name, "pos": [h.latitude, h.longitude], "phone": h.phone},
        "recommendations": em.recommendations,
        "logs": [{"status": l.status, "note": l.note, "at": l.at.isoformat()} for l in em.logs.all()],
        # questions the operator asked the patient (newest first) - shown on the tracking page, not only in Messages
        "questions": [{"text": l.note[len(QUESTION_PREFIX):], "at": l.at.isoformat()}
                      for l in em.logs.filter(note__startswith=QUESTION_PREFIX).order_by("-at")[:5]],
    })


QUESTION_PREFIX = "Question to patient: "


@role_required("patient")
@require_POST
def cancel_emergency(request, ref):
    em = get_object_or_404(EmergencyRequest, reference=ref, patient=request.user)
    try:
        verification.confirm(em, request.user, "cancelled")
        messages.success(request, "Your request was cancelled.")
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("patient_home")


@role_required("patient")
@require_POST
def confirm_emergency(request, ref):
    """Patient's answer (confirmed / unable) or a message to the team, from the tracking page."""
    em = get_object_or_404(EmergencyRequest, reference=ref, patient=request.user)
    text = request.POST.get("text", "").strip()[:1000]
    try:
        if text:
            if not em.is_active:
                raise ValueError("This request is already closed.")
            services.patient_message(em, request.user, text)
            messages.success(request, "Message sent to the team.")
        else:
            verification.confirm(em, request.user, request.POST.get("answer", ""))
            messages.success(request, "Thank you. The team has your answer.")
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("track", ref=ref)


@login_required
def hospitals_page(request):
    return render(request, "portal/hospitals.html", {"types": EmergencyRequest.Type.choices})


@login_required
def hospitals_json(request):
    """Nearby hospitals + AI ranking for a location the user chose to share."""
    try:
        lat, lng = float(request.GET["lat"]), float(request.GET["lng"])
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError
    except (KeyError, ValueError):
        return JsonResponse({"error": "valid lat and lng are required"}, status=400)
    etype = request.GET.get("type", "other")
    nearby = []
    for h in Hospital.objects.filter(is_active=True).prefetch_related("specialties"):
        d = haversine_km(lat, lng, h.latitude, h.longitude)
        nearby.append({"id": h.id, "name": h.name, "distance_km": round(d, 2), "phone": h.phone,
                       "address": h.address, "pos": [h.latitude, h.longitude],
                       "emergency_unit": h.has_emergency_unit, "level": h.get_level_display(),
                       "services": [s.name for s in h.specialties.all()],
                       "beds": h.available_beds, "capacity_verified": h.capacity_verified})
    nearby.sort(key=lambda x: x["distance_km"])
    try:
        ranked, ai_ok = recommend_hospitals(lat, lng, etype, "high"), True
    except Exception:
        ranked, ai_ok = [], False
    return JsonResponse({"nearby": nearby[:15], "recommended": ranked, "ai_available": ai_ok})


@login_required
def notifications_page(request):
    u = request.user
    q = Q(recipient=u)
    if u.role == "hospital" and u.is_approved and u.hospital_id:
        q |= Q(hospital_id=u.hospital_id)
    qs = Notification.objects.filter(q).select_related("emergency")
    if request.GET.get("channel"):
        qs = qs.filter(channel=request.GET["channel"])
    page = Paginator(qs, 5).get_page(request.GET.get("page"))
    history = u.emergencies.order_by("-created_at")[:20] if u.role == "patient" else None  # patients: emergency history lives here
    return render(request, "portal/notifications.html", {"page": page, "unread": qs.filter(is_read=False).count(),
                                                         "history": history})


@login_required
@require_POST
def notifications_mark_read(request):
    Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
    return redirect("notifications")


# ------------------------------------------------------------- ambulance crew
@role_required("paramedic")
def paramedic_home(request):
    amb = Ambulance.objects.filter(driver=request.user).first()
    em = None
    if amb:
        em = amb.emergencies.exclude(status__in=["completed", "cancelled"]).select_related(
            "assigned_hospital", "patient").first()
    labels = dict(EmergencyRequest.Status.choices)
    nxt = sorted(services.ALLOWED_TRANSITIONS.get(em.status, [])) if em else []
    return render(request, "portal/paramedic_home.html", {
        "amb": amb, "em": em, "next_statuses": [(s, labels[s]) for s in nxt]})


@role_required("paramedic")
@require_POST
def paramedic_action(request):
    amb = Ambulance.objects.filter(driver=request.user).first()
    if not amb:
        return HttpResponseForbidden("No ambulance assigned to you")
    act = request.POST.get("action")
    if act == "status":
        em = get_object_or_404(EmergencyRequest, pk=request.POST.get("emergency"), assigned_ambulance=amb)
        try:
            services.update_status(em, request.POST["status"], request.user, "Updated by crew")
            messages.success(request, "Status updated.")
        except ValueError as e:
            messages.error(request, str(e))
    elif act == "availability" and not amb.emergencies.exclude(status__in=["completed", "cancelled"]).exists():
        amb.status = "offline" if amb.status == "available" else "available"
        amb.save(update_fields=["status"])
        messages.success(request, f"Ambulance is now {amb.get_status_display()}.")
    elif act == "location":
        from . import journey
        try:
            journey.real_gps(amb, float(request.POST["lat"]), float(request.POST["lng"]))
            messages.success(request, "Live GPS position sent.")
        except (KeyError, ValueError, journey.JourneyError):
            messages.error(request, "Invalid position.")
    return redirect("paramedic_home")


@login_required
def request_contact(request):
    """Patient asks for a doctor / health professional (web). Same backend workflow as the mobile app:
    proactive.report -> operator siren alerts 1-3 -> AI takeover if nobody answers (emergency/alert_workflow.py)."""
    from patient_monitoring import proactive
    from patient_monitoring.models import MonitoringEvent
    if request.user.role != "patient":
        return HttpResponseForbidden("This page is for patients.")
    open_req = MonitoringEvent.objects.filter(patient=request.user, kind="contact_request",
                                              status__in=MonitoringEvent.OPEN).first()
    if request.method == "POST":
        if open_req:
            messages.info(request, "Your earlier request is still open - a health professional will contact you.")
            return redirect("request_contact")
        text = request.POST.get("reason", "").strip()[:500]
        if not text:
            messages.warning(request, "Please write in a few words what you need help with.")
            return redirect("request_contact")
        proactive.report(request.user, "contact_request", [], text, by=request.user)
        messages.success(request, "Your request was sent. An operator has been alerted and a health professional "
                                  "will contact you.")
        return redirect("request_contact")
    topics = [_("Question about my medicine"), _("Question about my test results"), _("Advice about a long-term condition"),
              _("I feel unwell, but it is not an emergency"), _("Pregnancy or my child's health")]
    return render(request, "portal/request_contact.html", {"open_req": open_req, "topics": topics})


@login_required
@require_POST
def update_location(request, ref):
    """The patient's browser sends its live GPS position for its own open emergency (watchPosition, throttled)."""
    import json
    em = get_object_or_404(EmergencyRequest, reference=ref, patient=request.user)
    try:
        d = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "invalid JSON"}, status=400)
    try:
        st, stored = location.update(em, request.user, d.get("latitude"), d.get("longitude"), d.get("accuracy"),
                                     d.get("timestamp"), d.get("source", "gps"))
    except location.LocationError as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse({"location": st, "stored": stored})
