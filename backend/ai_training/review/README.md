# Collecting real, reviewed messages for evaluation

Status on 28 November 2026: **no genuine reviewed messages exist.** The live database holds 15 saved chat messages
from a single account (development use, not collected for training). Real-world accuracy of the intent model is
therefore **not measured yet**.

## How to collect them safely

1. **Legal basis first.** Only use messages from people who agreed (e.g. terms that mention service improvement)
   or that an ethics/data-protection officer has approved. Write that basis in `consent_basis`.
2. **Copy** `real_messages_TEMPLATE.csv` to a new name such as `real_messages_2026-12.csv` in this folder.
   Filled files are git-ignored – they must never be committed or emailed unencrypted.
3. **De-identify before typing a row:** remove names, phone numbers, IDs, addresses, exact dates of birth and
   locations smaller than a district. Replace them with `<name>`, `<phone>`, `<place>`. Never paste account ids.
4. **Two people label each message independently** (`reviewer_a_intent`, `reviewer_b_intent`) using the labels
   below, without seeing each other's answer. When they disagree, a third person decides `final_intent`.
   Put reviewer **initials** only.
5. `status`: `pending` → `approved` (labels agreed and checked) or `rejected` (unusable / not de-identified).
6. Delete the example row.

Labels: `greeting`, `how_are_you`, `thanks`, `goodbye`, `capabilities`, `app_help`, `tech_support`,
`operator_support`, `emergency`, `medical_info`, `out_of_scope`.
`is_emergency` = `yes` when the writer reports or asks for urgent help *now* (asking *about* an emergency topic is
`no`). When unsure, mark `yes` and explain in `notes`.

Only `approved` rows will be used, and only as a **test set** (never for training) until there are enough
(target: at least 30 per label and 100 emergencies) to also hold some back for training.
