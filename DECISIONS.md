# Decisions ledger (append-only)

One dated entry per decision; never edit an old entry, add a new one that supersedes it.

## 2026-11-20: The AI reads every card in full and its reading fills the review form

**Decision (owner):** "The model reads every card in full and its reading fills the review form. Fields where rules and model disagree get a Check flag. A person still approves each card."

**Why (measured on 36 real cards, 360 fields; the cards are not in the repo):**
- rules only: 274 of 360 fields right;
- the AI check as it was (asks only about doubted fields, shows suggestions): 293 if every suggestion is accepted;
- the same model reading the whole card, merged the way `pipeline.scan(photo, vlm_result=answer)` merges it: 331, with 15 wrong fields carrying no warning;
- the full read pushed through the old `_ai_run` merge instead: 321 (it merged into already post-fixed fields and skipped the steps `pipeline.scan` runs after a merge).

The office laptop needs about 3 minutes per card for a read, so a reviewer reaching a card before the AI does is the normal case. Implementation: `HANDOFF.md`, "AI double-check".

**Also decided (same day):** `AI_MAX_WAIT` default raised from 30 minutes to 4 hours (14400 s): a 38-card stack needs about 1 h 45 min of reading, so 30 minutes skipped most of it. A skipped card keeps its scanned values.

## 2026-11-20 (later): Simplify: no per-field Keep/Undo for AI-filled cards

**Decision (owner):** "Simplify, then merge. Remove the per-field Keep/Undo buttons for AI-filled cards. The AI fills the form, AI-set fields stay marked Check and show the earlier value as plain text; to change one you just edit it. No further review rounds." The project is an experiment: simplicity and low upkeep first.

**Why:** three review rounds (two model families each) did not approve the Keep/Undo design; almost every finding was an edge case of the per-field choice machinery (stale screens, unsaved typing, turned-down values, name parts). Removing the machinery removes the cases.

**What stays:** every-card queueing, the full read without hints, the apply guards (`ui._ai_blocker`, checked again under the lock), the second OCR through `pipeline.scan(vlm_result=...)`, the full before/after record in History, source `ai` with the Check flag until a person edits the field (or the card is decided), the suggestion flow of 04bf6ef for cards a person touched first, the draft mirror with its retry, reason codes for a reading that was not applied, `AI_MAX_WAIT` 4 hours.

**Known limits:** a card that came with a back photo is not auto-filled (its history holds `back_added`), it gets suggestions; a filled value is changed by editing it, and the earlier value stays in the card's History; editing one name part leaves the "name" flag while the other part is still the AI's.

## 2026-12-25: Answers to the questions of the December review

**Decisions (owner),** all built in the version after 0.4.15:
- **Where it runs:** one computer plus the phones and computers of the office network. Hosting it on the internet is left out.
- **Several cards on one photo:** split it where that works, what is left over becomes an extra card, and a doubtful card gets a message and stays out of "Approve selected".
- **MC Trade:** only new people for now. Updates of existing contacts stay off until the import of two test rows has worked.
- **A look-alike in MC Trade:** a person may press "Add as new"; the row then carries a Check line.
- **A card that names nobody** gets a tick, "business only". It stays in the scanner and the CSV, and is left out of the MC Trade files and listed there.
- **Approving many cards at once** says how many carry a Check, offers to approve the others, and still allows all.
- **A forgotten admin password** can be reset by anyone who sits at the scanner computer. The audit log says so.
- **AI helper:** a computer with less than 12 GB of memory gets a warning, and the admin may go on.
- **Phones** stay connected while photos arrive, for up to 4 hours.
- **Backups** run out within 30 days (only the newest one with cards always stays), and a restore does not bring back a person who was deleted on request. The app does not encrypt them: the privacy note and SECURITY.md point to BitLocker and FileVault.

## 2026-12-26: The check for a new version stays on

**Decision (owner):** the scanner goes on asking GitHub for a newer version when it starts and once a day, unless an admin turns it off. The privacy note and the privacy page in the app say so.

**Why:** with the check off by default, security updates are easily missed. It sends no card data and never installs anything.

**Accuracy figures** are kept in one place since this day: README.md, "Results".

## 2026-11-20: Stay on the text reader PP-OCRv4 (written down on 2026-12-26)

**Decision (owner):** no switch to PP-OCRv6. The trial (`OCR_MODEL=v6`, docs/DEVELOPING.md) stays for anyone who wants to measure again.

**Why (the same 36 real cards, rules only):** PP-OCRv6 small read 276 of 360 fields right, against 274: 11 fields fixed, 9 broken. Wrong fields without a warning went up from 34 to 36. Most misses on real cards come from the rules, not from the text reader, so the switch is not worth its upkeep. Source: [PR #10](https://github.com/LynyrdGrynyrd/gac-card-scanner/pull/10).
