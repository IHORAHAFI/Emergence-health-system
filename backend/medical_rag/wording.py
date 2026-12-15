"""How patients write -> the words used in medical documents (local, no external service).

* stem()/tokens()   one form for plurals, -ing/-ed, British/American spelling (diarrhoea = diarrhea, anaemia = anemia)
* LAY_TERMS         everyday phrases -> medical terms (search only, never shown to the patient)
* TRANSLATE         common French and Kinyarwanda health words -> English, search only. The Kinyarwanda list was not
                    written by a native speaker and must be reviewed by one; a wrong entry can only cause a poor search.
* SpellingFixer     corrects a misspelt word to the closest word in the knowledge base titles
"""
import difflib
import re

_WORD = re.compile(r"[a-zà-ÿ0-9]+")


_KEEP = {"scared": "scare"}  # would become "scar"


def stem(w):
    if w in _KEEP:
        return _KEEP[w]
    w = w.replace("ae", "e").replace("oe", "e") if len(w) > 4 else w
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "ls":
        w = w[:-1]
    return w[:-1] if len(w) > 4 and w.endswith("e") else w


# words that never identify a topic
STOP = set("""a an and are am as at be been being but by can cannot could did do does doing for from had has have having
he her hers him his how i if in into is it its just me my no nor not of on or our ours out over own she should so some
such than that the their them then there these they this those to too up very was we were what when where which while who
whom whose why will with would you your yours about after again all also always any because before between both during
each few more most now off once only other same through under until us im ive dont doesnt cant wont isnt arent didnt
please help tell know want need give got get gets getting really thing things someone somebody person people something
anything way much many lot often sometimes ever never still since ago today yesterday monday tuesday wednesday thursday
friday saturday sunday morning evening day days week weeks month months year years hour hours minute minutes time times next
start starts started begin buy brand new old big small little while long something hurting wife husband mother father son daughter sister brother friend grandma
grandpa grandfather grandmother mum mom dad method methods exist exists option options eating home usually normally
something worse better
make makes made go goes going went come comes take takes taking took use using say says said ask like let
must may might shall good bad best okay ok hi hello doctor sir madam happen happens happening work works mean means
question explain show find thank thanks
le la les un une des du de est et je il elle mon ma mes que qui quoi quel quelle quels quelles ce cet cette pour avec
dans sur ai a""".split())
# words that describe the KIND of question, not its topic
GENERIC = set("""symptom sign cause treatment treat treated treating cure cured medicine medical disease diseases
condition illness sick ill problem health healthy normal type types test tested diagnosis diagnosed prevent prevention
avoid danger dangerous serious safe safely bad feel feels feeling felt suffer suffering hurt hurts pain painful paining
child children adult patient difference risk long first aid spread contagious catch care body
symptômes symptôme traitement maladie""".split())
_STOP_STEMS = {stem(w) for w in STOP} | STOP
_GENERIC_STEMS = {stem(w) for w in GENERIC} | GENERIC


def tokens(text):
    """Stemmed words without stop words (the analyzer of both search fields)."""
    text = text.lower().replace("’", "'")
    text = re.sub(r"\b\w+n't\b", " ", text)
    text = re.sub(r"(\w)'(s|t|m|ve|re|ll|d)\b", r"\1", text)
    return [stem(w) for w in _WORD.findall(text) if w not in STOP and (len(w) > 1 or w.isdigit())]


def grams(text):
    """Words and neighbouring word pairs."""
    t = tokens(text)
    return t + [f"{a} {b}" for a, b in zip(t, t[1:])]


def topic_words(text):
    """Words that name a topic: no stop words, no 'symptoms / treatment / pain' words."""
    return [w for w in tokens(text) if w not in _STOP_STEMS and w not in _GENERIC_STEMS and len(w) > 2]


