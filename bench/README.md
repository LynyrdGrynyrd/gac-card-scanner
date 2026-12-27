# How well does the scanner read cards?

`eval_bench.py` reads a set of card photos and compares the result with the right answers. It ends with one table. Look at
three numbers: **printed values right**, **whole cards right** and **wrong or extra values without a "Check"**. The last one
matters most: nothing tells the reviewer to look at those. A field that is empty on the card gives no points.

| Set | What it is |
|---|---|
| `tests/synth2` | 48 made-up cards the reading rules were developed on, so its score is too kind |
| `tests/unseen` | 36 made-up cards with other words. Nobody adjusts a rule to them. CI checks both sets (limits: `.github/workflows/ci.yml`, job `accuracy`) |
| `bench/real` | Your own cards, only on your computer. Git ignores the folder |

```bash
.venv/bin/python bench/eval_bench.py tests/unseen_gt.json tests/unseen --totals   # the table only
.venv/bin/python bench/eval_bench.py tests/synth2_gt.json tests/synth2 --show     # also what was wrong on each card
```

## Your own cards, with one command
1. Scan 50 to 100 cards (fronts only) into a batch named "Test cards".
2. Compare each one with the **paper card**, correct it and approve it on its own page. An error nobody noticed counts as correct.
3. Archive the batch, so it is never exported.
4. Run in the scanner's folder, with the Python the start script made:
   ```bash
   .venv/bin/python bench/score_my_cards.py          # Windows: .venv\Scripts\python.exe bench\score_my_cards.py
   ```

It finds the data of the installed app (or of this copy), changes nothing there, reads the photos again and prints totals only, so
they are safe to share. `--ai` includes the local AI, which must be running. `--batch` and `--data-dir` choose another batch or
data folder; only the cards of that batch are scored.

The photos and names it copies stay in `bench/real`, also after the app has deleted its photos. A card deleted from the app
disappears there at the next run. The script knows the cards of the installed app, of this copy and of `--data-dir`; a copy of
a card none of them has is removed, so give `--data-dir` every time if your data is somewhere else. The app itself does not
clean the folder: delete `bench/real` when you no longer need it.

## Estimate which cards would get an AI check

The scanner normally queues all eligible photos when the local helper is on. These commands simulate a
more selective approach. They leave the app and its queue unchanged.

```bash
.venv/bin/python bench/eval_bench.py tests/synth2_gt.json tests/synth2 --plan-ai --require-complete
.venv/bin/python bench/score_my_cards.py --plan-ai --batch "Test cards"
```

The first command uses fictional cards. The second uses individually reviewed fronts from your archived batch.
Neither needs the helper or makes new benchmark copies. Both print totals only.

A non-QR card would get AI if the original OCR left either name part, the email or the phone empty, or if
any of those fields needs review. The rule also includes clipped photos and errors that block the whole
card. A disputed job title alone would skip AI. Selection never sees the approved answers or the AI result.

Read the avoided calls alongside the **incorrect contacts** that would skip AI. The latter include omissions.
**Unmarked wrong or extra values** counts all fields on those skipped cards, including non-contact fields
such as the title. A skipped error tells you where the rule could miss a fix. Only a paired run can tell
you whether the AI actually fixes it.

## Find out what the local AI fixes and breaks

For an individually verified batch, start the helper on the scanner computer. Use the paired comparison instead
of two separate scores. It reads each eligible front both ways and sends the photo only to the local helper.
It keeps the readings in memory and creates no extra benchmark copies. Existing benchmark copies from the other
commands still need cleanup. The normal cleanup for removed records also runs here.

```bash
.venv/bin/python bench/score_my_cards.py --compare-ai --batch "Test cards"
```

Read **Fixed** and **Broken** together. A correct email on one card can hide a newly wrong email on another if
you look only at the total. The **Contact** row requires both name parts, all email addresses, and all phone
numbers, extensions and types together. **Whole** requires every scored field to match. In this comparison a
correctly empty field counts as a match so a newly invented value counts as broken. Also check the number of
wrong or extra values that would have appeared without a warning.

