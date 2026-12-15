# The AI assistant: how it works, how to train it, what it can't do

## Pipeline (one request)

```
question
  1. safety.assess        emergency phrases (en/fr/rw), medication & diagnosis requests, language   <- always first
  2. conversation.classify  small-talk rules -> approved intent model (if any) -> intent
       the model may ADD an emergency (probability >= 0.5); it can never remove one found in step 1
  3a. greeting / thanks / goodbye / capabilities / app_help / tech_support / operator_support
        -> short reply in the user's language (+ suggestions)                         mode = conversation
  3b. everything else -> knowledge-base search (TF-IDF) -> Claude writes a cited answer if ANTHROPIC_API_KEY is
        set, otherwise the trusted text is quoted                                      mode = llm_grounded / extractive / none
  4. recommendations.suggest  role-filtered next steps; emergency buttons pinned first
  5. response_id -> the user can rate the answer (helpful / unhelpful / unclear / suggestion used)
```

AI components and what each one is:

| Component | Type | Trained here? |
|---|---|---|
| Claude (`RAG_LLM_MODEL`, Anthropic API) | Hosted LLM used through the API | No – calling the API does not train or fine-tune it |
| Knowledge-base search | Retrieval (TF-IDF vectors) | Index rebuilt from documents |
| Intent classifier | Local supervised model (scikit-learn) | Yes – `train_intent_model` |
| Recommendation policy | Offline bandit from feedback | Yes – `train_recommendation_policy` |
| Question clusters | Unsupervised analysis (report only) | Yes – `cluster_questions` |
| Speech-to-text / text-to-speech | The phone's speech services (`speech_to_text`, `flutter_tts`) | No |

## Claude (Anthropic) generation

- Key: `ANTHROPIC_API_KEY` in `backend/.env` (loaded by `config/settings.py`; never committed, logged or returned).
  Optional: `RAG_LLM_MODEL` (default `claude-opus-5-5`, server-side refusal fallbacks on), `RAG_LLM_TIMEOUT` (60 s).
- Verify: `python manage.py check_anthropic` makes ONE real call and prints connected / the exact failure.
- Retrieved passages are sent as documents with Anthropic **citations** enabled. `llm.verify_citations` checks
  each returned `cited_text` really occurs in the passage we sent (≥ 12 characters, whitespace/case-normalised);
  failed citations and the sentences that depend on them are removed; an answer with no verified citation is
  discarded and the quoted (extractive) answer is shown. The model's own `[n]` numbers are never trusted.
- Any failure (no key, invalid key, timeout, network, rate limit, 4xx/5xx, refusal) → extractive answer; the
  emergency banner never depends on Claude.
- Usage/failures: Django admin → *LLM calls* (outcome, tokens, latency, request id, citations verified/rejected;
  no question or answer text).

## Commands (PowerShell, from `backend`)

```powershell
.\venv\Scripts\python.exe manage.py migrate                       # adds AssistantFeedback + ModelVersion
.\venv\Scripts\python.exe manage.py train_intent_model            # downloads CLINC150 once, trains, writes docs/ai/reports/intent-*.md
.\venv\Scripts\python.exe manage.py approve_model --list
.\venv\Scripts\python.exe manage.py approve_model <id> --by admin # only if the gate passed; admin only
.\venv\Scripts\python.exe manage.py approve_model --rollback intent --by admin
.\venv\Scripts\python.exe manage.py evaluate_assistant            # 36 RAG checks in 9 categories
.\venv\Scripts\python.exe manage.py cluster_questions             # docs/ai/reports/clusters-*.md
.\venv\Scripts\python.exe manage.py train_recommendation_policy   # needs >= 20 feedback events
```

Feedback is reviewed in Django admin → *Assistant feedbacks* (mark correct / incorrect / unsafe).

## Adding medical books (14 December 2026)

The assistant looks books up and quotes them; it is not a language model trained on them, so it cannot misremember.

1. Put PDF, EPUB, HTML, MD or TXT files in `backend/books_to_read/` (never committed). Only books you may reuse.
2. Once: `.\venv\Scripts\python.exe -m pip install pypdf` (only needed on your computer, not on the server).
3. `.\venv\Scripts\python.exe manage.py read_book` (add `--show` to preview the sections without saving).
4. `.\venv\Scripts\python.exe manage.py ingest_medical_docs`, try some questions, then commit `medical_rag/corpus/books/`.

Left out automatically: contents, index, references, exercises and every sentence that looks like a medicine dose.
Scanned books (pictures of pages) need OCR first. To remove a book delete its file in `corpus/books/` and ingest again.
Patient pages rank before books, except for questions about how the body works.

