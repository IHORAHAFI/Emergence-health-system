"""Automatic advice for a patient's test results.

Each measured value is compared with ADULT reference ranges taken from the medical library sources
(MedlinePlus pulse / blood pressure / rapid breathing, NHS dehydration and arrhythmia pages, and the
existing vital-signs articles). The advice says what the number means, what to do, and which library
article explains it. It is general information, never a diagnosis or a treatment.

Safety rules:
* Values outside the safe range always end in "get help now" and also alert the operators.
* SIMULATED values are said to be demonstration data, not the patient's body.
* Children and pregnancy have other ranges: the advice says so instead of applying adult limits.
"""
NORMAL, WATCH, SEE, URGENT = "normal", "watch", "see", "urgent"
LEVEL_ORDER = [NORMAL, WATCH, SEE, URGENT]
LEVEL_TITLE = {NORMAL: "Within the usual range", WATCH: "Keep an eye on it",
               SEE: "Talk to a health worker", URGENT: "Get medical help now"}

# Library article per measurement (KnowledgeDocument.slug). A missing article is simply not linked.
ARTICLE = {"temperature_c": "body-temperature", "heart_rate_bpm": "pulse-measuring", "spo2_pct": "oxygen-saturation",
           "blood_pressure": "blood-pressure-categories", "respiratory_rate": "rapid-breathing"}


def _temperature(v):
    if v < 35:
        return URGENT, "Your temperature is very low.", "Get medical help now, keep warm and do not stay alone."
    if v < 36:
        return WATCH, "Your temperature is a little low.", "Check the thermometer is used correctly and measure again."
    if v < 38:
        return NORMAL, "Your temperature is normal.", "No action needed."
    if v < 40:
        return SEE, "You have a fever.", ("Rest and drink plenty of fluids. See a health worker if it lasts more than "
                                          "2 days, or at once if you have a stiff neck, rash, confusion or trouble breathing. "
                                          "In Rwanda a fever can be malaria: ask for a malaria test.")
    return URGENT, "Your temperature is very high.", "Get medical help now."


def _heart_rate(v):
    if v < 40:
        return URGENT, "Your heart rate is very slow.", "Get medical help now, especially if you feel dizzy or faint."
    if v < 60:
        return WATCH, "Your heart rate is slower than usual.", ("This can be normal for very fit people. See a health "
                                                                "worker if you feel dizzy, tired or faint.")
    if v <= 100:
        return NORMAL, "Your heart rate is normal (60-100 at rest).", "No action needed."
    if v <= 130:
        return SEE, "Your heart rate is fast for a resting person.", ("Sit down, rest 10 minutes and measure again. "
                                                                      "Fever, dehydration or anxiety can cause it. See a "
                                                                      "health worker if it stays high.")
    return URGENT, "Your heart rate is very fast.", ("Get medical help now, especially with chest pain, "
                                                     "breathlessness or fainting.")


def _spo2(v):
    if v >= 95:
        return NORMAL, "Your oxygen level is normal.", "No action needed."
    if v >= 92:
        return SEE, "Your oxygen level is a little low.", ("Warm your hand, keep still and measure again. If it stays "
                                                           "below 95%, talk to a health worker today.")
    return URGENT, "Your oxygen level is low.", "Get medical help now, especially if breathing is hard or lips look blue."


def _blood_pressure(sys, dia):
    if sys > 180 or dia > 120:
        return URGENT, "Your blood pressure is very high (above 180/120).", "Get medical help now."
    if sys < 90:
        return SEE, "Your blood pressure is low.", ("Sit or lie down and drink some water. Get help at once if you "
                                                     "faint, feel confused or have chest pain.")
    if sys >= 140 or dia >= 90:
        return SEE, "Your blood pressure is high (stage 2).", ("Measure again after 5 minutes of rest. If it stays high "
                                                               "on another day, see a health worker.")
    if sys >= 130 or dia >= 80:
        return WATCH, "Your blood pressure is slightly high (stage 1).", ("One reading is not a diagnosis. Check it again "
                                                                          "on other days; less salt and regular activity help.")
    if sys >= 120:
        return WATCH, "Your blood pressure is elevated.", "Check it again from time to time."
    return NORMAL, "Your blood pressure is normal.", "No action needed."


def _respiratory(v):
    if v < 8 or v > 24:
        return URGENT, "Your breathing rate is far from normal.", "Get medical help now."
    if v > 20:
        return SEE, "You are breathing faster than usual.", ("Rest and count again for a full minute. See a health "
                                                             "worker if it stays fast, or get help at once if breathing is hard.")
    if v < 12:
        return WATCH, "You are breathing slower than usual.", "Count again for a full minute at rest."
    return NORMAL, "Your breathing rate is normal (12-20 per minute).", "No action needed."


def _articles(slugs):
    from medical_rag.models import KnowledgeDocument
    return {d.slug: d for d in KnowledgeDocument.objects.filter(slug__in=slugs)}


def for_summary(summary, patient=None, simulated=False):
    """summary: test_requests.summary(req). Returns {"level", "title", "items": [...], "note"}; items is empty
    when nothing was measured."""
    items = []
    for key, s in summary.items():
        v = s["value"]
        try:
            if key == "blood_pressure":
                sys, dia = (int(x) for x in str(v).split("/"))
                level, meaning, action = _blood_pressure(sys, dia)
            else:
                fn = {"temperature_c": _temperature, "heart_rate_bpm": _heart_rate, "spo2_pct": _spo2,
                      "respiratory_rate": _respiratory}.get(key)
                if fn is None:
                    continue
                level, meaning, action = fn(float(v))
        except (TypeError, ValueError):
            continue
        items.append({"key": key, "label": s["label"], "display": s["display"], "level": level,
                      "level_title": LEVEL_TITLE[level], "meaning": meaning, "action": action})
    if not items:
        return {"level": None, "title": "", "items": [], "note": ""}
    docs = _articles([ARTICLE[i["key"]] for i in items if i["key"] in ARTICLE])
    for i in items:
        d = docs.get(ARTICLE.get(i["key"]))
        i["article"] = ({"title": d.title, "source": d.source_name,  # no link: the patient gets plain advice only
                         "reviewed": d.review_status == "approved"} if d else None)
    level = max((i["level"] for i in items), key=LEVEL_ORDER.index)
    note = ("Automatic advice from the medical library - general information, not a diagnosis. "
            "If you feel very unwell, use the Emergency button or call 912.")
    from .services import age_group
    if patient is not None and age_group(patient=patient) == "child":
        note = "These limits are for adults; children have different normal values. Ask a health worker. " + note
    if simulated:
        note = "These are SIMULATED demonstration values, not your body - this advice only shows how it works. " + note
    return {"level": level, "title": LEVEL_TITLE[level], "items": items, "note": note}


def as_text(advice):
    """One short paragraph for the notification."""
    if not advice["items"]:
        return ""
    lines = [f"{i['label']}: {i['meaning']} {i['action'] if i['level'] != NORMAL else ''}".strip()
             for i in advice["items"]]
    return f"{advice['title']}. " + " ".join(lines) + " " + advice["note"]