The **Selective AI simulation** reuses the same successful pairs. The benchmark still calls the helper once
per eligible front. It uses the assisted result for cards selected by the rule above and keeps the OCR result
for the rest. **Missed** counts contact fixes that full AI would have made. **Breaks avoided** counts correct
OCR contacts that full AI would have made wrong. Check both even when the total number correct stays flat.
The time on avoided calls is the sum of the measured helper calls in this run. It excludes the second OCR
pass, queue delays and staff review. Measure staff time separately before considering a workflow change.

Use the default hybrid OCR engine for this test. The tool rejects `OCR_ENGINE=ollama` because that would use
AI in both columns. QR contacts skip AI. The tool excludes missing photos and failed readings from both columns.
A partial comparison returns 1 and a run without comparable pairs returns 2. Check the skipped counts before drawing
conclusions. These scores cover machine reading only. They do not tell you whether a person had already started
editing when the AI finished or how many minutes it saved.

## View the totals in Admin → Quality

Add `--json` to either in-memory command. Save the output to a new file on the scanner computer and open
that file in **Admin → Quality**. For Windows, replace `.venv/bin/python` with `.venv\Scripts\python.exe`.

```bash
.venv/bin/python bench/score_my_cards.py --plan-ai --batch "Test cards" --json > plan.json
.venv/bin/python bench/score_my_cards.py --compare-ai --batch "Test cards" --json > comparison.json
```

Each file contains one `gac-reading-v1` summary. Keep the numeric results separate from any command errors.
The JSON contains no names, photos, identifiers, batch labels, folder paths or per-card results.

| Key | Meaning |
|---|---|
| `schema`, `mode` | `gac-reading-v1` and either `plan-ai` or `compare-ai` |
| `scored`, `printed` | Cards included in every method shown and the total number of expected, nonempty fields on those cards |
| `excluded` | Counts for `qr`, `missing` photo files, `read_failed`, `ai_failed` and `other` exclusions such as bulk approvals or deleted photos |
| `ocr`, `ai`, `selective` | Each has `right` printed fields, `whole` cards correct, `contact` matches, `unmarked` wrong or extra values, and `checked_right` correct printed fields marked for review. Only `ocr` appears in a plan. |
| `plan` | `calls` and `avoided` sum to `scored`. `incorrect_contacts_skipped` and `unmarked_skipped` count the OCR problems that the policy would leave without an AI check. |

The paired text report also includes fixes, breaks and helper time. Keep using the text command when
you need that detail. A short trial on fictional photos can check the workflow but cannot establish
real-world accuracy.

## Build a practice set and evaluate review choices

- [Generate fictional cards](card_factory.md) as transcripts, clean images and camera views. Keep each design family in its own split.
- [Train the local email and employer models](review_suggestions.md) and count useful and incorrect proposals on held-out fictional layouts. The reviewer must choose a value before the form changes.
- [Check optional Japanese and Korean OCR](../docs/LANGUAGES.md) against printed names and labels in their original script.

## Compare a clean card with camera photos

Run `.venv/bin/python bench/eval_views.py bench/real/views.json` with the OCR environment. Keep both
the photos and the answer file in a private folder. It prints aggregate counts only, with the optional AI
off. The tool makes no database entries or new photo copies. Use a JSON list with one row per underlying
card. Paths are relative to the manifest folder and must stay in it. For example

```json
[
  {
    "reference": "renders/card-01.png",
    "views": ["photos/card-01-desk.jpg", "photos/card-01-tilted.jpg"],
    "expected": {
      "name": ["Sam Woods"],
      "emails": ["sam@oak.example"],
      "phones": ["330-555-0101 ext 3"],
      "company": ["Oak Supply"],
      "title": []
    }
  }
]
```

- Use lists of printed strings for `name`, `company`, `title`, `department`, `address`, `emails`, `phones` and
  `website`. Omit an unannotated field. Use an empty list only after checking nothing was printed there.
  The example scores a guessed title as a false fill and leaves the website unscored.
- The paired benchmark compares first and last names together, combines both address slots and ignores
  phone types. It keeps phone extensions, normalizes US +1 and preserves email punctuation. It ignores
  web schemes and leading www, keeping domain punctuation and path case. Other text uses the standard
  benchmark's normalization. Use the standard benchmark for phone labels and approval checks.
- `exact` counts matching lists on labeled fields. `recovered_items` counts how many individual labeled
  values were found, including partial lists. Repeating a value cannot satisfy a different expected item.
  Where public labels omit printed values, focus on recovery. Extra readings need manual verification.