Included: *Anatomy & Physiology*, SEER Training Modules, US National Cancer Institute (free to reuse, credit required:
https://training.seer.cancer.gov/anatomy/). Sources are no longer shown under answers; the credit is in the side panel
and every document keeps its source in Django admin.

Open textbooks added 15 December 2026 (NCBI Bookshelf open-access files, licence CC BY 4.0, Open RN project,
Chippewa Valley Technical College): Health Alterations (168 topics), Nursing Health Promotion (305: pregnancy, newborns,
children), Nursing Fundamentals 2e (92), Mental Health and Community Concepts 2e (109), Nursing Pharmacology 2e (129),
Medical Terminology 2e (210). Adapted for patients: nursing-process headings, staff instructions, procedures,
exercises, references and every sentence with a medicine amount are removed, "client" is written "patient".
Not taken: Nursing Skills and Nursing Assistant (procedures for staff), the WHO guidelines (written for policy makers),
and textbooks whose licence does not allow reuse. Rebuild a book from the NCBI file: `books.read_bookshelf(folder)` +
`books.build_topics(...)` + `books.write(...)`. Server memory with all books: about 205 MB; answer time about 0.2 s.
On 40 new questions about these topics, 35 opened the right topic at the first try (developer's judgement).

Staying on topic: pages covering all parts of a question rank higher, weak matches give "not found", and spelling
correction keeps the first letter ("election" used to become "section"). On 44 new questions about 36 opened the right
page at the first try (judged by the developer, not a clinician); the misses were then fixed.

## Update of 13 December 2026: wider knowledge, retrained classifier

- **Knowledge:** 1,016 MedlinePlus health topics (US National Library of Medicine, public-domain summaries, file of
  12 December 2026, SHA-256 in `corpus/medlineplus.json.gz`) added to the 87 existing documents. US phone numbers are
  replaced by 912 or removed. All are still "pending clinical review". Refresh: download the topics zip from
  medlineplus.gov/xml.html, then `manage.py build_medlineplus_corpus <zip>` and `manage.py ingest_medical_docs`.
- **Understanding:** `wording.py` (everyday, French and some Kinyarwanda words -> medical terms, spelling), follow-up
  questions, two-topic comparisons, several questions in one message, and wider emergency patterns.
- **Optional with a Claude key:** `llm.search_terms` turns a question in any language into English search words.
- **Classifier `intent-20261213-134608`:** 3,885 rows, test accuracy 0.894, macro-F1 0.829, emergency recall 0.977,
  emergency precision 0.712. The gate now also limits false alarms on health questions (max 3 %). When the model is
  unsure (below 0.5) the answer is given with a short "if this is severe..." line instead of the red banner.
  It ships as a CANDIDATE: approve it in Django admin > Model versions. Until then the rules are used.

Questions answered correctly (`manage.py evaluate_patient_questions --split ...`; all written by the project team):

| set of 40 questions | before | first run after the work | now, model active |
|---|---|---|---|
| heldout | 13 | 35 | 40 |
| fresh | 17 | 29 | 40 |
| final | 11 | **31** | 37 |

Only the "first run" column is a fair estimate (about 3 in 4 new questions); the last column includes fixes made
after seeing the misses. "Correct" means the right topic, warning or refusal was shown; no clinician judged the text.

## Results measured on 28 November 2026 (local SQLite copy)

**Intent classifier, run 1 – gate FAILED, not approved:** accuracy 0.903, macro-F1 0.71, emergency recall 0.889
(missed "au secours", which the safety rules catch anyway). The cause was imbalance: the CLINC classes swamped the
project classes. **Run 2** (CLINC classes capped, synthetic project examples added), held-out test set of 231
messages: accuracy **0.879**, macro-F1 **0.841**, emergency recall **1.00**, precision **1.00** → gate passed.
Full tables and confusion matrix: `docs/ai/reports/intent-20261128-133950.md`.
These scores are **optimistic**: 336 of 1,537 rows (22 %) are template-generated, 279 are hand-written project
examples, and 922 come from CLINC150. Real, reviewed user messages are needed for a trustworthy estimate.

**End to end:** hand-written challenge set (never used in training) 29/29 correct with the model active; 21/21 in
the automated test with rules only. `evaluate_assistant`: 36/36 checks passed.

**Clustering:** 359 questions (project examples – no real questions saved yet), best k = 12 but silhouette only
0.169 and k-means/Ward agreement 0.21 → weak, unstable structure; the clusters mostly follow template wording.
Re-run when real questions exist.

**Recommendation policy:** 0 feedback events → gate not passed (correct). It needs real feedback first.

## Why a bandit and not reinforcement learning

RL needs an environment where actions change later states and where exploring is safe. The only learnable decision
here is the ORDER of helpful suggestions, and experimenting on patients is not acceptable. So: log feedback, learn
offline (Beta-Bernoulli per suggestion), freeze, gate (≥ 20 events, pinned emergency suggestions untouched), then an
administrator approves. Emergency answers are excluded from training, and feedback can never change safety rules,
escalation, or the knowledge base.

## Safety guarantees (tested)

- Emergency detection runs before everything; no model can switch it off.
- Low-confidence speech is shown to the user, not acted on (except emergency words).
- Simulated readings are labelled SIMULATED in the AI context and never used for diagnosis or dispatch.
- Suggestions only open existing screens; nothing is executed automatically; no resources are invented.
- Feedback stores labels; text only through the user's own saved history, deleted with it.
- Model files are SHA-256 checked; a changed file is ignored.

## Known limitations

- No `ANTHROPIC_API_KEY` is configured, so answers are extractive (quoted), and French/Kinyarwanda medical answers
  fall back to English with a note.
- Kinyarwanda: detection words and greeting replies need native-speaker review; no Kinyarwanda medical answers.
- The phone's speech service decides language support and accuracy; voice was not tested on a physical phone here.
- No sound recognition (see RESEARCH.md for why).
