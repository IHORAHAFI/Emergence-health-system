"""More hand-written examples in the way patients really type: short, informal, misspelt, worried.

Same limits as project_intents.py: written by the project team, not real messages. The questions in
medical_rag/patient_questions.py are for measuring only; datasets.build() removes any that appear here.
"""

EMERGENCY = """my dad is on the floor and not answering
he stopped breathing please hurry
she cant breath her lips are blue
i think my mother is having a stroke
my husband has bad chest pain and is sweating
pain in my chest going down my left arm
my chest feels very tight and i am sweating
the baby turned blue
my child swallowed a battery
my little girl drank kerosene
he took all his tablets at once
she tried to kill herself
i dont want to live anymore
i am going to hurt myself
there is blood everywhere
the cut is deep and blood keeps coming
he was stabbed in the stomach
my brother was hit by a motorbike
we had a crash on the road people are hurt
someone is trapped in the car
he fell from a ladder and cannot move
he hit his head and is vomiting and sleepy
my friend is having a fit
she is shaking and does not respond
he fell into the river and is not waking
my son is choking on food
something is stuck in her throat she cannot talk
his face and tongue are swelling after a bee sting
i ate peanuts and my throat is closing
my wife is in labour and the baby is coming
my waters broke and there is a lot of blood
i am pregnant and i have strong pain and bleeding
she was bitten by a snake
he touched an electric wire and fell down
big burn on my childs face from boiling water
our house is on fire and someone is burned
my grandmother suddenly cannot speak
one side of his body is weak
i suddenly cannot see and my head hurts terribly
my asthma is very bad and the inhaler is not helping
his sugar is very low and he is not waking up
he is confused and very hot and his neck is stiff
i am vomiting blood
my newborn is very hot and not feeding and very weak
send somebody quickly
we need help right now
please come fast
can you send help to my house
i need a doctor now it is serious
he is dying
she is dying please help
venez vite mon père est tombé
mon bébé ne respire pas
elle a perdu connaissance
il saigne beaucoup
ma femme est enceinte et elle saigne
il a avalé du poison
envoyez une ambulance s'il vous plaît
mon mari fait une crise cardiaque
ndatabaza
mutabare vuba
nkeneye ambulance
nkeneye ubufasha bwihuse""".splitlines()

MEDICAL = """my head is paining
my whole body is aching
i have pain in my lower belly
i feel like vomiting every morning
my skin is itching at night
there is a rash on my arm
i have small pimples on my back
my feet are swollen
my joints are stiff in the morning
i have a swelling on my neck
i have had a headache for three days
my nose is blocked
my mouth is dry
i have sores in my mouth
i feel weak after work
i feel hot and cold
i have no appetite
i lost weight without trying
my heart beats fast sometimes
i get dizzy when i stand up
i pass urine many times at night
my urine is dark yellow
i have white discharge
my period is late
can i get pregnant while breastfeeding
is it safe to have sex during pregnancy
how long does pregnancy last
when will my baby start walking
my baby cries all night
my baby is not gaining weight
which food is good for a baby of six months
my child has worms
my child does not want to eat
my son wets the bed
are vaccines safe
does the malaria vaccine work
what food should i avoid with diabetes
what can i eat to get more blood
is salt bad for blood pressure
how many hours should i sleep
how can i have more energy
is coffee bad for the heart
how can i stop drinking alcohol
i feel nervous all the time
i am always worried
i feel lonely and cry a lot
how do i deal with grief
is hiv curable
can i get hiv from kissing
how is hepatitis b spread
can tb come back
is typhoid serious
what does a blood test show
what is an x ray
what is an ultrasound for
why do i need an mri
what does positive mean on my test
my blood pressure is 150 over 95
my oxygen is 94 is that ok
my pulse is 110
is 39 degrees a high fever
what is the normal sugar level
my sugar is 180 after eating
how do i clean a wound
how do i treat a small burn
what should i do for a sprained wrist
what should be in a first aid kit
how do i help someone with a fever
what are the side effects of antibiotics
can i drink alcohol with antibiotics
should i finish my antibiotics
i forgot to take my tablet
is it okay to take two painkillers together
what is amoxicillin used for
my medicine makes me sleepy
my uncle had a stroke last year what can he eat
what are the signs of a heart attack
how can i avoid a stroke
what is first aid for choking
what causes seizures
my father has diabetes what should he eat
my mother has high blood pressure
does cancer run in families
can men get breast cancer
how do i check my breasts
what is cervical cancer screening
how do i use a condom
what is a urinary infection
my gums bleed when i brush
how do i stop bad breath
my ears are ringing
i cannot smell anything
why do my eyes water
do i need glasses
my nails are yellow
why is my skin dry
how do i remove a wart
what is the treatment
how is it treated
what are the symptoms
is it dangerous
can it be cured
how can i prevent it
is it contagious
how long does it last
what should i eat
when should i see a doctor
which doctor should i see
j'ai mal à la gorge
j'ai mal au dos
mon enfant a de la fièvre
comment éviter le paludisme
quels aliments pour l'anémie
est-ce que le diabète est grave
je suis fatigué tout le temps
je n'arrive pas à dormir
mfite umutwe
ndwaye inkorora
umwana wanjye afite umuriro
ni gute nakwirinda malariya
diyabete ni iki""".splitlines()

