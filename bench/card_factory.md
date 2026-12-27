# A reproducible, fictional card corpus

Use the cheap transcripts for fitting and the paired photos for measuring OCR. Keep the same card and its alternate reads together. Everything runs offline. Generate into a **new directory outside the checkout**. The generator refuses existing destinations.

## Exercise the full scanner

From the repository root, with the scanner's locked Python dependencies and Tesseract installed, run

```sh
.venv/bin/python bench/card_factory.py ../camera-study --count 12 --split test --seed 23051 --views 3
.venv/bin/python bench/eval_views.py ../camera-study/views.json
```

This creates 12 lossless references and 36 simulated camera JPEGs. The camera projects a flat card onto a textured background. Each pose has a new angle, scale, focus, sensor noise and compression level. Every three views include ambient light, side shadow and glare in rotating order. All four corners stay visible. The images share printed content exactly. The benchmark reports labeled field matches, losses and gains relative to each reference, false fills for absent fields and a three-photo comparison. See [paired scoring](README.md#compare-a-clean-card-with-camera-photos).

The `--language` options are `en`, `es`, `fr`, `ja` and `ko`. Spanish and French examples vary titles, department names and taglines. Japanese and Korean examples also use family-first names and native company suffixes. Businesses, phone conventions and web addresses remain partly US-style. Use these as mixed-script checks. Latin rendering falls back to Pillow's embedded font when system fonts are unavailable. For Japanese or Korean install Noto Sans CJK or a supported system font. The generator stops if it cannot find one, so it never silently substitutes Latin names. No fonts are needed in transcript mode.

## Generate data for fitting

```sh
python3 bench/card_factory.py ../fictional-train --count 12000 --seed 2027 --split train --transcripts-only
python3 bench/card_factory.py ../fictional-validation --count 3000 --seed 2027 --split validation --transcripts-only
python3 bench/card_factory.py ../fictional-test --count 3000 --seed 2027 --split test --transcripts-only
```

To stream without creating files, import `iter_cards(count=12000, seed=2027, split="train", language="en")` from `bench.card_factory`. It needs only the Python standard library.

- **Split before fitting.** Training has six layout families, validation three, test three. Surnames, brand roots and telephone area codes are separate across splits. Names and employers can recur within a split. Changing only the seed does not create an independent test. Use validation for selecting thresholds and reserve the test families for the final comparison.
- **Read the labels.** Each record in `records.jsonl` has an ID, language, split, layout family, `expected`, `printed` and `lines`. Expected values are complete lists. An empty list confirms absence. No street addresses are printed, so this corpus can check invented addresses only. The name combines first and last in printed order. One employer can occupy two adjacent lines. A slogan is a distractor and never an expected contact field.
- **Keep answers out of the input.** Use only `lines` as simulated OCR. The `printed` entries are clean, tagged labels. Their boxes are allotted line slots as fractions of reference width and height in x, y, width, height order. Each email has three simulated readings. Some lose the @ sign or a dot, switch similar characters, or misread a domain. The first reading can be wrong, and sometimes none is correct. The other lines use clean text. No scanner is involved in generating these transcripts.
- **Compare on actual scans.** For rendered runs, `photos` includes filenames, dimensions, JPEG quality, lighting and projected card corners in pixels, clockwise from the projected upper left. Use real scanner output on the images to measure the gap between transcript experiments and recognition. The manifest uses only printed labels. A `summary.json` records the completed invocation. Keep the generator revision, font files and local OCR and imaging library versions fixed for pixel comparisons.

These names and contacts are invented. The printed domains use example.com subdomains and the phones use the fictional 555-01xx range. Never contact generated addresses or OCR alternatives. Synthetic success cannot establish the safety or expected accuracy of automatic approval on real cards.
