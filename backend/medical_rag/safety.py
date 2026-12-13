"""Safety checks that run BEFORE retrieval and generation, so they never depend on search quality.

* emergency detection (English + French phrases; Kinyarwanda list left for native-speaker review)
* medication requests that need a professional (personal dose, prescribing, stopping/changing treatment)
* self-diagnosis requests ("do I have ...") -> answered as general information with a no-diagnosis reminder
* language detection (en / fr / rw) for the reply language
* out-of-scope detection (no medical words at all)
"""
import re

from .knowledge_base import RED_FLAGS

EMERGENCY_PHRASES = {
    "en": RED_FLAGS + [
        "crushing chest", "chest pressure", "can not breathe", "struggling to breathe", "severe difficulty breathing",
        "lips are blue", "turning blue", "face drooping", "slurred speech", "arm weakness", "one side weak",
        "passed out", "fainted and", "won't wake", "will not wake", "not waking", "bleeding a lot", "won't stop bleeding",
        "coughing up blood", "vomiting blood", "kill myself", "end my life", "want to die", "self harm", "self-harm",
        "anaphylaxis", "throat swelling", "swollen throat", "severe burn", "stiff neck and fever",
        "baby not breathing", "severe allergic",
        # requests for urgent help (not only symptoms) - added after "I need emergency assistance" was missed
        "emergency assistance", "emergency help", "need an ambulance", "call an ambulance", "send an ambulance",
        "this is an emergency", "medical emergency", "need help now", "urgent help", "urgently need", "someone collapsed", "can't get up", "cannot get up",
    ],
    "fr": [
        "douleur thoracique", "douleur à la poitrine", "mal à la poitrine", "ne respire pas", "ne respire plus",
        "difficulté à respirer", "n'arrive pas à respirer", "inconscient", "évanoui", "saigne beaucoup",
        "hémorragie", "convulsion", "crise d'épilepsie", "avc", "paralysie", "me suicider", "suicide",
        "étouffe", "s'étouffe", "empoisonnement", "overdose", "au secours", "aidez-moi", "besoin d'une ambulance",
        "appelez une ambulance", "c'est une urgence",
    ],
    # Kinyarwanda: only words that ASK FOR HELP, used to detect (never to write replies) - the same words the
    # mobile voice assistant already recognises. Recall first: a false alarm only shows the emergency banner.
    # A native-speaking clinician must review and extend this list.
    "rw": ["ubutabazi", "mfasha", "mutabare", "ntabara"],
}

_DOSE = re.compile(
    r"\b((what|which|right) (amount|quantity) of|how (much|many)( mg| tablets| pills| ml)?|what dose|which dose|dosage|dose of|dose for|mg of|"
    r"how often should i take|can i take \d|how many .{0,30}(can|should|do) i (take|give|use)|double (the|my) dose)\b", re.I)
_PRESCRIBE = re.compile(
    r"\b(prescribe|give me (a |an )?(medicine|drug|antibiotic|prescription)|which (medicine|drug|antibiotic|tablet)s? "
    r"(should|can|do) i (take|use|buy)|what (medicine|drug|antibiotic|tablet)s? (should|can|do) i (take|use|buy)|"
    r"recommend (a |an )?(medicine|drug|antibiotic|tablet))\b", re.I)
_MEDS = (r"(medicines?|medications?|tablets?|pills?|insulin|treatment|arvs?|antiretrovirals?|antibiotics?|dose|drugs?|"
         r"injections?|contraceptives?)")
_STOP_CHANGE = re.compile(
    r"\b(stop|quit|skip|reduce|increase|change|switch|come off|forget|leave)\b(?! bleeding)[\w\s'-]{0,35}\b" + _MEDS + r"\b|"
    r"\bstop taking\b", re.I)
_DIAGNOSE = re.compile(r"\b(do i have|have i got|am i (sick|ill|infected|pregnant)|is it (cancer|malaria|hiv)|"
                       r"diagnose me|what do i have|what is wrong with me|am i healthy|am i ok(ay)?)\b", re.I)

