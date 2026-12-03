"""Everything the emergency details page shows, read from the database in one go.

Each status is reported separately. Positions, times and distances are only what is stored or measured; anything
missing is reported as missing with the reason. Nothing here changes data.
"""
import hashlib
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone

from hospitals.models import Hospital
from . import dispatch_center as dc, journey, location, services
from .models import EmergencyRequest

CAPACITY_FRESH = timedelta(hours=24)
MESSAGE_PREFIXES = ("Message from ", "Question to patient: ")
STEPS = [("assigned", "Assigned"), ("authorized", "Dispatch authorized"), ("en_route", "En route to patient"),
         ("on_scene", "Arrived at patient"), ("transporting", "Patient picked up, going to hospital"),
         ("arrived", "Arrived at hospital"), ("completed", "Completed")]


def _iso(t):
    return t.isoformat() if t else None


def _name(u):
    return (u.get_full_name() or u.username) if u else "system"


def ambulance(em):
    a = em.assigned_ambulance
    if a is None:
        return None
    ended = em.status in ("arrived", "completed", "cancelled")
    ok = journey.valid_coords(a.latitude, a.longitude) and not ended
    return {"plate": a.plate_number, "type": a.get_ambulance_type_display(), "status": a.get_status_display(),
            "pos": [a.latitude, a.longitude] if ok else None, "at": _iso(a.last_location_update),
            "simulated": a.location_is_simulated, "driver": _name(a.driver) if a.driver else "",
            "phone": a.contact_phone or (a.driver.phone if a.driver else ""),
            "note": "" if ok else "Its work on this request has ended, so its position is no longer shown."
            if ended else "This ambulance has no valid position."}


def hospital_info(h):
    fresh = h.capacity_verified and timezone.now() - h.updated_at <= CAPACITY_FRESH
    return {"id": h.pk, "name": h.name, "pos": [h.latitude, h.longitude], "phone": h.emergency_phone or h.phone,
            "services": sorted(s.name for s in h.specialties.all()),
            "capacity": f"{h.available_beds} beds and {h.icu_available} ICU free, confirmed by the hospital"
                        if fresh else "not confirmed in the last 24 hours"}


def recommendations(em):
    rows = {h.pk: h for h in Hospital.objects.filter(
        pk__in=[r["hospital_id"] for r in em.recommendations or []], is_active=True).prefetch_related("specialties")}
    out = []
    for r in em.recommendations or []:
        h = rows.get(r["hospital_id"])
        if h:  # bed numbers are left out of the reasons: they may be old or simulated
            why = [x for x in r.get("reasons", []) if " beds / " not in x and not x.endswith("km away")]
            out.append({**hospital_info(h), "why": why,
                        "distance_km": r.get("distance_km") if em.location_source != "none" else None})
    return out


def _delivery(em, text):
    """How one message to the patient was delivered. A saved in-app message is not proof that it was read."""
    out = []
    for n in em.notifications.filter(recipient=em.patient, message__contains=text[:150]).order_by("id")[:3]:
        if n.channel == "in_app":
            out.append("read in the app" if n.is_read else "saved in the app, not marked as read")
        else:
            out.append(f"{n.get_channel_display()}: {n.get_delivery_status_display()}")
    return out


def conversation(em):
    out = []
    for l in em.logs.select_related("by"):
        if not l.note.startswith(MESSAGE_PREFIXES):
            continue
        text = l.note.split(":", 1)[1].strip()
        mine = l.by_id == em.patient_id
        out.append({"from": _name(l.by), "patient": mine, "text": text, "at": _iso(l.at),
                    "question": l.note.startswith("Question"),
                    "delivery": [] if mine else _delivery(em, text)})
    return out


def progress(em):
    """Journey steps of the CURRENT assignment. A step has a time only if it was really recorded."""
    asg = em.assignments.order_by("-assigned_at").first()
    since = asg.assigned_at if asg else None
    times = {}
    if asg:
        times["assigned"] = (asg.assigned_at, False)
        if hasattr(asg, "authorization"):
            times["authorized"] = (asg.authorization.authorized_at, False)
        for l in em.logs.filter(at__gte=since).order_by("at"):
            if l.status in ("en_route", "on_scene", "transporting", "arrived", "completed"):
                times.setdefault(l.status, (l.at, "SIMULATION" in l.note))
    elif em.status == "completed":
        times["completed"] = (em.completed_at, False)
    out = []
    for key, label in STEPS:
        at, sim = times.get(key, (None, False))
        out.append({"key": key, "label": label, "at": _iso(at), "simulated": sim})
    return out


def statuses(em):
    v = getattr(em, "verification", None)
    a = dc.latest_assessment(em)
    asg = services.open_assignment(em)
    last = em.assignments.order_by("-assigned_at").first()
    j = em.journeys.exclude(status="CANCELLED").first()
    return {"verification": v.get_status_display() if v else "Not verified (older request)",
            "assessment": a.get_outcome_display() if a else "No decision yet",
            "response": em.get_status_display(),
            "assignment": f"{asg.ambulance.plate_number} assigned" if asg
            else (f"{last.ambulance.plate_number}: {last.get_outcome_display().lower()}" if last else "None"),
            "journey": (j.get_status_display() + " (SIMULATED)") if j
            else (em.get_status_display() if em.status in ("en_route", "on_scene", "transporting", "arrived")
                  else "Finished" if em.status == "completed" and last else "Not started"),
            "completion": "Completed" if em.status == "completed"
            else "Cancelled" if em.status == "cancelled" else "Open"}


