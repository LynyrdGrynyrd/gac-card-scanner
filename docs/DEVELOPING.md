# Developing the GAC Card Scanner

How to run it from source or in Docker, how the code is laid out, and how to test, benchmark and release it.
What the app is and how to install it: [README.md](../README.md). Data model, server-enforced rules and known limits:
[HANDOFF.md](../HANDOFF.md). Working rules for contributors: [CLAUDE.md](../CLAUDE.md).

- [Run from source](#run-from-source)
- [Run with Docker](#run-with-docker)
- [HTTPS](#https)
- [Settings and backups](#settings-and-backups)
- [Demo mode](#demo-mode)
- [Architecture](#architecture)
- [Endpoints](#endpoints)
- [Tests](#tests)
- [Measure accuracy](#measure-accuracy)
- [Compare OCR engines](#compare-ocr-engines)
- [Building the installers](#building-the-installers)

## Run from source
```bash
sudo apt-get install -y tesseract-ocr        # macOS: brew install tesseract
git clone https://github.com/LynyrdGrynyrd/gac-card-scanner && cd gac-card-scanner
python3 -m venv .venv && .venv/bin/pip install -r requirements.lock.txt   # exact tested versions (Python 3.12/3.13); ranges: requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765
# open http://localhost:8765 and create the first admin (first-run setup only works from this computer)
```
`start.command` (macOS) and `start.bat` (Windows) do the same with a double-click. To get the desktop window from source:
`pip install pywebview && python packaging/launcher.py`.

Staff guides: [QUICKSTART.md](../QUICKSTART.md) and [DATA-TEAM-GUIDE.md](../DATA-TEAM-GUIDE.md).

## Run with Docker
```bash
docker compose up -d            # http://localhost:8765 (published on 127.0.0.1 only); data in a named volume
# or
docker build -t gac-card-scanner . && docker run -p 127.0.0.1:8765:8765 -e GAC_ALLOW_REMOTE_SETUP=1 -v gac-data:/srv/gac/data gac-card-scanner
```
## HTTPS
The scanner listens on this computer only and uses plain http there. When `certs/cert.pem` and `certs/key.pem` exist,
`start.command`, `start.bat` and the Docker image serve https instead.

- `python -m app.make_cert` writes a self-signed pair into `certs/` for this computer's name and addresses. Browsers show a
  warning once. [mkcert](https://github.com/FiloSottile/mkcert) makes a pair without the warning (command in
  `app/make_cert.py`).
- Docker: create the pair on the host, uncomment the `./certs:/srv/gac/certs:ro` line in `docker-compose.yml`, and on Linux
  let the container read the key: `sudo chown 10001 certs/key.pem`. Step by step: [HANDOFF.md](../HANDOFF.md#https).

"Scan with phone" does not need this: it opens its own small page on the office network while a pairing is live
([PHONE-MODE.md](PHONE-MODE.md)).

## Settings and backups
- **Nightly backups** (one `.tgz` per night at 02:30, or soon after the scanner starts if the computer was off; 7 kept,
  none for more than 30 days, but always the newest one with cards; admins see a bar on every page when backups fail): Docker writes
  them to the `gac-backups` volume (`/srv/gac/backups`, set by `GAC_BACKUP_DIR`; better, bind-mount a folder on another
  disk, see `docker-compose.yml`). The desktop app keeps them in a folder next to its data folder, named `<data folder>
  Backups` (for example `%LOCALAPPDATA%\GAC Card Scanner Backups` or `~/Library/Application Support/GAC Card Scanner
  Backups`), never inside the installed program. A source install uses `backups/` in the checkout unless
  `GAC_BACKUP_DIR` is set. Restore (source install, scanner stopped): `scripts/restore_backup.sh <file>`; desktop app:
  **File > Backups and passwords**, which asks for the restore; the next start does it (`app/recovery.py`).
- **After a restore:** cards, changes and accounts are as they were at the time of the backup. People deleted on request
  and staff deactivated since then stay that way, but check **Admin > Reviewers** for changed passwords and roles. The
  data from before is kept next to the data folder as `<data folder>.before-restore-<time>`; delete it once the cards
  are checked. Docker: the four commands are at the top of `docker-compose.yml`.
- **`GAC_ALLOWED_HOSTS`** (comma-separated host names): first-admin setup and the open `/api/scan` API trust only
  requests addressed to an IP address, `localhost` or this computer's name (protection against DNS rebinding). If you
  reach the scanner under another name (a reverse proxy, a fixed office name), list it here. With this set, no request
  counts as "this computer" any more, because a proxy on the same machine makes every visitor look local: `/api/scan`
  needs a sign-in, and the first admin is created with `python -m app.admin create-admin <username>` (or with
  `GAC_ALLOW_REMOTE_SETUP=1`). The proxy must pass on who the visitor is, see [HANDOFF.md](../HANDOFF.md#run).
- **`GAC_DB_BUSY_MS`** (default 30000): how long a database write waits for another writer before failing.
- The other main environment variables are in [HANDOFF.md](../HANDOFF.md#run). A few more tuning switches are only
  described where the code reads them: `grep -rnE "environ|getenv" app packaging`.

**AI helper.** In the desktop app, *Admin → Settings → Download AI helper (3 GB)* downloads a pinned llama.cpp build from
GitHub and the Qwen3-VL-4B model (Apache-2.0) from Hugging Face, checks their SHA-256 checksums and runs them on
127.0.0.1:8090 (`app/ai_helper.py`). From source, put the model files in `models/` and run `start-ai-checker.command` or
`start-ai-checker.bat`. Which files, and how a reading gets into the review form: [HANDOFF.md](../HANDOFF.md), "AI
double-check". The model server used up to 6.4 GB of memory in a test on Linux, so it is meant for computers with
16 GB (at least 12 GB; below that the Admin page warns) and 5 GB of free disk space. After a crash the server stays behind; the
next start of the app ends it (`ai_helper._leftover`: only a program in our own `ai-helper` folder).

## Demo mode
`GAC_DEMO=1` opens the scanner with made-up cards, to try it on your own computer. There is no hosted demo: don't put this on
a public server. Give it an empty data folder of its own:
```bash
GAC_DEMO=1 GAC_DATA_DIR="$(mktemp -d)" .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765   # login: demo / try-the-demo-2026
```
On Windows (PowerShell; close this window afterwards, or the next start from it opens the demo again):
```powershell
$env:GAC_DEMO=1; $env:GAC_DATA_DIR="$env:TEMP\gac-demo"; .venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```
- The demo **wipes its data folder** (cards, photos, exports) at start and every `GAC_DEMO_WIPE_HOURS` (default 6) hours. It
  does not start in a folder that has accounts of its own.
- Red banner on every page: **"Public demo — don't upload real cards"**. The demo login is printed on the sign-in page
  (`GAC_DEMO_USER` / `GAC_DEMO_PASSWORD`). It works in the demo only: a normal start in the same folder switches the login off,
  unless you gave it a password of your own.
- Synthetic sample cards are filled in (from `tests/synth2`); setup, password changes and all admin calls are refused.
- Every export is a **preview** (MC Trade Excel = dry-run file); nothing is stored or marked exported.
- Uploads are capped (`GAC_DEMO_MAX_MB`, default 5 MB per photo; `GAC_DEMO_MAX_CARDS`, default 60).
- No IP addresses in sessions or the sign-in log; the corrections dataset is off.

## Architecture
```mermaid
flowchart TD
  B["Browser or desktop window<br>app/static/ui"] -->|cookie session| M["app/main.py + app/auth.py<br>FastAPI app, sign-in, CSRF"]
  PH["Phone (paired)<br>app/phone.py, own port"] --> J
  M --> U["app/ui.py<br>JSON API: cards, checks, duplicates"]
  U -->|"POST /api/jobs"| J["Upload queue (app/ui.py), app/reader.py<br>PDF, HEIC and sheets to card photos, in child processes"]
  J --> P
  subgraph P["app/pipeline.py: one card photo in, fields and confidence out"]
    O["ocr.py<br>RapidOCR + Tesseract 5"] --> R["parser.py<br>rules"] --> Q["qr.py<br>a contact QR code wins"] --> C["consistency.py, plausibility.py,<br>merge.py, postfix.py, surecheck.py"]
  end
  P --> S[("SQLite: data/cards.db<br>app/store.py")]
  S --> U
  U -->|"cards nobody has touched"| A["Optional AI read, one at a time<br>app/vlm.py → llama-server on 127.0.0.1:8090"]
  A -->|"the reading goes through the pipeline again"| P
  U --> E["app/exporting.py<br>CSV, vCard, MC Trade import file"]
  U --> D["app/mctrade_sync.py + app/crm_source.py<br>compare with an MC Trade contacts file"]
```
There is no live connection to MC Trade: the scanner writes an import file, and a person imports it.

| File | What it does |
|---|---|
| `app/main.py` | The FastAPI app, `POST /api/scan`, `/health` |
| `app/ui.py` | Most of the server: scan jobs, cards, validation, duplicates, merge |
| `app/pages.py`, `privacy.py`, `exporting.py`, `audit_log.py`, `admin_files.py`, `undoing.py`, `back_photo.py`, `ai_check.py` | Parts split out of `ui.py`: pages and photos, delete and retention, exports, audit log, MC Trade files, undo and kept corrections, the back of a card, the AI queue |
| `app/auth.py`, `app/admin.py` | Accounts, sessions, roles, settings; the same from the command line |
| `app/pipeline.py` | The one entry point for reading a card photo |
| `app/ocr.py`, `parser.py`, `qr.py`, `merge.py`, `postfix.py`, `consistency.py`, `plausibility.py`, `email_evidence.py`, `surecheck.py`, `readcheck.py`, `boxes.py` | The reading steps: engines, rules, QR contact codes, merging the AI's reading, clean-ups and the "Check" marks, where each field is on the photo |
| `app/reader.py`, `app/formats.py` | Turn uploads (HEIC, PDF, several cards on one sheet) into card photos and read them, in separate processes with memory and time limits |
| `app/vlm.py`, `app/ai_helper.py` | The optional local AI: asking it, and downloading and running it |
| `app/phone.py` | "Scan with phone" |
| `app/store.py` | SQLite connections, transactions, the card table |
| `app/export.py`, `app/mctrade_export.py` | CSV and vCard; the MC Trade import file |
| `app/mctrade_sync.py`, `app/crm_source.py` | Compare cards with the MC Trade contacts file (`data/existing_contacts.csv` is a fake sample) |
| `app/backup.py`, `app/updates.py` | Nightly backup; the check for a newer version |
| `app/restore.py`, `app/recovery.py` | Putting a backup back; that and a new admin password for the desktop app's window |
| `app/textclean.py`, `jsonio.py`, `bodylimit.py` | What every request goes through: broken characters are removed, and a body that is too large is refused |
| `app/paths.py`, `app/demo.py` | Where the data folder is and who may open it; demo mode |
| `app/static/ui/` | The browser part: plain ES modules, no framework, no build step |
| `packaging/` | Desktop launcher and installers |
| `tests/`, `bench/` | Tests, generated cards with their right answers, benchmarks |

## Endpoints
| Path | Purpose |
|---|---|
| `/ui` | Data-team web app (scan, review queue, review card, export, admin) |
| `/login`, `/setup`, `/privacy` | Sign-in, first-run admin setup, privacy note |
| `/api/...` | JSON API used by `/ui` (sign-in required; see `app/ui.py`, `app/auth.py`) |
| `/img/{name}` (`?w=160` for a cached thumbnail) | Card photo (sign-in required) |
| `POST /api/scan` | JSON API for scanning one image (capped by `SCAN_WORKERS`); without a sign-in only from this computer |
| `/health` | Liveness check |

Retired addresses: `/`, `/queue`, `/card/{id}` and `/export.*` redirect to `/ui`; `POST /scan`, `POST /card/{id}` and
`/sync/dry-run*` answer 410.

## Tests
```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests/unit       # unit tests; all data goes to a temporary folder
.venv/bin/python -m pytest -q tests/api        # fuzzing of the HTTP API
.venv/bin/python -m pytest -q tests/e2e        # browser tests (python -m playwright install chromium, once)
.venv/bin/python tests/eval.py                 # accuracy on the generated cards in tests/cards
.venv/bin/python bench/eval_bench.py tests/synth2_gt.json tests/synth2   # accuracy of the full pipeline on tests/synth2
.venv/bin/python bench/eval_bench.py tests/unseen_gt.json tests/unseen   # the same on 36 other cards
```
Which file tests what: [tests/unit/README.md](../tests/unit/README.md). CI (`.github/workflows/ci.yml`) runs the unit tests on
Ubuntu, Windows and macOS, plus lint, a scan of the dependencies for known security holes, the three accuracy checks, the API
fuzzing, the browser tests and the Docker image. Once a week `.github/workflows/weekly.yml` looks for new security holes in the
packages of main and of the latest release, and keeps one GitHub issue about them.

All test and demo cards are generated (`tests/gen_cards.py`, `tests/gen_hard.py`, `tests/gen_synth2.py`) with fictional people and
555 numbers. To make the first set again: `python tests/gen_cards.py && python tests/gen_hard.py && python tests/eval.py`.
Synthetic cards are far easier than real ones; budget for human review on every card.

## Measure accuracy
### On your own cards
Every approved card is a labelled example: what a reviewer approved is the right answer. `bench/extract_eval_set.py` reads the
scanner's database (read-only) and turns approved cards whose photo is still kept into a test set for `bench/eval_bench.py`,
including cards approved unchanged, and prints how often reviewers had to fix each field:
```bash
.venv/bin/python bench/extract_eval_set.py --data-dir "<data folder>" --dry-run   # the per-field report only
.venv/bin/python bench/extract_eval_set.py --data-dir "<data folder>"             # + photos and gt.json in <data folder>/corrections
.venv/bin/python bench/eval_bench.py "<data folder>/corrections/gt.json" "<data folder>/corrections" --show
```
The copies are real people's cards: they go to the same folder as "Keep corrected cards as test examples", so photo retention
and delete-on-request clean them too. Never commit them (the script refuses a folder git would track).

### On freshly generated cards
Install Faker in the development environment and run `python tests/gen_synth2.py --seed 32981 --output-dir /tmp/cards-32981`. Pass
that directory's `gt.json` and the directory itself to `bench/eval_bench.py`.

## Compare OCR engines
The app uses PP-OCRv4. **PP-OCRv6 small was tried on 36 real cards in November 2026 and rejected** (11 fields fixed, 9 broken, slightly
more wrong fields without a warning; [OSS-SURVEY.md](../OSS-SURVEY.md)). The trial stays for anyone who wants to measure again. From a source checkout, `python bench/install_ocr_trial.py` installs PP-OCRv6 small under
`.venv/ocr-v6`, with its own OpenCV, and verifies the three bundled models locally. For the trial, set `OCR_MODEL=v6` and run the
app or the benchmark with the trial's Python. On macOS or Linux:
```bash
.venv/bin/python bench/eval_bench.py --reader --require-complete
OCR_MODEL=v6 .venv/ocr-v6/bin/python bench/eval_bench.py --reader --require-complete
```
On Windows use `.venv\ocr-v6\Scripts\python.exe` and set `$env:OCR_MODEL = "v6"` in the trial PowerShell session. Supply the same
ground-truth JSON and photo folder to both commands for a real-card comparison. The report includes fully correct cards, wrong
fields without a review warning, median and p95 latency, and the reader's highest sampled resident memory. The pilot extraction
report also groups visible time on the final individual approval visit by OCR engine. Older approvals and bulk approvals have no
timing sample.

For prior measurements and a list of engines already tried, see [OSS-SURVEY.md](../OSS-SURVEY.md).

### Compare CPU settings on the same photos

The default OCR worker uses two threads per ONNX operator. The pinned RapidOCR 1.2.3 ignores its Python thread
arguments, so each worker passes the limits through the
[ONNX Runtime 1.32 environment variables](https://github.com/microsoft/onnxruntime/blob/v1.32.0/onnxruntime/core/util/thread_utils.cc#L179-L205).
Existing `ORT_INTRA_OP_NUM_THREADS` and `ORT_INTER_OP_NUM_THREADS` settings take precedence. The older 1.23.2 runtime bundled
on Intel Macs ignores these variables. `SCAN_WORKERS` controls how many cards may run at once, separately.

With both native variables unset, compare automatic sizing (`0`) with the default (`2`). Use the same otherwise idle
computer, repeat in reverse order and compare median and p95 seconds per card, peak memory and the accuracy totals.
Try `1` if other work needs CPU time. Use `--reader` to include the app's worker startup and thread settings.

```bash
OCR_THREADS=0 .venv/bin/python bench/eval_bench.py --reader --require-complete --totals
OCR_THREADS=2 .venv/bin/python bench/eval_bench.py --reader --require-complete --totals
```

In a fresh PowerShell window set `$env:OCR_THREADS = "0"`, run
`.venv\Scripts\python.exe bench\eval_bench.py --reader --require-complete --totals`, then set
`$env:OCR_THREADS = "2"` and repeat the command. Close that window after testing.

## Building the installers
`.github/workflows/release.yml` builds the Windows installer (PyInstaller onedir + bundled UB-Mannheim Tesseract + Inno Setup)
and the macOS disk images (PyInstaller .app + bundled Tesseract; arm64 on `macos-15`, x86_64 on `macos-15-intel`), smoke-tests
each one (start headless, `/health`, scan `tests/cards/card1_left.jpg`), and attaches them to a GitHub Release when a `v*` tag is
pushed. Entry point: `packaging/launcher.py` (pywebview window; `--headless` for CI).

To release: update `VERSION`, add a `## vX.Y.Z` section to `CHANGELOG.md` (it becomes the release notes) and correct the sentence
about the current version under the results in `README.md` (a unit test wants the version named there). Commit, wait for CI to pass,
then tag `vX.Y.Z`. The workflow stops if the tag and `VERSION` differ, if a security hole is known in a pinned package, if CI has
not passed on that commit, or if a file in the Mac app needs a newer macOS than the app promises.

What goes into the apps is fixed: Python (`packaging/fetch_python.py`), the packages (`requirements.lock.txt`), the build
tools with checksums (`packaging/requirements-desktop.txt`; its first lines say how to change them), Tesseract and its
language data (`packaging/fetch_tessdata.py`). Dependabot updates only the packages: look for a newer Python 3.12 before a
release. The build uses no download cache, because other
runs in this repository could write to it.

Installers are code-signed only when the signing secrets are configured (see [SIGNING.md](SIGNING.md)). Every installer is
listed in `SHA256SUMS.txt`, and all of them, with that list, get a build-provenance attestation
(`gh attestation verify <file> --repo LynyrdGrynyrd/gac-card-scanner`). When that step fails, nothing is released; if only
GitHub's service was down, **Re-run failed jobs** goes on from there.