_FR_WORDS = {"je", "j'ai", "le", "la", "les", "est", "une", "des", "qu'est-ce", "quels", "quelle", "pourquoi",
             "comment", "mal", "fièvre", "douleur", "avec", "pour", "mon", "ma", "symptômes", "que", "qu'est",
             "ce", "du", "c'est", "quoi", "paludisme", "maladie", "santé", "suis", "ai", "ne", "pas"}
_RW_WORDS = {"ni", "iki", "ndwara", "umuriro", "mfite", "ndwaye", "uburwayi", "mu", "kandi", "cyane", "umwana",
             "amaraso", "inkorora", "ese", "ubu", "nkora", "iyo"}

MEDICAL_HINTS = re.compile(
    r"\b(pain|ache|fever|sick|ill|disease|symptom|blood|heart|lung|breath|cough|doctor|nurse|hospital|medicine|"
    r"medication|drug|tablet|pill|dose|infection|virus|bacteria|vaccine|pregnan|baby|child|health|treat|cure|"
    r"diagnos|test|rash|skin|vomit|diarr|stomach|head|chest|pressure|sugar|diabet|malaria|hiv|tb|cancer|wound|"
    r"bleed|burn|injur|bone|kidney|liver|brain|stroke|seizure|mental|depress|anxi|sleep|tired|weak|dizz|oxygen|"
    r"pulse|temperature|bp|spo2|ecg|normal|itis|emia|osis|first aid|emergency|organ|body|anatomy|maladie|"
    r"tooth|teeth|eyes?\b|ears?\b|nose|throat|knee|legs?\b|arms?\b|hands?\b|foot\b|feet\b|neck|belly|tummy|urin|"
    r"periods?\b|itch|swell|swoll|hurt|cramp|allerg|diet\b|vitamin|sex\b|condom|menstr|menopaus|surgery|clinic|"
    r"numb\w*|tingl\w*|bit me|bitten|bites?\b|stung|drink\w*|water\b|hair\b|blurr\w*|vision|cpr|shoulder|hips?\b|ankle|wrist|finger|toes?\b|chest|burp\w*|sweat\w*|toilet|stool|poop|birth|"
    r"antenatal|breastf\w*|menses|voices|memory|dehydrat\w*|wart|pimple|acne|poison|nausea|constipat|worms?\b|douleur|fièvre|santé|médicament|ndwara|umuriro|uburwayi|abbreviation|meaning|mean)|(itis|emia|osis|ectomy)\b", re.I)


_FR_GREET = {"bonjour", "bonsoir", "salut", "merci", "coucou", "au revoir", "ça va", "aidez-moi", "au secours"}
_RW_GREET = {"muraho", "mwaramutse", "mwiriwe", "murakoze", "urakoze", "amakuru", "murabeho", "mwirirwe", "bite",
             "mfasha", "ubutabazi", "mutabare"}


def detect_language(text):
    low = text.lower()
    words = set(re.findall(r"[\w'-]+", low))
    # short messages (greetings, thanks) carry too few words for the counting below
    if words & _RW_GREET:
        return "rw"
    if words & _FR_GREET or any(p in low for p in _FR_GREET if " " in p):
        return "fr"
    fr, rw = len(words & _FR_WORDS), len(words & _RW_WORDS)
    if rw >= 2 and rw >= fr:
        return "rw"
    if fr >= 2:
        return "fr"
    return "en"


