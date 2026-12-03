"""Operator decision and ambulance dispatch.

    assess()  operator records whether an ambulance is needed, and why
    send()    SEND AMBULANCE TO PATIENT: assignment + authorization in one transaction, messages after the commit

Nothing here is called by AI. suggest() only sorts; the rules are not reviewed by a clinician. "Authorized" does not
mean the ambulance left: that is reported by the crew or an operator (or by a journey labelled SIMULATED).
"""
import logging

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ai_recommendation.geo import haversine_km
from ambulances.models import Ambulance, AmbulanceAssignment
from hospitals.models import Hospital
from . import services
from .models import AmbulanceAssessment, DispatchAuthorization, EmergencyRequest

log = logging.getLogger(__name__)
A = Ambulance.Status
O = AmbulanceAssessment.Outcome


class DispatchError(ValueError):
    """code: not_ready | unavailable | already_assigned"""
    def __init__(self, message, code="not_ready"):
        self.code = code
        super().__init__(message)


def is_dispatcher(user):
    return bool(user.is_authenticated and user.is_active
                and (user.is_superuser or user.role in ("admin", "operator")))


def auto_dispatch_enabled():
    return bool(getattr(settings, "EMERGENCY_AUTO_DISPATCH", False))


def latest_assessment(em):
    return em.assessments.select_related("operator").first()


def suggest(em):
    v = getattr(em, "verification", None)
    result = (v.result or {}) if v else {}
    level = (result.get("priority") or {}).get("level")
    why = list((result.get("priority") or {}).get("why") or [])
    if not em.conscious or em.patient_condition == "unresponsive":
        outcome, why = O.URGENT_REVIEW, why or ["reported as not responding"]
    elif level == "critical":
        outcome = O.REQUIRED
    elif level in ("high", "medium"):
        outcome = O.RECOMMENDED
    elif level == "low":
        outcome = O.ALTERNATIVE
    elif level == "undetermined":
        outcome = O.MORE_INFO
    else:
        outcome, why = O.URGENT_REVIEW, ["the automatic check has no result - a person must decide"]
    return {"outcome": outcome.value, "label": outcome.label, "why": why,
            "urgent": outcome in (O.REQUIRED, O.URGENT_REVIEW),
            "missing": result.get("questions", []),
            "note": "Suggestion from simple rules, not a diagnosis and not reviewed by a clinician. You decide."}


def assess(em, operator, outcome, reason, evidence=(), missing="", notes=""):
    if not is_dispatcher(operator):
        raise PermissionError("Only operators and administrators can record this decision.")
    if not em.is_active:
        raise DispatchError("This request is already closed.")
    if outcome not in O.values:
        raise DispatchError("Choose a decision.")
    reason = str(reason or "").strip()[:500]
    if not reason:
        raise DispatchError("Write the reason for your decision.")
    if not isinstance(evidence, (list, tuple)):
        raise DispatchError("Evidence must be a list.")
    missing = str(missing or "").strip()[:300]
    if outcome == O.MORE_INFO and not missing:
        raise DispatchError("Write what information is missing.")
    with transaction.atomic():
        a = AmbulanceAssessment.objects.create(
            emergency=em, operator=operator, outcome=outcome, reason=reason, missing_information=missing,
            evidence=[str(e)[:60] for e in evidence][:12], notes=str(notes or "").strip()[:2000])
        services.log_status(em, f"Decision: {a.get_outcome_display()}. {reason}", operator)
        transaction.on_commit(lambda: _safe(services.nudge_operators, em))
        if outcome == O.MORE_INFO:
            transaction.on_commit(lambda: _safe(services.request_info, em, operator, missing))
    return a


