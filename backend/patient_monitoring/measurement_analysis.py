"""Per-measurement analysis: every sentence is built from THIS patient's own numbers.

For each measurement of a test it computes, from all stored readings:
  latest, average, lowest, highest, number of readings, how many were outside the usual range,
  direction (first third vs last third of the test) and spread (stability),
then compares with the same measurement in the patient's previous completed test, takes the
measurement source into account (device / phone camera / typed in / simulated) and chooses a
recommendation from fine-grained value bands (not one generic text per level).
"""
from statistics import mean

from . import result_advice as ra

NORMAL, WATCH, SEE, URGENT = ra.NORMAL, ra.WATCH, ra.SEE, ra.URGENT
ORDER = ra.LEVEL_ORDER

NAME = {"temperature_c": "temperature", "heart_rate_bpm": "heart rate", "spo2_pct": "oxygen level",
        "blood_pressure": "blood pressure", "respiratory_rate": "breathing rate"}
UNIT = {"temperature_c": "°C", "heart_rate_bpm": "beats/min", "spo2_pct": "%", "blood_pressure": "mmHg",
        "respiratory_rate": "breaths/min"}
USUAL = {"temperature_c": "36.1-37.5 °C", "heart_rate_bpm": "60-100 beats/min at rest", "spo2_pct": "95-100 %",
         "blood_pressure": "below 120/80 mmHg", "respiratory_rate": "12-20 breaths/min"}
STABLE_SPREAD = {"temperature_c": 0.6, "heart_rate_bpm": 20, "spo2_pct": 3, "blood_pressure": 20, "respiratory_rate": 6}


def fmt(f, v):
    if v is None:
        return "-"
    return f"{v:.1f}" if f == "temperature_c" else f"{round(v):d}"


# ------------------------------------------------------------------ fine-grained bands
def band(f, v, dia=None):
    """(level, what it means, what to do) for one value - more steps than the 4 levels."""
    if f == "temperature_c":
        if v < 35: return URGENT, "much lower than normal (possible hypothermia)", "Warm up with blankets and warm drinks and get medical help now."
        if v < 36: return WATCH, "a little below normal", "Make sure the thermometer was used correctly (under the tongue or in the armpit, mouth closed, for the full time) and measure again."
        if v <= 37.5: return NORMAL, "normal", "Nothing to do for your temperature."
        if v < 38: return WATCH, "slightly raised, but not a fever", "Rest, drink water and measure again in 1-2 hours; a fever starts at 38 °C."
        if v < 39: return SEE, "a moderate fever", "Rest, drink plenty of fluids and see a health worker if it lasts more than 2 days or other symptoms appear."
        if v < 40: return SEE, "a high fever", "See a health worker today and ask for a malaria test; cool the body with light clothes."
        return URGENT, "a very high fever", "Get medical help now; cool the body with damp cloths while you wait."
    if f == "heart_rate_bpm":
        if v < 40: return URGENT, "very slow", "Get medical help now, especially if you feel dizzy, weak or faint."
        if v < 50: return SEE, "slow", "If you are not a trained athlete or you feel dizzy or tired, see a health worker for a heart check (ECG)."
        if v < 60: return WATCH, "slightly slow", "Often normal in fit people. Mention it at your next visit if you feel tired or dizzy."
        if v <= 100: return NORMAL, "normal", "Nothing to do for your heart rate."
        if v <= 110: return WATCH, "slightly fast", "Sit quietly for 10 minutes, avoid coffee and measure again."
        if v <= 130: return SEE, "fast for someone at rest", "Rest and drink water. If it stays above 100 at rest, see a health worker today."
        return URGENT, "very fast", "Get medical help now, especially with chest pain, breathlessness or fainting."
    if f == "spo2_pct":
        if v >= 97: return NORMAL, "very good", "Nothing to do for your oxygen level."
        if v >= 95: return NORMAL, "normal", "Nothing to do for your oxygen level."
        if v >= 93: return SEE, "slightly low", "Warm your hands, keep still for 1 minute and measure again. If it stays below 95 %, contact a health worker today."
        if v >= 90: return URGENT, "low", "Get medical help now, especially if breathing is hard."
        return URGENT, "very low", "Get emergency help now."
    if f == "blood_pressure":
        sys = v
        if sys > 180 or (dia or 0) > 120: return URGENT, "in the crisis range (above 180/120)", "Sit down, rest 5 minutes and measure once more; if still above 180/120, get medical help now."
        if sys < 80: return URGENT, "very low", "Lie down with your legs raised and get medical help now."
        if sys < 90: return SEE, "low", "Drink water, get up slowly and see a health worker if you feel dizzy or faint."
        if sys >= 160 or (dia or 0) >= 100: return SEE, "clearly high (stage 2)", "See a health worker within a few days to confirm and decide on treatment."
        if sys >= 140 or (dia or 0) >= 90: return SEE, "high (stage 2)", "Repeat the measurement on 2-3 different days; if it stays at 140/90 or more, see a health worker."
        if sys >= 130 or (dia or 0) >= 80: return WATCH, "slightly high (stage 1)", "Eat less salt, be active 30 minutes a day and check it again in a few weeks."
        if sys >= 120: return WATCH, "elevated (upper normal)", "Healthy habits keep it from rising: less salt, more activity, no tobacco."
        return NORMAL, "normal", "Nothing to do for your blood pressure."
    if f == "respiratory_rate":
        if v < 8: return URGENT, "far too slow", "Get emergency help now."
        if v < 12: return WATCH, "slower than usual", "Count again for one full minute while sitting still."
        if v <= 20: return NORMAL, "normal", "Nothing to do for your breathing rate."
        if v <= 24: return SEE, "faster than usual", "Rest and count again. If it stays above 20, or breathing feels hard, see a health worker today."
        return URGENT, "much too fast", "Get medical help now."
    raise KeyError(f)