LAY_TERMS = {
    # blood pressure, heart, breathing
    "high blood pressure": "hypertension", "low blood pressure": "hypotension", "heart attack": "coronary heart attack",
    "heart beats fast": "palpitations tachycardia arrhythmia", "heart is beating fast": "palpitations tachycardia arrhythmia",
    "beats very fast": "palpitations arrhythmia", "beating very fast": "palpitations arrhythmia", "beats fast": "palpitations arrhythmia",
    "heart racing": "palpitations tachycardia arrhythmia", "pulse": "heart rate pulse", "bp": "blood pressure",
    "short of breath": "shortness of breath difficulty breathing", "can't breathe": "difficulty breathing",
    "oxygen level": "oxygen saturation SpO2", "spo2": "oxygen saturation", "wheezing": "asthma wheezing",
    "runny nose": "common cold runny nose", "blocked nose": "nasal congestion sinusitis common cold",
    "flu": "influenza", "a cold": "common cold", "cold": "common cold", "tb": "tuberculosis", "coughing": "cough",
    # digestion
    "belly": "abdominal", "tummy": "abdominal", "stomach ache": "abdominal pain", "stomach pain": "abdominal pain",
    "stomach hurts": "abdominal pain", "runny tummy": "diarrhoea", "running stomach": "diarrhoea",
    "loose stool": "diarrhoea", "loose stools": "diarrhoea", "throwing up": "vomiting nausea", "puking": "vomiting nausea",
    "poop": "bowel movement stool", "poo": "bowel movement stool", "can't poop": "constipation", "cant poop": "constipation",
    "can not poop": "constipation", "cannot poop": "constipation", "can't go to the toilet": "constipation",
    "hard stool": "constipation", "stomach burns": "heartburn indigestion", "burning stomach": "heartburn gastritis",
    "acid": "acid reflux heartburn", "piles": "hemorrhoids", "gas": "gas flatulence", "bloated": "gas bloating",
    "not hungry": "loss of appetite", "food poisoning": "foodborne illness", "yellow eyes": "jaundice",
    "yellow skin": "jaundice",
    "baby has yellow": "newborn jaundice hyperbilirubinemia", "baby is yellow": "newborn jaundice hyperbilirubinemia", "newborn is yellow": "newborn jaundice hyperbilirubinemia",
    "eating disorder": "eating disorders anorexia bulimia binge", "eating disorders": "eating disorders anorexia bulimia binge",
    # urine, sexual and women's health
    "pee": "urine urination", "peeing": "urine urination", "wee": "urine", "urinating": "urine urination",
    "burns when i pee": "urinary tract infection", "burning urine": "urinary tract infection",
    "pain when urinating": "urinary tract infection", "std": "sexually transmitted diseases",
    "sti": "sexually transmitted diseases", "period": "menstruation menstrual period", "periods": "menstruation menstrual period",
    "period pain": "menstrual cramps", "missed my period": "pregnancy menstruation absent period",
    "family planning": "birth control contraception", "contraceptive": "birth control contraception",
    "contraceptives": "birth control contraception", "morning after pill": "emergency contraception",
    "condom": "birth control safe sex", "pregnant": "pregnancy", "miscarriage": "miscarriage pregnancy loss",
    "giving birth": "childbirth", "c section": "cesarean", "breast feeding": "breastfeeding", "breast milk": "breastfeeding",
    "cannot get pregnant": "infertility", "can't get pregnant": "infertility", "erection": "erectile dysfunction",
    "white discharge": "vaginal discharge vaginitis",
    # head, senses, skin, bones
    "head hurts": "headache", "head is aching": "headache", "head ache": "headache", "dizzy": "dizziness",
    "fainted": "fainting", "passed out": "fainting", "fits": "seizure epilepsy convulsion", "shaking": "tremor",
    "throat hurts": "sore throat", "pain in my throat": "sore throat", "hurts to swallow": "sore throat",
    "toothache": "tooth disorders dental", "teeth": "tooth dental", "tooth": "tooth disorders", "gums": "gum disease", "bad breath": "bad breath",
    "ear ache": "earache ear infection ear disorders", "ear": "ear disorders ear infection",
    "can't hear": "hearing loss", "cannot hear": "hearing loss", "ringing": "tinnitus",
    "red eyes": "pinkeye conjunctivitis eye", "eyes are red": "pinkeye conjunctivitis eye", "itchy eyes": "allergy pinkeye eye",
    "blurry": "vision impairment refractive errors", "blurred vision": "vision impairment refractive errors",
    "can't see": "vision impairment blindness", "pimples": "acne", "spots on": "rash", "itchy": "itching",
    "itch": "itching", "going bald": "hair loss", "hair falling": "hair loss", "hair is falling": "hair loss",
    "bruise": "bruises", "swelling": "edema swelling", "swollen": "edema swelling", "cramps": "muscle cramps",
    "numb": "peripheral nerve disorders numbness", "tingling": "peripheral nerve disorders numbness",
    "pins and needles": "peripheral nerve disorders numbness", "twisted": "sprains strains",
    "joints hurt": "joint disorders arthritis", "joint pain": "joint disorders arthritis", "broken bone": "fractures",
    "broken arm": "fractures arm injuries", "broken leg": "fractures leg injuries", "nose bleed": "nosebleed",
    "nose is bleeding": "nosebleed", "nose bleeding": "nosebleed",
    # injuries and first aid
    "snake bit": "snake bites animal bites", "snakebite": "snake bites animal bites", "dog bit": "dog bite animal bites rabies",
    "bitten by a dog": "dog bite animal bites rabies", "mosquito": "insect bites mosquito", "stung": "insect bites stings", "a cut": "wounds injuries", "small cut": "wounds injuries", "i cut": "wounds injuries",
    "bee": "insect bites stings", "cut myself": "wounds injuries", "cut my": "wounds injuries", "burned": "burns", "burnt": "burns",
    "poison": "poisoning", "electric shock": "electrical injuries", "drowned": "drowning", "car accident": "injuries trauma",
    # blood, sugar, general
    "sugar": "diabetes glucose", "sugar disease": "diabetes", "sugar level": "blood glucose", "low blood": "anaemia",
    "tired": "fatigue tired", "no energy": "fatigue", "always weak": "fatigue weakness", "temp": "temperature",
    "fever": "fever temperature", "hot body": "fever", "malaria": "malaria plasmodium", "aids": "hiv aids",
    "chills": "fever chills", "worms": "parasitic diseases pinworms hookworm ascariasis", "worm": "parasitic diseases pinworms",
    "ebola": "hemorrhagic fevers ebola", "marburg": "hemorrhagic fevers marburg", "monkeypox": "mpox", "covid": "covid-19 coronavirus", "baby": "child infant", "kid": "child",
    "newborn": "infant newborn", "vaccines": "immunization vaccination", "vaccinated": "immunization vaccination",
    "jab": "vaccine immunization", "shot": "vaccine injection", "tumor": "tumors cancer", "lump": "lump tumors benign",
    # mind and lifestyle
    "mental": "mental health", "sad": "depression low mood", "hopeless": "depression", "worried": "anxiety",
    "stressed": "stress", "nervous": "anxiety", "panic": "anxiety panic attack", "can't sleep": "insomnia sleep disorders",
    "cannot sleep": "insomnia sleep disorders", "can not sleep": "insomnia sleep disorders", "cant sleep": "insomnia sleep disorders",
    "trouble sleeping": "insomnia sleep disorders", "snoring": "snoring sleep apnea", "lose weight": "weight control diet",
    "losing weight": "weight control diet", "gain weight": "weight gain underweight nutrition", "overweight": "obesity weight control",
    "fat": "obesity fat", "quit smoking": "quitting smoking", "stop smoking": "quitting smoking", "cigarettes": "smoking",
    "drinks too much": "alcohol use disorder", "drunk": "alcohol", "drinking water": "drinking water hydration",
    "how much water": "drinking water dehydration", "addicted": "addiction drug use", "weed": "marijuana cannabis",
    "exercise": "exercise physical fitness", "eat": "nutrition diet", "food": "nutrition diet", "foods": "nutrition diet",
    # more everyday wordings
    "burning in my chest": "heartburn reflux", "chest burning": "heartburn reflux", "smell from my mouth": "bad breath",
    "mouth smells": "bad breath", "breath smells": "bad breath", "swallowed a coin": "foreign bodies choking",
    "swallowed something": "foreign bodies choking", "rusty": "tetanus wounds injuries", "scared": "phobias anxiety", "shy": "social anxiety",
    "afraid": "phobias anxiety", "leprosy": "hansen disease mycobacterial infections",
    "burping": "gas belching indigestion", "farting": "gas flatulence", "fart": "gas flatulence", "indigestion": "indigestion",
    "blood in my stool": "gastrointestinal bleeding hemorrhoids", "blood when i wipe": "hemorrhoids gastrointestinal bleeding",
    "blood after toilet": "hemorrhoids gastrointestinal bleeding", "blood in stool": "gastrointestinal bleeding hemorrhoids",
    "blood in my urine": "urine bladder kidney bleeding", "black stool": "gastrointestinal bleeding",
    "can't hold urine": "urinary incontinence", "leak urine": "urinary incontinence", "wets the bed": "bedwetting",
    "wet the bed": "bedwetting", "skips beats": "arrhythmia palpitations", "heart jumps": "arrhythmia palpitations",
    "pounding heart": "palpitations arrhythmia", "stiff neck": "neck injuries disorders", "neck is stiff": "neck injuries disorders", "neck pain": "neck injuries disorders",
    "sore shoulder": "shoulder injuries disorders", "waist pain": "back pain", "lower back": "back pain",
    "heel pain": "heel injuries disorders", "leg pain": "leg injuries disorders", "hand pain": "hand injuries disorders",
    "tennis elbow": "elbow injuries", "hip pain": "hip injuries disorders", "chest infection": "pneumonia bronchitis",
    "phlegm": "cough bronchitis", "mucus": "cough bronchitis sinusitis", "lost my voice": "voice disorders laryngitis",
    "hoarse": "voice disorders laryngitis", "can't smell": "taste smell disorders", "can't taste": "taste smell disorders",
    "white patches": "yeast infections mouth disorders", "thrush": "yeast infections candidiasis", "mouth sore": "mouth disorders canker sores",
    "cold sore": "cold sores herpes", "stye": "eyelid disorders", "something in my eye": "eye injuries", "in my eye": "eye injuries",
    "watery eyes": "tears eye allergy", "ringworm": "tinea infections", "athlete's foot": "athletes foot", "boil": "boils abscess",
    "pus": "abscess infection", "skin spots": "rash skin conditions", "dry skin": "skin conditions eczema",
    "dark spots": "skin pigmentation disorders", "sweating": "sweat", "night sweats": "sweat tuberculosis",
    "hears voices": "schizophrenia psychotic disorders", "hearing voices": "schizophrenia psychotic disorders",
    "seeing things": "psychotic disorders", "mood swings": "mood disorders bipolar", "angry": "anger stress",
    "lonely": "depression mental health", "grieving": "bereavement", "forgets": "memory dementia", "forgetting": "memory dementia",
    "can't concentrate": "attention deficit stress", "not talking": "speech language problems children",
    "does not talk": "speech language problems children", "not walking": "toddler development", "hyperactive": "attention deficit hyperactivity",
    "does not eat": "child nutrition appetite", "won't eat": "child nutrition appetite", "not gaining weight": "child nutrition growth",
    "nappy rash": "diaper rash", "colic": "common infant newborn problems", "crying baby": "common infant newborn problems",
    "antenatal": "prenatal care pregnancy", "anc": "prenatal care pregnancy", "morning sickness": "morning sickness pregnancy",
    "labour": "childbirth", "labor": "childbirth", "menses": "menstruation menstrual period", "ovulation": "ovulation fertility",
    "womb": "uterus uterine", "fibroids": "uterine fibroids", "breast lump": "breast diseases", "lump in my breast": "breast diseases", "lumps in my breast": "breast diseases", "low sperm": "male infertility",
    "gonorrhea": "gonorrhea", "gono": "gonorrhea", "bilharzia": "schistosomiasis parasitic diseases", "jiggers": "parasitic diseases skin",
    "lice": "head lice body lice", "bed bugs": "bedbugs", "scabies": "scabies", "kwashiorkor": "malnutrition",
    "malnourished": "malnutrition", "vitamins": "vitamins", "salt": "sodium", "sweets": "dietary sugars carbohydrates",
    "fasting": "nutrition diet", "cholesterol": "cholesterol", "bp high": "hypertension", "kidney failure": "kidney failure dialysis",
    "scan": "diagnostic imaging ultrasound", "x ray": "x-rays", "operation": "surgery", "blood group": "blood typing transfusion",
    "jet lag": "jet lag", "hangover": "alcohol", "sunburn": "sunburn sun exposure", "heat stroke": "heat illness",
    "cramp": "muscle cramps", "dog bite": "animal bites rabies", "cat scratch": "animal bites", "sting": "insect bites stings",
    "nail": "nail diseases", "splinter": "wounds injuries", "concussion": "concussion head injuries", "hit my head": "concussion head injuries",
    "back of my head": "headache", "asthmatic": "asthma", "asma": "asthma", "epileptic": "epilepsy", "diabetic": "diabetes", "depressed": "depression",
    # medicines
    "paracetamol": "pain relievers acetaminophen analgesic medicine", "panadol": "pain relievers acetaminophen analgesic medicine",
    "ibuprofen": "pain relievers anti-inflammatory", "painkiller": "pain relievers analgesic",
    "painkillers": "pain relievers analgesic", "pills": "medicine", "tablets": "medicine", "side effect": "side effects",
    # unresponsive
    "not breathing": "unresponsive not breathing cpr cardiac arrest", "unconscious": "unresponsive unconscious",
    "collapsed": "unresponsive collapse", "choking": "choking airway",
}

