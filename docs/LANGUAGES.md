# Japanese and Korean readings

Use **Check another reading** on a pending card with its original front photo. Pick **Japanese on this photo** or **Korean on this photo**, then **Check original**. Review individual differences next to their crops. Taking a suggestion changes the form. Check the whole card before saving or approving it.

The extra pass can propose a family and given name, company, role, department and address. It recognizes common native labels and corporate designations. A separated Latin brand above a corporate suffix needs support from a printed domain. Two different readings for the same field cause the reader to withhold that field. The scanner continues to read Latin contact details and QR codes through the ordinary pipeline.

Use upright, sharply focused horizontal text. Verify both names together. The reader expects family name first and needs a visible boundary before the given name. It can miss or misclassify unspaced names, vertical text, alternative scripts, transliterations, multiple people and mixed-language lines. It does no translation. A plausible name can still be wrong by one character. Keep a human reviewer who reads the language in the loop.

## Optional installation

The default package and the ordinary English scan are unchanged. Only the separate installation command uses the network. The scanner runs Tesseract locally when asked and never downloads models during a scan.

If the scanner's Tesseract already reports `jpn` or `kor` in `tesseract --list-langs`, those languages are available without a download. Otherwise run the following from the checkout under the account that runs the scanner. The standalone helper needs Python 3.10 or later and the standard library. Use `py` instead of `python3` on Windows.

```sh
python3 packaging/fetch_languages.py
```

Restart the scanner. A desktop app uses the separate folder `.gac-card-scanner/languages` under the account's home directory, outside the signed application bundle. The helper verifies pinned SHA-256 digests against [Tesseract fast language data 4.1.0](https://github.com/tesseract-ocr/tessdata_fast/tree/4.1.0) distributed under [Apache 2.0](https://github.com/tesseract-ocr/tessdata_fast/blob/4.1.0/LICENSE). Choose `--language jpn` or `--language kor` for a smaller download. The Korean installation includes a separate English model for Latin company names.

To install offline, run the helper on a connected machine with `--directory` pointing to a new folder. Transfer only the verified language files into the scanner account's language folder. A custom folder can be selected with `GAC_LANGUAGE_DIR` on the scanner. When present, this directory supplies the entire list of optional packs. The ordinary English scanner continues using its original Tesseract installation. Move the optional directory aside and restart to revert. No card data belongs in the language folder.

### Docker Compose

Run the helper on the host first. Add the following settings to the existing `scanner` service, preserving its other environment entries and volumes.

```yaml
environment:
  GAC_LANGUAGE_DIR: /opt/gac-languages
volumes:
  - ${HOME}/.gac-card-scanner/languages:/opt/gac-languages:ro
```

On Linux, give container user 10001 read access to the public model files and traversal access to the mounted folder. For a dedicated folder containing only those packs, these commands work on a host using the default Docker user mapping.

```sh
chmod 755 "$HOME/.gac-card-scanner/languages"
chmod 644 "$HOME"/.gac-card-scanner/languages/*.traineddata
docker compose up -d scanner
docker compose exec scanner python -c 'from app.multilingual import languages; print(languages())'
```

If the language remains unavailable, verify that the folder contains the individual `.traineddata` files, the scanner process can read them and Tesseract 5 is installed. Restart after installing or moving models. A broken model can appear in the list but fail during a read.

## Measure proposed readings

Generate fictional cards with [the card factory](../bench/card_factory.md) and a suitable CJK font. Use a fresh private output directory for each command. The example assumes the project environment is active.

```sh
python bench/card_factory.py ja-demo --language ja --split test --count 6 --seed 2038 --views 1
python bench/eval_languages.py jpn ja-demo/views.json
python bench/card_factory.py ko-demo --language ko --split test --count 6 --seed 2038 --views 1
python bench/eval_languages.py kor ko-demo/views.json
```

The [paired manifest](../bench/README.md#compare-a-clean-card-with-camera-photos) should give the name in printed family-first order. The benchmark measures the optional reader in isolation. It compares supported fields only and treats withheld suggestions as blanks. Confirmed absences count false fills separately. Repeated photographs of one design are related observations. These totals measure proposed values before the reviewer sees or selects them.
