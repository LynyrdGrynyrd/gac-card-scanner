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

## How `tests/unseen` was made
`python tests/gen_synth2.py --seed 2033 --words tests/unseen_words.json --output-dir <new folder>` (needs `faker`, see
`CLAUDE.md`); its `gt.json` is `tests/unseen_gt.json`.