# ------------------------------------------------------------------ statistics
def _series(readings, f):
    if f == "blood_pressure":
        return [(r, float(r.systolic_mmhg), float(r.diastolic_mmhg)) for r in readings
                if r.systolic_mmhg is not None and r.diastolic_mmhg is not None]
    return [(r, float(getattr(r, f)), None) for r in readings if getattr(r, f) is not None]


def _stats(rows):
    vals = [v for _, v, _ in rows]
    third = max(1, len(vals) // 3)
    out = {"count": len(vals), "latest": vals[-1], "mean": mean(vals), "min": min(vals), "max": max(vals),
           "start": mean(vals[:third]), "end": mean(vals[-third:])}
    if rows[0][2] is not None:
        d = [x for _, _, x in rows]
        out.update(dia_latest=d[-1], dia_mean=mean(d), dia_min=min(d), dia_max=max(d))
    return out


def _previous(req, f):
    """Average of the same measurement in the patient's previous completed test (or None)."""
    from .models import MedicalTestRequest
    prev = (MedicalTestRequest.objects.filter(patient=req.patient, status="completed", completed_at__isnull=False)
            .exclude(pk=req.pk).order_by("-completed_at"))
    if req.completed_at:
        prev = prev.filter(completed_at__lt=req.completed_at)
    for p in prev[:10]:
        rows = _series(list(p.readings.order_by("measured_at")), f)
        if rows:
            s = _stats(rows)
            return {"reference": p.reference, "date": p.completed_at, "mean": s["mean"], "dia_mean": s.get("dia_mean")}
    return None


SOURCE_NOTE = {"phone": "This value is a phone-camera estimate, which is less accurate than a medical device: "
                        "confirm it with a device before relying on it.",
               "manual": "This value was typed in by hand: check it was copied correctly from the device.",
               "simulated": "SIMULATED demonstration value - not a measurement of your body."}


def analyse_field(req, readings, f):
    rows = _series(readings, f)
    if not rows:
        return None
    s = _stats(rows)
    bp = f == "blood_pressure"
    show = (lambda a, b=None: f"{fmt(f, a)}/{fmt(f, b)}" if bp and b is not None else fmt(f, a))
    level, meaning, action = band(f, s["latest"], s.get("dia_latest"))
    out_of_range = sum(band(f, v, d)[0] != NORMAL for _, v, d in rows)
    unit = UNIT[f]
    latest_txt = show(s["latest"], s.get("dia_latest"))
    lines = [f"Your {NAME[f]} is {latest_txt} {unit}, which is {meaning} (usual: {USUAL[f]})."]
    if s["count"] > 1:
        lines.append(f"Over {s['count']} readings it was between {show(s['min'], s.get('dia_min'))} and "
                     f"{show(s['max'], s.get('dia_max'))} {unit}, average {show(s['mean'], s.get('dia_mean'))}.")
        if out_of_range == 0:
            lines.append("Every reading was within the usual range.")
        elif out_of_range == s["count"]:
            lines.append("All readings were outside the usual range, so this is not a one-off value.")
        else:
            lines.append(f"{out_of_range} of {s['count']} readings were outside the usual range.")
        spread = s["max"] - s["min"]
        change = s["end"] - s["start"]
        if spread <= STABLE_SPREAD[f] * 0.5:
            lines.append("The values were stable.")
        elif abs(change) >= STABLE_SPREAD[f] * 0.5:
            lines.append(f"It {'rose' if change > 0 else 'fell'} during the test (from about {show(s['start'])} "
                         f"to {show(s['end'])} {'mmHg top number' if bp else unit}).")
        elif spread > STABLE_SPREAD[f]:
            lines.append("The values varied a lot; keep still and measure in the same position each time.")
    # worst value matters too: an average can hide a dangerous moment
    worst = max((band(f, v, d)[0] for _, v, d in rows), key=ORDER.index)
    if ORDER.index(worst) > ORDER.index(level):
        lines.append(f"At least one reading was in the '{ra.LEVEL_TITLE[worst].lower()}' range, even though the last one is better.")
        level = max(level, worst if worst != URGENT else SEE, key=ORDER.index)
    prev = _previous(req, f)
    if prev:
        diff = s["mean"] - prev["mean"]
        when = prev["date"].strftime("%d %b")
        p_level = band(f, prev["mean"], prev.get("dia_mean"))[0]
        same = abs(diff) < STABLE_SPREAD[f] * 0.25
        txt = (f"Your last test on {when} averaged {show(prev['mean'], prev.get('dia_mean'))} {unit}: "
               + ("about the same." if same else f"now {'higher' if diff > 0 else 'lower'} by {fmt(f, abs(diff))}."))
        if p_level != NORMAL and level == NORMAL:
            txt += " It has come back to normal - good."
        elif p_level == NORMAL and level != NORMAL:
            txt += " It was normal last time, so this is a new change."
        elif p_level != NORMAL and level != NORMAL:
            txt += " It was also outside the usual range last time - please have it checked."
        lines.append(txt)
    src = rows[-1][0].source
    if src in SOURCE_NOTE:
        lines.append(SOURCE_NOTE[src])
    return {"key": f, "name": NAME[f].capitalize(), "level": level, "level_title": ra.LEVEL_TITLE[level],
            "value": f"{latest_txt} {unit}", "analysis": lines, "recommendation": action,
            "stats": {k: round(v, 1) for k, v in s.items()}, "previous": prev and {
                "reference": prev["reference"], "date": prev["date"].isoformat(), "mean": round(prev["mean"], 1)}}


def analyse(req, readings=None):
    readings = readings if readings is not None else list(req.readings.order_by("measured_at"))
    out = []
    for f in ("temperature_c", "heart_rate_bpm", "spo2_pct", "blood_pressure", "respiratory_rate"):
        a = analyse_field(req, readings, f)
        if a:
            out.append(a)
    return out
