"""Clinical result analysis: turns ALL measurements of a completed test into recommendations.

How it decides (no hidden machine learning - every step can be explained to the patient and the staff):
 1. Each value is graded against adult reference ranges (result_advice: normal / watch / see / urgent).
 2. Trend: how many of the test's readings were outside the range, and whether values went up or down.
 3. NEWS2 early-warning score (clinical.assess, Royal College of Physicians) on the latest set of values.
 4. Patterns: combinations that matter together (fever + fast pulse, low oxygen + fast breathing, ...).
 5. The patient's own record: age, allergies, long-term conditions.
The overall level is the most serious of these.

Medicines: only general, widely published self-care guidance (WHO / NHS / MedlinePlus) - for example
paracetamol for fever with the dose on the package, oral rehydration salts. Prescription medicines
(antibiotics, antimalarials, blood-pressure medicines) are never suggested for self-use: the advice
explains that a health worker decides them after examining the patient. Recorded allergies are respected.
This is decision support, not a diagnosis.
"""
from . import clinical, measurement_analysis as ma, result_advice as ra

NORMAL, WATCH, SEE, URGENT = ra.NORMAL, ra.WATCH, ra.SEE, ra.URGENT
ORDER = ra.LEVEL_ORDER
FIELDS = ("temperature_c", "heart_rate_bpm", "spo2_pct", "systolic_mmhg", "diastolic_mmhg", "respiratory_rate")
FOLLOW_UP = {NORMAL: "Repeat the test when you want, or if you start to feel unwell.",
             WATCH: "Measure again in the next few days, at rest and at the same time of day.",
             SEE: "Visit a health centre within 24 hours, or sooner if you feel worse.",
             URGENT: "Get medical help now: use the Emergency button or call 912. Do not wait."}


def _worst(*levels):
    return max((lv for lv in levels if lv), key=ORDER.index, default=NORMAL)


def _grade(field, v, other=None):
    """Level of one value (blood pressure needs both numbers)."""
    if field in ("systolic_mmhg", "diastolic_mmhg"):
        if other is None:
            return None
        sys, dia = (v, other) if field == "systolic_mmhg" else (other, v)
        return ra._blood_pressure(sys, dia)[0]
    fn = {"temperature_c": ra._temperature, "heart_rate_bpm": ra._heart_rate, "spo2_pct": ra._spo2,
          "respiratory_rate": ra._respiratory}[field]
    return fn(float(v))[0]


def _profile(patient):
    p = getattr(patient, "patient_profile", None)
    text = lambda s: (s or "").lower()
    cond, allerg = text(getattr(p, "chronic_conditions", "")), text(getattr(p, "allergies", ""))
    return {"age": getattr(p, "age", None), "conditions": getattr(p, "chronic_conditions", "") or "",
            "allergies": getattr(p, "allergies", "") or "",
            "hypertension": any(w in cond for w in ("hypertension", "high blood pressure", "pressure")),
            "diabetes": "diabet" in cond, "asthma": any(w in cond for w in ("asthma", "copd")),
            "heart": any(w in cond for w in ("heart", "cardiac")), "kidney": "kidney" in cond,
            "pregnant": "pregnan" in cond,
            "paracetamol_allergy": any(w in allerg for w in ("paracetamol", "acetaminophen")),
            "nsaid_allergy": any(w in allerg for w in ("ibuprofen", "aspirin", "nsaid"))}


def _trend(readings):
    """Per field: count, how many were outside the usual range, first and last value."""
    out = {}
    for f in FIELDS:
        vals = [(r, getattr(r, f)) for r in readings if getattr(r, f) is not None]
        if not vals:
            continue
        levels = []
        for r, v in vals:
            other = r.diastolic_mmhg if f == "systolic_mmhg" else r.systolic_mmhg if f == "diastolic_mmhg" else None
            lv = _grade(f, float(v), float(other) if other is not None else None)
            if lv:
                levels.append(lv)
        first, last = float(vals[0][1]), float(vals[-1][1])
        out[f] = {"count": len(vals), "abnormal": sum(lv != NORMAL for lv in levels), "first": first, "last": last,
                  "change": round(last - first, 1)}
    return out