# Questions whose own words point to the wrong page ("why do I feel cold" is not about the common cold).
REPHRASE = [(re.compile(p, re.I), r) for p, r in (
    (r".*\b(sleep|rest) (better|well|more)\b.*|.*\bgood (night|sleep)\b.*", "healthy sleep how to sleep better"),
    (r".*\bwhy\b.*\bneed\b.*\bsleep.*", "healthy sleep why is sleep important"),
    (r".*\b(losing|lose|lost) weight (without|for no reason).*", "body weight unexplained weight loss"),
    (r".*\b(how (much|many hours)|hours)\b.*\bsleep.*", "healthy sleep how much sleep do I need"),
    (r".*\b(know|tell|sure|signs?|check|find out)\b.*\b(if|that|whether|of)?\b.*\b(i am|i'm|im|being) pregnant.*", "signs of pregnancy"),
    (r".*\blips?\b.*\b(crack|dry|peel)\w*.*|.*\b(crack|dry|peel)\w*\b.*\blips?\b.*", "dry lips mouth disorders"),
    (r".*\b(exercise|sport|gym|work out)\b.*\b(pregnant|pregnancy)\b.*", "pregnancy physical activity active"),
    (r"\b(feel(ing)?|am|i'm|always|so|get(ting)?) (so |very |too |always )?cold\b(?! sore)", "chills low body temperature"),
)]


