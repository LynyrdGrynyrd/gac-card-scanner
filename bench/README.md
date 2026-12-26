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
`python tests/gen_synth2.py --seed 2033 --words tests/unseen_words.json --output-dir <new folder>` (needs `faker`, see
`CLAUDE.md`); its `gt.json` is `tests/unseen_gt.json`.