def ambulances_for(em):
    """Every ambulance with whether it can be sent. Straight-line distance only; no travel time is claimed."""
    located = em.location_source != "none"
    busy = set(AmbulanceAssignment.objects.filter(released_at__isnull=True).values_list("ambulance_id", flat=True))
    rows = []
    for a in Ambulance.objects.select_related("base_hospital", "driver"):
        ok = a.status == A.AVAILABLE and a.pk not in busy
        km = round(haversine_km(em.latitude, em.longitude, a.latitude, a.longitude), 2) if located else None
        als = a.ambulance_type == Ambulance.Type.ALS
        rows.append({"id": a.pk, "plate": a.plate_number, "type": a.get_ambulance_type_display(),
                     "status": a.status, "status_display": a.get_status_display(), "eligible": ok,
                     "hospital": a.base_hospital.name if a.base_hospital else "",
                     "driver": (a.driver.get_full_name() or a.driver.username) if a.driver else "",
                     "phone": a.contact_phone or (a.driver.phone if a.driver else ""),
                     "distance_km": km, "position_simulated": a.location_is_simulated,
                     "position_at": a.last_location_update.isoformat(), "recommended": False, "why": "",
                     "_rank": (km or 0) + (3 if em.priority in ("high", "critical") and not als else 0), "_als": als})
    rows.sort(key=lambda r: (not r["eligible"], r["_rank"], r["plate"]))
    if rows and rows[0]["eligible"]:
        best = rows[0]
        best["recommended"] = True
        why = ["available", f"{best['distance_km']} km away in a straight line" if located
               else "patient location unknown, so distance was not compared"]
        if best["_als"] and em.priority in ("high", "critical"):
            why.append("advanced unit for a high-priority request")
        if best["position_simulated"]:
            why.append("its position is SIMULATED")
        best["why"] = ", ".join(why)
    for r in rows:
        r.pop("_rank"), r.pop("_als")
    return rows


def stage(em):
    """One word for where the response is. A simulated departure is reported as simulated."""
    if em.status in ("completed", "cancelled"):
        return em.status.upper()
    if em.status == "assigned":
        asg = services.open_assignment(em)
        return "DISPATCH_AUTHORIZED" if asg and hasattr(asg, "authorization") else "AMBULANCE_ASSIGNED"
    if em.status == "pending":
        a = latest_assessment(em)
        if a is None:
            return "AWAITING_DECISION"
        return "AWAITING_AMBULANCE" if a.allows_dispatch else a.outcome.upper()
    return {"en_route": "AMBULANCE_DISPATCHED", "on_scene": "PATIENT_REACHED", "transporting": "PATIENT_COLLECTED",
            "arrived": "ARRIVED_AT_HOSPITAL"}[em.status]


def _hospital(em):
    """The hospital already chosen, else the first recommended one that is open."""
    if em.assigned_hospital and em.assigned_hospital.is_active:
        return em.assigned_hospital
    ids = [r["hospital_id"] for r in em.recommendations or []]
    found = Hospital.objects.filter(pk__in=ids, is_active=True).in_bulk()
    return next((found[i] for i in ids if i in found), None)


def state(em):
    """Everything the operator page needs."""
    a, asg = latest_assessment(em), services.open_assignment(em)
    auth = getattr(asg, "authorization", None) if asg else None
    journey = em.journeys.filter(is_open=True).first()
    default = _hospital(em)
    return {"reference": em.reference, "status": em.status, "status_display": em.get_status_display(),
            "stage": stage(em), "active": em.is_active, "located": em.location_source != "none",
            "movement_simulated": bool(journey), "suggestion": suggest(em),
            "assessment": a and {"outcome": a.outcome, "label": a.get_outcome_display(), "reason": a.reason,
                                 "missing": a.missing_information, "notes": a.notes, "evidence": a.evidence,
                                 "allows_dispatch": a.allows_dispatch, "at": a.created_at.isoformat(),
                                 "operator": a.operator.get_full_name() or a.operator.username},
            "hospitals": [{"id": h.pk, "name": h.name, "open": h.has_emergency_unit}
                          for h in Hospital.objects.filter(is_active=True)],
            "default_hospital": default.pk if default else None, "destination": em.location_description,
            "assignment": asg and {"ambulance": asg.ambulance.plate_number, "at": asg.assigned_at.isoformat()},
            "authorization": auth and {"operator": auth.operator.get_full_name() or auth.operator.username,
                                       "at": auth.authorized_at.isoformat(), "reason": auth.reason, "destination": auth.location_note,
                                       "hospital": em.assigned_hospital.name if em.assigned_hospital else ""},
            "ambulances": ambulances_for(em) if em.status in ("pending", "assigned") else []}