APP_HELP = """where do i press to call the ambulance
how do i see where the ambulance is
how can i check my old results
how do i change my phone number
how do i add my blood group
where is my medical id
how do i share my location
how do i see my messages from the operator
how do i log out
how do i change the language
can my family see my emergency
where can i see the hospitals near me
how do i upload my photo
how do i read about diseases here
what does the emergency button do
how do i create an account
comment changer mon mot de passe
comment suivre l'ambulance""".splitlines()

TECH_SUPPORT = """the app is very slow
the button does nothing
it keeps loading
i did not receive the code
my password is not accepted
the map is blank
my location is wrong
the page does not open
it says server error
i cannot send my request in the app
my result does not appear
the sound is not working
l'application ne s'ouvre pas
la page est blanche""".splitlines()

CAPABILITIES = """what do you know
what can i ask you about
are you real
are you an ai
who built you
are you a nurse
can you understand french
do you speak kinyarwanda
do you keep my questions
is this chat private
can you replace a doctor""".splitlines()

THANKS = """thank you doctor
thanks that helped me
ok thanks
thank you for explaining
you helped me a lot
very helpful thank you
ok i understand thank you
merci docteur
murakoze cyane muganga""".splitlines()

GREETING = """hello doctor
hi can we talk
hello i have a question
good morning doctor
hey are you there
bonjour docteur
muraho muganga
mwaramutse neza""".splitlines()

OUT_OF_SCOPE = """how do i repair my motorbike
which laptop is the best
how much is a plane ticket to dubai
who is the richest man in the world
who won the election
help me with my math homework
write an essay about history
how do i plant beans
how do i bake bread
what is the exchange rate today
how do i open a bank account
how can i earn money online
which team will win tonight
tell me a story
sing me a song
what is the best phone
how do i fix my television
how do i learn programming
what is the population of kenya
how do i register a company
find me a job
where can i buy shoes
what movie should i watch
how do i get a passport
what is artificial intelligence
quel temps fait-il
qui a gagné le match
donne moi une recette de gâteau""".splitlines()

LABELLED = (("emergency", EMERGENCY), ("medical_info", MEDICAL), ("app_help", APP_HELP), ("tech_support", TECH_SUPPORT),
            ("capabilities", CAPABILITIES), ("thanks", THANKS), ("greeting", GREETING), ("out_of_scope", OUT_OF_SCOPE))