def analyze(req):
    """Full analysis of one test request. Returns a dict (JSON-safe)."""
    from .test_requests import summary
    readings = list(req.readings.order_by("measured_at"))
    latest = summary(req)
    simulated = any(r.is_simulated for r in readings)
    values = ra.for_summary(latest)  # per-value meaning and action
    if not values["items"]:
        return {"level": None, "items": []}
    prof = _profile(req.patient)
    last = {f: next((getattr(r, f) for r in reversed(readings) if getattr(r, f) is not None), None) for f in FIELDS}
    t, hr, spo2, sys, dia, rr = (float(last[f]) if last[f] is not None else None for f in FIELDS)

    news = clinical.assess({"temperature_c": t, "heart_rate_bpm": hr, "spo2_pct": spo2, "systolic_mmhg": sys,
                            "respiratory_rate": rr})
    news_level = {"high": URGENT, "medium": SEE, "low_medium": SEE}.get(news.get("risk"), NORMAL)
    trend = _trend(readings)

    patterns, self_care, medicines, health_worker = [], [], [], []

    def pattern(level, title, why):
        patterns.append({"level": level, "title": title, "why": why})

    fever = t is not None and t >= 38
    fast_hr = hr is not None and hr > 100
    fast_rr = rr is not None and rr > 20
    low_o2 = spo2 is not None and spo2 < 95
    low_bp = sys is not None and sys < 90
    high_bp = sys is not None and (sys >= 140 or (dia or 0) >= 90)

    # ---- patterns (combinations matter more than single numbers)
    if fever and (low_o2 or low_bp or (fast_hr and fast_rr)):
        pattern(URGENT, "Signs of a serious infection",
                "Fever together with " + ", ".join(x for x, on in (("low oxygen", low_o2), ("low blood pressure", low_bp),
                                                                   ("a fast pulse and fast breathing", fast_hr and fast_rr)) if on)
                + " can mean the infection is affecting the whole body. This needs a doctor today.")
    elif fever and fast_hr:
        pattern(SEE, "Your body may be fighting an infection",
                "Fever with a fast pulse is common with infections such as malaria, flu or a urinary infection.")
    elif fever:
        pattern(SEE, "Fever", "A temperature of 38 °C or more usually means an infection.")
    if low_o2 and fast_rr:
        pattern(URGENT if spo2 < 92 else SEE, "Breathing problem",
                "Low oxygen with fast breathing can come from pneumonia, asthma or a heart problem.")
    if low_bp and fast_hr:
        pattern(SEE, "Possible dehydration or blood loss",
                "Low blood pressure with a fast pulse often means the body is short of fluid.")
    bp_t = trend.get("systolic_mmhg")
    if high_bp and bp_t and bp_t["abnormal"] >= max(2, bp_t["count"] // 2):
        pattern(SEE, "Blood pressure stays high" + (" despite known high blood pressure" if prof["hypertension"] else ""),
                f"{bp_t['abnormal']} of {bp_t['count']} readings were above the usual range, so this is not a single "
                f"high value." + (" Your treatment may need to be reviewed." if prof["hypertension"] else ""))
    if fast_hr and not fever and not low_bp:
        pattern(WATCH, "Fast pulse at rest", "Stress, coffee, dehydration, pain or a heart rhythm problem can cause it.")
    for f, tr in trend.items():
        if tr["count"] >= 3 and f in ("temperature_c", "respiratory_rate", "heart_rate_bpm") and tr["change"] > 0 \
                and _grade(f, tr["last"]) in (SEE, URGENT):
            pattern(WATCH, "Values are rising during the test",
                    f"{result_label(f)} went from {tr['first']:g} to {tr['last']:g} during the test.")
            break

    # ---- what to do yourself
    if fever:
        self_care += ["Rest and drink plenty of water or other fluids.",
                      "Wear light clothes and keep the room cool. Do not wrap up in blankets.",
                      "Sleep under a mosquito net."]
        if prof["paracetamol_allergy"]:
            medicines.append("You have a recorded allergy to paracetamol: do not take it. Ask a health worker "
                             "what you can take for the fever.")
        else:
            medicines.append("Paracetamol can lower the fever and ease pain. Take only the dose written on the package "
                             "(or the dose a pharmacist tells you), leave at least 4 hours between doses and never take "
                             "more than the daily maximum. Avoid it if you have liver disease.")
        medicines.append("Avoid ibuprofen and aspirin until a health worker has checked you: some fevers "
                         "(such as dengue) can cause bleeding.")
        health_worker += ["A malaria test (rapid test or blood smear) - malaria is common in Rwanda and needs "
                          "prescribed medicine.",
                          "An examination to find the cause of the fever; antibiotics are given only for a confirmed "
                          "bacterial infection - never take leftover antibiotics."]
    if low_bp or (fast_hr and not fever):
        self_care.append("Drink fluids regularly in small sips; sit or lie down if you feel dizzy.")
        medicines.append("Oral rehydration salts (ORS) replace water and salts lost through diarrhoea, vomiting or "
                         "sweating. Mix one sachet exactly as written on the package with clean water.")
    if high_bp:
        self_care += ["Eat less salt and salty foods, avoid alcohol and tobacco, and be active most days.",
                      "Measure again after sitting quietly for 5 minutes, and on other days, to confirm."]
        medicines.append("If you already have blood-pressure medicine, take it exactly as prescribed. Do not start, "
                         "stop or double a blood-pressure medicine yourself.")
        health_worker.append("Confirming the blood pressure with repeated readings and, if it stays high, deciding on "
                             "treatment (lifestyle changes and/or prescribed medicine) and checking kidneys and blood sugar.")
    if low_o2 or fast_rr:
        self_care.append("Sit upright, stay calm and avoid smoke and dust.")
        if prof["asthma"]:
            medicines.append("You have asthma or COPD on record: use your reliever inhaler the way your health worker "
                             "showed you. If it does not help within a few minutes, get help immediately.")
        health_worker.append("A check of the lungs and oxygen level; oxygen or other treatment may be needed.")
    if hr is not None and hr < 50:
        health_worker.append("An ECG (heart tracing) if a slow pulse comes with dizziness, tiredness or fainting.")
    if prof["diabetes"] and fever:
        self_care.append("You have diabetes on record: check your blood sugar more often while you have a fever.")
    if prof["pregnant"] and (fever or high_bp):
        pattern(SEE, "Pregnancy", "Fever or high blood pressure in pregnancy must always be checked by a midwife or doctor.")

    measurements = ma.analyse(req, readings)
    level = _worst(values["level"], news_level, *(p["level"] for p in patterns), *(m["level"] for m in measurements))
    if level == NORMAL:
        self_care.append("Keep healthy habits: balanced meals, regular activity, enough sleep and no tobacco.")
    if level == URGENT:
        self_care.insert(0, "Do not stay alone. Ask someone to stay with you until you get help.")
    note = ("These limits are for adults; children have other normal values - ask a health worker."
            if prof["age"] is not None and prof["age"] < 16 else "")
    return {"level": level, "title": ra.LEVEL_TITLE[level], "items": values["items"], "patterns": patterns,
            "measurements": measurements,
            "news2": {"score": news.get("score"), "partial": news.get("partial"), "risk_label": news.get("risk_label")},
            "trend": trend, "self_care": _unique(self_care), "medicines": _unique(medicines),
            "health_worker": _unique(health_worker), "follow_up": FOLLOW_UP[level], "note": note,
            "simulated": simulated, "profile": {"age": prof["age"], "conditions": prof["conditions"],
                                                "allergies": prof["allergies"]}}


def result_label(f):
    return {"temperature_c": "Temperature", "heart_rate_bpm": "Heart rate", "spo2_pct": "Oxygen level",
            "systolic_mmhg": "Blood pressure", "diastolic_mmhg": "Blood pressure",
            "respiratory_rate": "Breathing rate"}[f]


def _unique(xs):
    seen, out = set(), []
    for x in xs:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def as_text(a):
    """Plain text for the patient's message (no links)."""
    if not a.get("items"):
        return ""
    parts = [f"{a['title']}."]
    for m in a.get("measurements", []):
        parts.append(f"{m['name']} - " + " ".join(m["analysis"]) + f" Recommendation: {m['recommendation']}")
    parts += [f"{p['title']}: {p['why']}" for p in a["patterns"]]
    if a["self_care"]:
        parts.append("What you can do: " + " ".join(a["self_care"]))
    if a["medicines"]:
        parts.append("Medicines: " + " ".join(a["medicines"]))
    if a["health_worker"]:
        parts.append("A health worker may do: " + " ".join(a["health_worker"]))
    parts += [a["follow_up"], a["note"]] if a["note"] else [a["follow_up"]]
    return " ".join(parts)


def for_reading(reading):
    """Recommendation for ONE set of measured values (used for a patient's vital-sign alert).
    Same rules as analyze(): reference ranges per value, NEWS2, most serious level wins."""
    units = {"temperature_c": " °C", "heart_rate_bpm": " bpm", "spo2_pct": " %", "respiratory_rate": " /min"}
    summary = {}
    for f in ("temperature_c", "heart_rate_bpm", "spo2_pct", "respiratory_rate"):
        v = getattr(reading, f)
        if v is not None:
            summary[f] = {"label": result_label(f), "value": v, "display": f"{v}{units[f]}"}
    if reading.systolic_mmhg is not None and reading.diastolic_mmhg is not None:
        bp = f"{reading.systolic_mmhg}/{reading.diastolic_mmhg}"
        summary["blood_pressure"] = {"label": "Blood pressure", "value": bp, "display": f"{bp} mmHg"}
    values = ra.for_summary(summary)
    if not values["items"]:
        return {"level": None, "items": []}
    num = lambda f: float(getattr(reading, f)) if getattr(reading, f) is not None else None
    news = clinical.assess({f: num(f) for f in ("temperature_c", "heart_rate_bpm", "spo2_pct", "systolic_mmhg",
                                                "respiratory_rate")})
    level = _worst(values["level"], {"high": URGENT, "medium": SEE, "low_medium": SEE}.get(news.get("risk"), NORMAL))
    prof = _profile(reading.patient)
    return {"level": level, "title": ra.LEVEL_TITLE[level], "items": values["items"],
            "news2": {"score": news.get("score"), "partial": news.get("partial"), "risk_label": news.get("risk_label")},
            "follow_up": FOLLOW_UP[level], "simulated": reading.is_simulated,
            "note": ("These limits are for adults; children have other normal values - ask a health worker."
                     if prof["age"] is not None and prof["age"] < 16 else "")}