def send(em, operator, ambulance_id, reason, request_key, confirmed=False, location_note="", hospital_id=None,
         replace=False):
    """Returns (authorization, created). The same request_key never sends twice."""
    if not is_dispatcher(operator):
        raise PermissionError("Only operators and administrators can send an ambulance.")
    key = str(request_key or "").strip()
    if not 8 <= len(key) <= 64:
        raise DispatchError("The request key is missing. Reload the page.")
    if confirmed is not True:
        raise DispatchError("Confirm the dispatch first.")
    reason = str(reason or "").strip()[:500]
    if not reason:
        raise DispatchError("Write the reason for sending an ambulance.")
    try:
        ambulance_id = int(ambulance_id)
        hospital_id = int(hospital_id) if hospital_id else None
    except (TypeError, ValueError):
        raise DispatchError("Choose an ambulance.")
    try:
        with transaction.atomic():
            return _send(em.pk, operator, ambulance_id, reason, key, str(location_note or "").strip()[:255],
                         hospital_id, replace is True)
    except IntegrityError:  # two operators at the same moment: the database let only one through
        raise DispatchError("The ambulance or the request was assigned by someone else a moment ago.",
                            "already_assigned")


def _send(pk, operator, ambulance_id, reason, key, location_note, hospital_id, replace):
    em = EmergencyRequest.objects.select_for_update().get(pk=pk)
    old = DispatchAuthorization.objects.filter(request_key=key).first()
    if old:
        if old.emergency_id != em.pk or old.operator_id != operator.pk or old.assignment.ambulance_id != ambulance_id:
            raise DispatchError("This request key was already used.", "already_assigned")
        return old, False
    current = services.open_assignment(em)
    if current and not (replace and em.status == "assigned"):
        raise DispatchError(f"{current.ambulance.plate_number} is already assigned to this request.",
                            "already_assigned")
    if em.status not in ("pending", "assigned"):
        raise DispatchError(f"No ambulance can be sent: the request is \"{em.get_status_display()}\".")
    assessment = latest_assessment(em)
    if assessment is None or not assessment.allows_dispatch:
        raise DispatchError("Record a decision that an ambulance is needed first.")
    if em.location_source == "none" and not (location_note or em.location_description):
        raise DispatchError("The patient's location is unknown. Write where the ambulance should go.")
    amb = Ambulance.objects.filter(pk=ambulance_id).first()
    if amb is None:
        raise DispatchError("This ambulance does not exist.", "unavailable")
    if amb.assignments.filter(released_at__isnull=True).exists():
        raise DispatchError(f"{amb.plate_number} already has another assignment.", "already_assigned")
    if Ambulance.objects.filter(pk=amb.pk, status=A.AVAILABLE).update(status=A.DISPATCHED) != 1:
        raise DispatchError(f"{amb.plate_number} is not available.", "unavailable")
    hospital = _hospital(em)
    if hospital_id:
        hospital = Hospital.objects.filter(pk=hospital_id, is_active=True).first()
        if hospital is None:
            raise DispatchError("This hospital is not available.")
    if current:
        from . import journey
        journey.close_for_emergency(em, "Replaced by another ambulance")
        services.release_assignment(em, AmbulanceAssignment.Outcome.RELEASED)
        services.log_status(em, f"{current.ambulance.plate_number} released: replaced", operator)
    km = (round(haversine_km(em.latitude, em.longitude, amb.latitude, amb.longitude), 2)
          if em.location_source != "none" else None)
    asg = AmbulanceAssignment.objects.create(ambulance=amb, emergency=em, assigned_by=operator, distance_km=km,
                                             start_latitude=amb.latitude, start_longitude=amb.longitude)
    auth = DispatchAuthorization.objects.create(emergency=em, assignment=asg, assessment=assessment,
                                                operator=operator, reason=reason, location_note=location_note,
                                                request_key=key)
    before = em.status
    em.assigned_ambulance, em.assigned_hospital = amb, hospital
    em.ambulance_distance_km, em.eta_minutes = km, None
    em.status, em.dispatched_at = services.S.ASSIGNED, timezone.now()
    fields = ["assigned_ambulance", "assigned_hospital", "ambulance_distance_km", "eta_minutes", "status",
              "dispatched_at", "updated_at"]
    if location_note and not em.location_description:
        em.location_description = location_note
        fields.append("location_description")
    em.save(update_fields=fields)
    services.log_status(em, f"AMBULANCE_ASSIGNED {amb.plate_number} ({before} -> assigned)", operator)
    services.log_status(em, f"DISPATCH_AUTHORIZED {amb.plate_number}: {reason}", operator)
    transaction.on_commit(lambda: _after_send(em, amb, hospital, operator, location_note))
    return auth, True