- `lost` and `gained` count exact matches that disappeared or appeared between a reference and **each**
  photo. More photos give a card more weight. Keep a card's views, reverse side and augmented versions
  together when splitting train and test sets. The tool rejects byte-identical images, missing views and
  incomplete scans. Detect near duplicates separately.
- `three_photos` compares each card's first camera photo with a vote from the first three in manifest
  order. Only the second and third returning the same nonempty list can replace the first reading.
  The reference has no vote. Shorter groups are excluded. `whole_first` and `whole_vote` require
  all supplied fields correct, including confirmed absences. Report label coverage alongside these
  totals. `broken` counts lost correct fields. `new_wrong` includes those plus changes from a wrong
  guess or blank to another error. This is an offline experiment. The scanner still uses one photo.

## Test the QR path in isolation

`.venv/bin/python bench/qr_robustness.py` creates 12 contact payloads from three fictional identities,
then renders each under ten conditions, including a deliberately clipped code. The JSON report separates
payload parsing, exact QR decoding and correct contact fields. The views are repeated observations.
This check exercises the code reader and contact parser. The full pipeline tests also cover the merge
with printed fields. No external QR targets are visited.


## Regression checks

Use `--min-contacts` on `eval_bench.py` to set a floor for correct contact details. Pair `--max-unmarked` with
`--max-checked-right` to limit both missed warnings and review work on correct values. The latter counts both
printed name parts when a name carries a single warning. A correct value can still merit review if the two
readers disagree. The thresholds in `.github/workflows/ci.yml` apply to the fixed synthetic sets only.

## Compare two workflows on the office laptop

Use two similar batches with the same mix of photos, sizes and difficult layouts. Alternate who gets AI first. Keep a separate set unseen until the comparison is final. Record the exact build, computer, helper version and settings. Use the same reviewers, a comparable workload and an independent check against the paper cards. Leave the batches archived.

1. For each workflow, record total staff minutes from starting the batch through corrections and checking the exported rows. Count each verified person once. Divide that count by total staff minutes and multiply by 60 for **verified contacts per staff-hour**. Include repeat work. Add the time of each person participating.
2. Use `score_my_cards.py --batch "Test cards"` for the original reader and add `--ai` to score the same approved photos with the running helper. The rerun measures reading time. The approval timing comes from the original review, so rerunning one batch twice cannot measure the difference in human effort.
3. Record median and p95 reading time separately from time visible on the final individual approval visit. Earlier visits, background tabs and bulk approvals do not contribute to that visit time. Include the timed count. For upload-worker timings use `eval_bench.py <gt.json> <image-folder> --reader --totals` with OCR only.
4. Compare whole cards and correct name, email and phone together, including empty fields that should be empty. Record omissions, unmarked errors and correct printed values marked for checking. Name parts share a mark. A correct value can still merit review. Count checks that staff judged unnecessary separately.
5. Record missing photos, AI reads with no answer, automatic checks skipped in the live queue and cards read from QR codes separately. Report only aggregates. Keep the answers, individual timings, paths, notes, logs and photos local.

## Rehearse a busy event with fictional data

Run the workloads separately for timings. Use a machine with Tesseract and the development dependencies. The phone exercise also needs Playwright Chromium.

```bash
.venv/bin/python bench/mem_soak.py --minutes 30 --port 0
.venv/bin/python -m pytest -q -s tests/e2e/phone_event.py
```

The memory run creates 100 synthetic pending cards in temporary storage. Record peak memory, growth after warm-up, completed requests and failures. A short or unsuccessful workload cannot pass. The phone exercise simulates interrupted transfers and restart, checks 20 photos, then deletes one contact and restores a backup in a disposable folder. Repeat on the real office network and a separate backup disk before relying on recovery. Locate and remove independent downloads too.

## How `tests/unseen` was made
`python tests/gen_synth2.py --seed 2033 --words tests/unseen_words.json --legacy-footer --output-dir <new folder>`
reproduces the original layout. Its `gt.json` is `tests/unseen_gt.json`. The original footer layout can omit a
department that the answer key lists. Keep the existing photos and answer keys unchanged. For new sets, omit
`--legacy-footer` so the renderer prints that line. Only generation without a words file needs Faker.