def rephrase(question):
    for pattern, better in REPHRASE:
        question = pattern.sub(better, question)
    return question


TRANSLATE = {
    # French
    "paludisme": "malaria", "fièvre": "fever", "douleur": "pain", "douleur thoracique": "chest pain",
    "poitrine": "chest", "tension": "blood pressure", "tension artérielle": "blood pressure", "diabète": "diabetes",
    "toux": "cough", "tousse": "cough", "tousser": "cough", "nez": "nose", "genou": "knee pain", "maux de tête": "headache", "mal à la tête": "headache", "mal de tête": "headache",
    "diarrhée": "diarrhoea", "ventre": "abdominal", "mal au ventre": "abdominal pain", "mal à la gorge": "sore throat",
    "gorge": "throat", "grossesse": "pregnancy", "enceinte": "pregnancy", "règles": "menstruation", "enfant": "child",
    "bébé": "infant", "vaccin": "vaccine immunization", "vaccins": "vaccine immunization", "brûlure": "burns",
    "sang": "blood", "coeur": "heart", "cœur": "heart", "rein": "kidney", "reins": "kidney", "foie": "liver",
    "peau": "skin", "dos": "back pain", "dent": "tooth", "dents": "tooth", "oeil": "eye", "yeux": "eye",
    "grippe": "influenza", "rhume": "common cold", "tuberculose": "tuberculosis", "sida": "hiv aids", "vih": "hiv aids",
    "cancer": "cancer", "anémie": "anaemia", "asthme": "asthma", "fatigue": "fatigue", "vomissements": "vomiting",
    "constipation": "constipation", "sommeil": "sleep", "dormir": "insomnia sleep", "vertiges": "dizziness",
    "accident vasculaire cérébral": "stroke", "épilepsie": "epilepsy", "allergie": "allergy", "rougeole": "measles",
    # Kinyarwanda (native-speaker review needed)
    "umuriro": "fever", "malariya": "malaria", "inkorora": "cough", "igituntu": "tuberculosis", "umutwe": "headache",
    "impiswi": "diarrhoea", "kuruka": "vomiting", "diyabete": "diabetes", "umuvuduko w'amaraso": "hypertension blood pressure",
    "amaraso": "blood", "umutima": "heart", "mu nda": "abdominal pain", "utwite": "pregnancy", "gutwita": "pregnancy",
    "umwana": "child", "umuti": "medicine", "inkingo": "vaccine immunization", "urukingo": "vaccine immunization",
    "kanseri": "cancer", "virusi itera sida": "hiv aids", "umugongo": "back pain", "amenyo": "tooth", "amaso": "eye",
    "ibicurane": "common cold influenza", "inzoka": "parasitic diseases pinworms", "umunaniro": "fatigue",
}