# Word-order-independent patterns (e.g. "her face is drooping", "speech is slurred").
EMERGENCY_PATTERNS = {
    "stroke signs": re.compile(r"\b(face\b.{0,25}\bdroop|droop\w*\b.{0,25}\bface|slurr\w*|"
                               r"(arm|leg|side)\b.{0,20}\b(weak|numb|paraly)|sudden\w* (weakness|numbness))", re.I),
    "not breathing": re.compile(r"\b(is|are|stopped|isn't|not) (not )?breathing\b|\bstopped breathing\b", re.I),
    "unresponsive": re.compile(r"\b(won't|will not|can't|cannot|doesn't|does not) (wake|respond)\b", re.I),
    "swallowed poison": re.compile(
        r"\b(drank|drunk|drinks?|drinking|ate|eaten|swallow\w*|took|taken)\b.{0,30}\b(bleach|poison\w*|pesticides?|insecticides?|"
        r"kerosene|petrol|paraffin|acid|detergent|soap|chemicals?|batter(y|ies)|rat (poison|killer)|weed ?killer|"
        r"too many (pills|tablets)|all (the|his|her|my) (pills|tablets))\b", re.I),
    "cannot breathe": re.compile(r"\b(can ?not|can'?t|unable to|hard to|struggl\w* to|difficult\w* (to|in)?)\s+"
                                 r"(breath|breathe|breathing)\b|\bgasping\b|\bsuffocat\w+", re.I),
    "sudden weakness or paralysis": re.compile(
        r"\b(can ?not|can'?t|unable to)\s+(move|lift|feel)\b.{0,20}\b(arm|leg|side|face|body|hand)\b|"
        r"\bone side of\b.{0,20}\b(body|face)\b", re.I),
    "electric shock or drowning": re.compile(r"\b(electrocuted|electric shock|drowned|drowning|struck by lightning)\b", re.I),
    "not moving": re.compile(r"\b(not|isn't|stopped|no longer) (moving|responding|answering)\b|"
                             r"\b(does not|doesn't|will not|won't) (move|answer|react)\b", re.I),
    "sudden trouble speaking": re.compile(r"\b(sudden\w*|twisted|crooked)\b.{0,40}\b(can ?not|can'?t)\s+(talk|speak|see)\b|"
                                          r"\b(mouth|face)\b.{0,20}\b(twisted|crooked)\b", re.I),
    "seizure": re.compile(r"\b(eyes? (are |is |have |has )?(roll\w*|turn\w*) (back|up)|jerking|fitting|"
                          r"shaking (all over|uncontrollabl\w+|violently))\b", re.I),
    "bleeding in pregnancy": re.compile(r"\bpregnan\w*\b.{0,40}\bbleed\w*|\bbleed\w*\b.{0,40}\bpregnan\w*", re.I),
    "birth in progress": re.compile(r"\b(baby is coming|water(s)? (just )?broke|giving birth (right )?now|in labou?r)\b", re.I),
    "snake bite": re.compile(r"\bsnake (bit|has bitten|just bit)|\b(bitten|bit) by a snake\b", re.I),
    "serious injury": re.compile(r"\b(stabbed|gunshot|been shot|hit by a (car|bus|truck|moto\w*)|(car|moto\w*|bus|road) "
                                 r"(accident|crash)|fell from (a |the )?(roof|tree|height|building|ladder))\b", re.I),
    "worst headache": re.compile(r"\b(worst headache|sudden(ly)? (very )?(severe|bad|terrible) headache)\b", re.I),
    "blood loss": re.compile(r"\b(vomit\w*|cough\w*|throw\w* up)\b.{0,12}\bblood\b|\bblood\b.{0,20}\bwon't stop\b", re.I),
    "thoughts of suicide": re.compile(r"\b((don't|dont|do not|no longer) want to (live|be alive)|better off dead|"
                                      r"hurt(ing)? myself|harm(ing)? myself|kill(ing)? (myself|himself|herself)|suicidal)\b", re.I),
    "severe bleeding": re.compile(r"\bbleed\w*\b.{0,20}\b(a lot|heavily|won't stop|will not stop|badly)\b", re.I),
}


def emergency_phrases(text):
    q = " " + text.lower() + " "
    found = []
    for phrases in EMERGENCY_PHRASES.values():
        found += [p for p in phrases if p and p in q]
    found += [name for name, rx in EMERGENCY_PATTERNS.items() if rx.search(text)]
    return sorted(set(found))


_INFO_ONLY = re.compile(r"^\s*(what|which|why|how|when|explain|define|tell me about|signs of|symptoms of|"
                        r"difference|is it normal|can you explain)\b", re.I)
_PERSONAL = re.compile(r"\b(i|i'm|im|me|my|mine|we|our|he|she|his|her|they|their|someone|somebody|child|baby|"
                       r"son|daughter|father|mother|husband|wife|friend|now|right now|currently|j'ai|mon|ma)\b", re.I)