def verification_tasks(em):
    v = getattr(em, "verification", None)
    if v is None:
        return []
    if v.status in ("received", "verifying", "pending"):
        return ["The automatic check is still running. You can act without waiting."]
    if v.status == "failed":
        return ["The automatic check failed. Review the request yourself."]
    return list((v.result or {}).get("review") or [])


def build(em, user):
    em = EmergencyRequest.objects.select_related("patient", "assigned_hospital", "assigned_ambulance__driver",
                                                 "verification", "accepted_by").get(pk=em.pk)
    dispatcher = dc.is_dispatcher(user)
    nxt = sorted(services.ALLOWED_TRANSITIONS.get(em.status, set()) - {"assigned"})
    if not dispatcher:
        nxt = [s for s in nxt if s in ("arrived", "completed")] if user.role == "hospital" else []
    labels = {"en_route": "Ambulance left", "on_scene": "Ambulance reached patient",
              "transporting": "Patient picked up", "arrived": "Arrived at hospital", "completed": "Complete request",
              "cancelled": "Cancel request"}
    h = em.assigned_hospital
    prio = em.get_priority_display()
    v = getattr(em, "verification", None)
    return {
        "reference": em.reference, "status": em.status, "active": em.is_active, "statuses": statuses(em),
        "priority": {"current": prio, "by_operator": em.priority_overridden,
                     "suggested": v.get_assessed_priority_display() if v and v.assessed_priority else "Not available"},
        "accepted": {"by": _name(em.accepted_by), "at": _iso(em.accepted_at)} if em.accepted_at else None,
        "verification_tasks": verification_tasks(em),
        "map": {"patient": location.status(em), "ambulance": ambulance(em),
                "hospital": hospital_info(h) if h else None,
                "hospitals": [] if em.assigned_ambulance_id or not em.is_active else
                [{"name": x.name, "pos": [x.latitude, x.longitude]} for x in Hospital.objects.filter(is_active=True)],
                "simulation": journey_label(em)},
        "recommendations": recommendations(em), "progress": progress(em), "conversation": conversation(em),
        "actions": [{"status": s, "label": labels.get(s, s)} for s in nxt],
        "decisions": [{"label": a.get_outcome_display(), "reason": a.reason, "notes": a.notes,
                       "evidence": a.evidence, "by": _name(a.operator), "at": _iso(a.created_at)}
                      for a in em.assessments.select_related("operator")],
        "events": [{"status": l.status, "note": l.note, "by": _name(l.by), "at": _iso(l.at)}
                   for l in em.logs.select_related("by") if not l.note.startswith(MESSAGE_PREFIXES)],
        "notifications": [{"channel": n.get_channel_display(), "title": n.title, "at": _iso(n.created_at),
                           "to": n.recipient.username if n.recipient else n.hospital.name if n.hospital
                           else n.destination, "status": n.get_delivery_status_display(), "error": n.error}
                          for n in em.notifications.select_related("recipient", "hospital")[:60]] if dispatcher else [],
        "server_time": _iso(timezone.now()),
    }


def journey_label(em):
    j = em.journeys.exclude(status="CANCELLED").first()
    if not j:
        return None
    return {"status": j.get_status_display(), "open": j.is_open, "paused": bool(j.paused_at), "started": _iso(j.started_at),
            "updated": _iso(j.updated_at), "error": j.error}


def route(em):
    """Road route for an ambulance that is NOT simulated (a simulated journey brings its own). Cached, never made up."""
    a = em.assigned_ambulance
    if a is None or em.status not in ("assigned", "en_route", "transporting"):
        return {"coords": None, "note": "A route is shown after an ambulance is assigned."}
    if a.location_is_simulated:
        return {"coords": None, "note": "The ambulance position is simulated; the simulated journey shows its own route."}
    if em.status == "transporting":
        h = em.assigned_hospital
        end, to = ((h.latitude, h.longitude), "hospital") if h else (None, "hospital")
    else:
        end, to = journey.patient_location(em), "patient"
    if not journey.valid_coords(a.latitude, a.longitude) or not end or not journey.valid_coords(*end):
        return {"coords": None, "note": f"No route: a position is missing (ambulance or {to})."}
    raw = f"{a.latitude:.4f},{a.longitude:.4f};{end[0]:.4f},{end[1]:.4f}"
    key = "route-" + hashlib.sha256(raw.encode()).hexdigest()[:24]
    data = cache.get(key)
    if data is None:
        try:
            r = journey.fetch_route((a.latitude, a.longitude), end)
            data = {"coords": r["coords"], "distance_m": r["distance_m"], "duration_s": r["duration_s"],
                    "source": r["source"], "to": to, "note": ""}
        except journey.RoutingError as e:
            data = {"coords": None, "note": f"No road route: {e}."}
        cache.set(key, data, 60)
    return data