def _plain(text):
    """Every word stemmed, stop words kept, "can't / cannot / can not" written one way: " my tooth hurt " """
    t = re.sub(r"\bcan ?not\b|\bcan't\b", "cant", text.lower().replace("’", "'"))
    t = re.sub(r"(\w)'(s|m|re|ve|ll|d)\b", r"\1", t)
    return " " + " ".join(stem(w) for w in _WORD.findall(t)) + " "


_PHRASES = {}  # id(table) -> [(plain phrase, original phrase, medical terms)], longest first


def _table(table):
    if id(table) not in _PHRASES:
        _PHRASES[id(table)] = sorted({_plain(k): (_plain(k), k, v) for k, v in table.items()}.values(),
                                     key=lambda t: -len(t[0]))
    return _PHRASES[id(table)]


def _lookup(table, q):
    q = _plain(q)
    return [v for p, _, v in _table(table) if p in q]


def lay_expand(question):
    """The question plus medical terms for its everyday (and French / Kinyarwanda) words."""
    q = question
    extra = _lookup(LAY_TERMS, q) + _lookup(TRANSLATE, q)
    return question + (" " + " ".join(extra) if extra else "")


def foreign(question):
    return bool(_lookup(TRANSLATE, question))


def phrases(question):
    """(groups, rest): for every known everyday phrase the set of words that may answer it, and the other topic words."""
    groups, left = [], _plain(question)
    for p, k, v in sorted(_table(LAY_TERMS) + _table(TRANSLATE), key=lambda t: -len(t[0])):
        if p in left:
            left = left.replace(p, "  ")
            groups.append(set(topic_words(v) or tokens(v)) | set(topic_words(k)))
    return [g for g in groups if g], topic_words(left)


class SpellingFixer:
    """'diabtes' -> 'diabetes'. Only words the knowledge base has never seen are touched, and only when one title
    word is clearly close."""

    def __init__(self, title_words, all_stems):
        self.words = sorted(w for w in title_words if len(w) >= 5)
        self.stems = all_stems

    def fix(self, question):
        def one(m):
            w = m.group(0)
            if len(w) < 5 or w in STOP or stem(w) in self.stems or w in TRANSLATE or w in LAY_TERMS:
                return w
            # a typing mistake almost never changes the first letter: "election" is not "section"
            close = [c for c in difflib.get_close_matches(w, self.words, n=3, cutoff=0.8) if c[0] == w[0]]
            return close[0] if close else w
        return _WORD.sub(one, question.lower())