def _safe(fn, *args, **kw):
    try:
        with transaction.atomic():
            fn(*args, **kw)
    except Exception:
        log.exception("dispatch side effect failed: %s", getattr(fn, "__name__", fn))


def _after_send(em, amb, hospital, operator, location_note):
    """The dispatch is already saved. A message that fails never undoes it, and each one is tried on its own."""
    from notifications.services import emergency_summary, notify_hospital, notify_responders, notify_user, sms
    from . import journey
    summary = emergency_summary(em) + (f" Location note: {location_note}." if location_note else "")
    _safe(services.accept_emergency, em, operator)  # stops the alarm for this request
    _safe(notify_user, em.patient, "Ambulance being sent",
          f"{em.reference}: an operator is sending ambulance {amb.plate_number}. You will be told when it leaves."
          + (f" Hospital: {hospital.name}." if hospital else ""), em, sms_too=True)
    if amb.driver:
        _safe(notify_user, amb.driver, f"GO: {em.priority.upper()} emergency {em.reference}", summary, em, sms_too=True)
    elif amb.contact_phone:
        _safe(sms, amb.contact_phone, f"GO: emergency {em.reference}", summary, em)
    _safe(notify_responders, f"Dispatch authorized {em.reference}", summary, em)
    if hospital:
        _safe(notify_hospital, hospital, f"Incoming patient - {em.priority.upper()}", summary, em)
    _safe(services.nudge_operators, em)
    _safe(_push_patient, em)
    journey.auto_start(em)  # SIMULATED units only


def _push_patient(em):
    from patient_monitoring.test_requests import push
    push(f"patient_{em.patient_id}", "emergency", None, reference=em.reference, status=em.status)


def counts(qs):
    """Dashboard numbers, straight from the database. `qs` is what this user may see."""
    from datetime import timedelta
    from django.db.models import OuterRef, Subquery
    newest = AmbulanceAssessment.objects.filter(emergency=OuterRef("pk")).order_by("-created_at", "-id")
    pending = qs.filter(status="pending").annotate(decision=Subquery(newest.values("outcome")[:1]))
    return {"awaiting_decision": pending.filter(decision__isnull=True).count(),
            "awaiting_ambulance": pending.filter(decision__in=AmbulanceAssessment.ALLOWS_DISPATCH).count(),
            "authorized": qs.filter(status="assigned").count(),
            "reached": qs.filter(status__in=["on_scene", "transporting"]).count(),
            "delayed": pending.filter(created_at__lt=timezone.now() - timedelta(minutes=15)).count()}