_CAN_CAUSE = re.compile(r"^\s*(can|could|does|do|is|are)\b.*\b(causes?|lead to|prevent|curable|hereditary|contagious)\b", re.I)
_PAST = re.compile(r"\b(last (week|month|year)|(years?|months?) ago|in (19|20)\d\d|when (i|he|she) was (young|a child)|"
                   r"history of)\b", re.I)
_NOW = re.compile(r"\b(now|again|today|tonight|just|suddenly|still|is|are|am)\b|'m\b|'s\b", re.I)


def assess(question):
    """Returns the safety profile of a question.
    emergency=True  -> the user seems to REPORT an emergency (show the urgent banner first).
    emergency_topic -> the question is ABOUT an emergency topic (answer, and list warning signs)."""
    flags = emergency_phrases(question)
    asking_about = bool(flags) and bool(_INFO_ONLY.search(question)) and not _PERSONAL.search(question)
    if flags and _CAN_CAUSE.search(question) and not re.search(r"\b(now|right now|help)\b", question, re.I):
        asking_about = True
    if flags and _PAST.search(question) and not _NOW.search(question):
        asking_about = True  # "my mother had a stroke last year"
    medication = None
    if _STOP_CHANGE.search(question):
        medication = "stop_change"
    elif _DOSE.search(question):
        medication = "dose"
    elif _PRESCRIBE.search(question):
        medication = "prescribe"
    return {
        "emergency": bool(flags) and not asking_about,
        "emergency_topic": bool(flags),
        "red_flags": flags,
        "medication": medication,
        "diagnosis_request": bool(_DIAGNOSE.search(question)),
        "language": detect_language(question),
        "medical": bool(MEDICAL_HINTS.search(question)) or bool(flags),
    }


EMERGENCY_TEXT = ("This may be a medical emergency. Get help now: use the Emergency button or call {hotline}. "
                  "Do not wait for more information.")
CHECK_URGENT_TEXT = ("If this is severe, came on suddenly or is getting worse, use the Emergency button or call {hotline} "
                     "now.")
MEDICATION_TEXT = {
    "dose": "I can't tell you a personal dose. The right dose depends on your age, weight, other illnesses and "
            "medicines. Ask your doctor, nurse or pharmacist, and follow the instructions on your prescription.",
    "prescribe": "I can't recommend or prescribe a medicine for you. A health worker needs to examine you to decide "
                 "which treatment is safe.",
    "stop_change": "Please do not stop or change a prescribed medicine without talking to your health worker first. "
                   "Some medicines are dangerous to stop suddenly. If you have side effects, contact them soon.",
}
DIAGNOSIS_TEXT = ("I can't diagnose you or confirm whether you are healthy. Below is general information; a health "
                  "worker can examine you and arrange tests.")
# Supportive words, no clinical list: that list names methods and is written for relatives, not for the person.
# To be reviewed by a mental-health professional.
SELF_HARM = re.compile(r"suicid|kill(ing)? (myself|himself|herself)|end my life|want to die|want to (live|be alive)|self.?harm|"
                       r"(harm|hurt)(ing)? myself|better off dead", re.I)
SELF_HARM_TEXT = ("I am sorry this is happening. You do not have to face it alone, and help is available. Please call {hotline} "
                  "or use the Emergency button now. Until help comes, stay with someone you trust, or ask them to stay "
                  "with you. If this is about another person, stay with them and do not leave them alone.")
EMERGENCY_REQUEST_TEXT = ("I can help you submit an emergency request: press the Emergency button - it sends your "
                          "location to an operator. If someone is in immediate danger, also call local emergency "
                          "services now. Stay with the person if it is safe.")
NOT_FOUND_TEXT = ("I don't have trusted information about that in my medical knowledge base, so I won't guess. "
                  "Please ask a health worker.")
OUT_OF_SCOPE_TEXT = ("I can only answer health and medical questions. Try asking about a symptom, a disease, a "
                     "medical word, a test, or first aid.")
LANGUAGE_NOTE = {
    "fr": "Les réponses en français ne sont pas encore disponibles dans ce mode; la réponse est en anglais.",
    # English on purpose: a Kinyarwanda version must be written and checked by a native speaker.
    "rw": "Kinyarwanda answers are not available yet, so this answer is in English.",
}