def topic_questions(seed=13, limit=700):
    """Real section questions and topic names from the MedlinePlus summaries ("What causes gout?", "back pain")."""
    import random

    from medical_rag import medlineplus
    rng = random.Random(seed)
    docs = medlineplus.load()
    heads = sorted({line[3:].strip().lower() for d in docs for line in d["content"].split("\n")
                    if line.startswith("## ") and line.endswith("?")})
    frames = ["{t}", "i have {t}", "what is {t}", "tell me about {t}", "my friend has {t}", "help with {t}",
              "is {t} serious", "what to do for {t}"]
    names = sorted({d["title"].lower() for d in docs})
    rows = [(h, "medical_info", "medlineplus:headings") for h in rng.sample(heads, min(limit, len(heads)))]
    return rows + [(rng.choice(frames).format(t=n), "medical_info", "medlineplus:titles")
                   for n in rng.sample(names, min(limit // 2, len(names)))]


EVENTS = """is not breathing|is not waking up|is not responding|fainted and did not wake|collapsed suddenly
is bleeding heavily|has lost a lot of blood|was stabbed|was shot|was beaten badly|cut an artery
was hit by a car|had a motorbike accident|fell from the roof|fell down the stairs and cannot move|broke a leg and the bone is out
cannot breathe well|is gasping for air|is choking|has blue lips|has a swollen tongue and cannot breathe
has very strong chest pain|is having a heart attack|is having a stroke|cannot speak suddenly|cannot move one side
is having a seizure|will not stop shaking|is very confused suddenly|has a stiff neck and high fever
drank poison|swallowed pills|took an overdose|drank pesticide|ate something poisonous
was burned badly|was electrocuted|nearly drowned|was bitten by a snake
is vomiting blood|is coughing blood|wants to die|tried suicide|is giving birth now|is bleeding and pregnant"""
PEOPLE = ("my mother|my father|my son|my daughter|my baby|my wife|my husband|my brother|my sister|my friend|my neighbour|"
          "a man here|a woman on the street|an old man|a child at school|someone|he|she").split("|")
CALLS = ("{w} {e}", "{w} {e} please help", "help {w} {e}", "{w} {e} what should i do", "come quickly {w} {e}",
         "urgent {w} {e}", "{w} {e} right now")
# looks like an emergency, but is a question about the past or in general -> search, not an alarm
CALM = ("what does it mean when someone {e}", "what is the first aid when a person {e}", "why would somebody say he {e}",
        "what happens in the body when a person {e}")


def emergency_reports(seed=13, per_event=3):
    """Template-made reports: who x what happened. They widen the wording; they are not real messages."""
    import random
    rng = random.Random(seed)
    events = [e.strip() for line in EVENTS.split("\n") for e in line.split("|") if e.strip()]
    rows = []
    for e in events:
        for call in rng.sample(CALLS, per_event):
            rows.append((call.format(w=rng.choice(PEOPLE), e=e), "emergency", "synthetic:reports"))
        rows.append((rng.choice(CALM).format(e=e), "medical_info", "synthetic:calm"))
    return rows


COMPLAINTS = """a headache|a sore throat|a cough|a runny nose|a blocked nose|a mild fever|back pain|knee pain|neck pain
shoulder pain|pain in the foot|a toothache|an itchy rash|dry skin|a pimple|red eyes|watery eyes|an earache|stomach pain
a bloated stomach|gas|constipation|loose stool|heartburn|nausea|no appetite|period cramps|an irregular period|a small cut
a small bruise|a swollen ankle|sore muscles|stiff fingers|a cold|the flu|an allergy|trouble sleeping|stress|bad dreams
low energy|dizziness sometimes|itching at night|hair loss|a wart|a mouth sore|bleeding gums|a hoarse voice|hiccups
burning when passing urine|frequent urination|hot flashes|sweating at night|weak nails|a lump under the skin|worms""".replace("\n", "|").split("|")
CALM_CALLS = ("{w} {h} {c}", "{w} {h} {c} since yesterday", "{w} {h} {c} for two weeks", "{w} {h} {c} what can i do",
              "{w} {h} {c} sometimes", "{w} always {h} {c}", "{w} {h} {c} and feel tired", "why do {w} get {c}",
              "what helps with {c}", "{c} for three days", "{w} {h} {c} these days", "doctor {w} {h} {c}")
STATES = """i am tired|i feel tired after work|i feel weak|i feel sick|i feel hot|i feel cold|i feel dizzy|i am sweating a lot
my head hurts|my back hurts|my leg hurts|my foot hurts when i walk|my arm hurts after work|my neck is stiff from sleeping
my eyes hurt from the computer|my stomach hurts after food|my belly feels full|my skin burns in the sun|my tooth hurts
my ears hurt in the cold|my hands are dry|my feet smell|my nose runs|my lips are dry|my muscles ache|my joints ache
my baby is coughing|my baby has a runny nose|my baby has a rash|my child has loose stool|my child is not eating well
my son has a sore throat|my daughter has itchy skin|my mother has knee pain|my father has back pain|my wife has cramps
i want to know my blood pressure|i want to check my sugar|i want to eat healthy|i want to become pregnant
i am worried about my weight|i am worried about my health|i am afraid of injections|my friend snores
my mother had a stroke years ago|my father had a heart attack in 2019|i had malaria last month|i had surgery last year
my son does not speak yet|my baby is not crawling yet|my daughter is shy and quiet|my son is always moving
my brother talks to himself|my sister does not sleep well|my father forgets things|i cannot focus at school
i feel empty inside|i have no motivation|i am sad since my father died|i cannot relax|my hands are tingling
my fingers are numb in the morning|i cannot lift heavy things|i cannot stop sneezing|i cannot eat spicy food
i cannot get pregnant|i cannot hold my urine|my baby does not sleep|my period is painful|my periods are heavy
je tousse|j'ai le nez qui coule|j'ai mal à la dent|j'ai mal au genou|mon bébé tousse|j'ai un bouton
mfite ibicurane|ndwaye umugongo|ndwaye amenyo|umwana arakorora""".replace("\n", "|").split("|")


def calm_complaints(seed=13, per_complaint=4):
    """Ordinary complaints in the first person: health questions, not emergencies. Without them the classifier
    learns that "my <relative> ..." always means an emergency."""
    import random
    rng = random.Random(seed)
    rows = [(s, "medical_info", "patient-wording") for s in STATES]
    for c in COMPLAINTS:
        for call in rng.sample(CALM_CALLS, per_complaint):
            w = rng.choice(["i", "i", "i", "my child", "my mother", "my husband", "my wife", "my friend", "my baby"])
            rows.append((call.format(w=w, h="have" if w == "i" else "has", c=c), "medical_info", "synthetic:calm"))
    return rows


def examples():
    return ([(t, label, "patient-wording") for label, items in LABELLED for t in items] + topic_questions()
            + emergency_reports() + calm_complaints())
