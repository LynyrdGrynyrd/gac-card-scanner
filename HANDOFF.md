# Card Scanner: developer handoff
For a developer picking this up later. User-facing docs: QUICKSTART.md, DATA-TEAM-GUIDE.md, docs/GO-LIVE-CHECKLIST.md and the in-app Help. Decisions by the owner: DECISIONS.md. Research: RESEARCH.md. Code audit and its follow-up: docs/AUDIT-2026-10-15.md, CHANGELOG.md.
> **Public repository note:** some documents name files that are **not in this repository** because they hold real or internal data: `PILOT-PLAN.md`, `ITERATIONS.md` (accuracy history), `training/` (sources of the in-app help), `bench/real`, the reports under `qa/` and `audits/*.md`, and copies of MC Trade's help pages. Everything needed to run, test and build the app is here.

## What it is
A local, CPU-only FastAPI app: card photo → QR/vCard decode + OCR → rule parser → **human review** (/ui) → CSV / vCard / MC Trade-style Excel. There is no MC Trade sync and no live API code: `app/mctrade_sync.py` only compares cards with the contacts file. Single SQLite DB, single process.

## Architecture
```mermaid
flowchart LR
  B[Browser /ui SPA<br>app/static/ui] -->|cookie session| M[auth middleware<br>app/auth.py]
  M --> UI[app/ui.py routes]
  UI -->|POST /api/jobs| P[ThreadPool<br>SCAN_WORKERS]
  P --> PL[app/pipeline.py<br>qr.py → ocr.py → parser.py → (vlm/merge)]
  PL --> S[(SQLite data/cards.db<br>store.py: cards)]
  UI --> X[(extra tables: card_meta, card_history,<br>actions, exports, users, sessions, settings, auth_log)]
  UI --> E[exports → data/exports + download]
  R[retention thread hourly] --> S
```
The files to know first. A table of the rest is in docs/DEVELOPING.md, "Architecture".

| File | Purpose | Owner notes |
|---|---|---|
| `app/main.py` | FastAPI app, start and stop (`_lifespan`), `/api/scan` (JSON contract, OCR in threadpool), `/health` | registers the routers and the middleware |
| `app/auth.py` | users (PBKDF2-SHA256, 310k iterations), sessions (random token, SHA-256 stored, 12 h sliding), roles, settings, auth_log, first-run setup | setup allowed only from loopback (not through a proxy) unless `GAC_ALLOW_REMOTE_SETUP=1` |
| `app/admin.py` | CLI: `python -m app.admin create-admin|reset-password|list` | for lockouts / Docker |
| `app/recovery.py`, `packaging/recovery.html` | Desktop app: the window **File > Backups and passwords**, also shown when the scanner can't start | calls Python directly, no web address; a restore is written to `restore-request.json` and done by `launcher.main()` at the next start |
| `app/ui.py` | all /ui JSON APIs: async scan jobs, cards, validation, `attention()`, duplicates (CRM sample + in-queue + photo hash), bulk, archive, the row snapshots in `actions` that undo restores. Pages, delete and retention, exports, the audit log and the MC Trade files are in `pages.py`, `privacy.py`, `exporting.py`, `audit_log.py`, `admin_files.py`; undo and the kept corrections, the back of a card and the AI check with its waiting line in `undoing.py`, `back_photo.py`, `ai_check.py` | single source of truth for "needs attention" |
| `app/static/ui/` | `index.html`, `main.js` + ES modules in `core/`, `ui/`, `views/` (no framework, no build step), `ui.css`, `login.html`, `privacy.html` | |
| `app/pipeline.py`, `ocr.py`, `parser.py`, `qr.py`, `vlm.py`, `merge.py` | recognition pipeline | owned by the accuracy work; UI only calls `pipeline.scan()` and `qr.decode/parse_vcard` (for per-field source) |
| `app/textclean.py`, `jsonio.py` | control and broken characters are removed from requests, QR codes, AI answers, stored cards and exports | a new router that takes text uses `route_class=jsonio.CleanText` |
| `app/store.py`, `export.py`, `mctrade_sync.py` | card table, CSV/vCard, duplicate scoring | `mctrade_sync.match()` is reused for in-queue duplicates |
| `app/make_cert.py` | self-signed HTTPS cert with LAN IP SANs | |

### Data model (SQLite, `data/cards.db`)
- `cards` (store.py): id, created, status pending/approved/rejected, engine, raw_text, fields JSON (`photo`: how far the photo was turned to be upright, and why it reads badly; `no_person`: true while a reviewer has ticked "Business only"), image filename ('' after retention), reviewer (initials), note, decided.
- `card_meta`: batch, batch_label, filename, sha256, archived, dup_resolution (`keep_both` / `merged_into:N`), crm_action (`update_existing`/`create_new`), crm_seen (the MC Trade Profile IDs a person had on the screen when choosing; NULL = the page's own answer), exported (first export ts), field_sources JSON (`qr`/`ocr`/`edited:XX`), image_deleted.
- `card_history`: per-card audit (scanned, edited with from/to, decision with override reason, merged_from, mc_trade_choice, duplicate_kept_both, archived, exported, undo, photo_deleted).
- `actions`: undo stack: full row snapshots of `cards` + `card_meta` before each change; undo restores them (`UNDO_WINDOW`, default 2 h, `GAC_UNDO_MINUTES`; own actions since the current sign-in, in the current batch, not once a card was exported).
- `exports`: who/when/kind/filter/count/filename/card_ids + stored copy in `data/exports/`.
- `users`, `sessions`, `settings` (image_retention_days, export_retention_days, retention_enabled), `auth_log`.
- **Version:** `PRAGMA user_version` = the number of entries in `STEPS` (store.py). At start, the missing steps run in one transaction (0 = made by v0.4.15 or older). If that changes more than the number, the database from before is kept next to it as `cards.db.before-upgrade` for 30 days, or until a card is deleted on request; it is not in the backups. A database with a higher number than the app knows is refused at start. v0.4.15 and older don't look at the number. To go back to an older version: close the scanner, delete `cards.db`, `cards.db-wal` and `cards.db-shm`, rename the copy to `cards.db` (work done since the upgrade is lost).

### Key rules (server-enforced; the UI only mirrors them)
- Every request except `/login`, `/setup`, `/static/*`, `/api/auth/*`, `/health`, `/privacy` needs a session. `/api/scan` is open **from loopback only** (scripts/benchmarks on the same machine; not behind a proxy, see `GAC_ALLOWED_HOSTS`). It knows no person, so its cards have no batch and only admins see them; it is off in the public demo.
- With a temporary password (`users.must_change`: a new account, a reset) only `/ui`, `/api/me`, `/api/me/password` and sign-out work; the rest answers 403 with `need: "change_password"`, other pages lead to `/ui`, and a phone can't add cards. A new password or a deactivation ends the person's other sessions and phone pairing.
- Reviewer identity = signed-in user's initials (client-supplied reviewer is ignored).
- Approve requires `validate()` to pass or an `override_reason`. `hard_errors()` (blank first name, impossible email or phone, HTML or formula text, garbled values) can't be overridden: the field must be fixed, or an admin confirms a garbled one with a reason. A card that names nobody needs no first name: `mctrade_sync.business_only()` (the tick `no_person`, a company, no name; a name always wins). It is in neither MC Trade file (`mctrade_export.classify`), but in the CSV and vCard. Re-deciding needs `confirm_redecide`; approve is refused if an approved card is the same person (unless keep_both) or a CRM match has no `crm_action`.
- Bulk approve skips a card whose photo seems to hold several cards (`consistency.several_cards`: emails of more than one person, a shared mailbox of one firm next to an email of another, or two unrelated websites and two ZIP codes, in the text that was read) until a person has edited or confirmed the email (without emails: the website or address). One card at a time, a person can still approve it.
- A real export is `POST /api/export/{csv|vcf|xlsx}` with the sign-off versions (`seen_*`); `GET` gives previews (`preview=1`) only and answers 405 otherwise.
- Exports return 409 while the export set contains unresolved in-set duplicates.
- A card value sent to save, validate or merge is at most 1,000 characters (`ui.FIELD_MAX`, checked in `fields_shape_problem`), a list at most 50 entries (`ui.LIST_MAX`), a note at most 5,000 characters (`ui.NOTE_MAX`); more gets a 422. The one-value form inputs carry the same `maxlength`; emails, phones and social hold several values in one box, so only the server limits those.
- Legacy URLs: `/`, `/queue`, `/card/{id}`, `/export.*` redirect to `/ui`; `POST /card/{id}` and `POST /scan` return 410.
- The browser signs a person out after 30 minutes without a click (`GAC_IDLE_MINUTES`, `auth.idle_minutes`; not during uploads). On the server a session slides by 12 h and ends 7 days after sign-in at the latest (`SESSION_HOURS`, `GAC_SESSION_MAX_HOURS`).

## Run
Step by step, with Docker, HTTPS (`certs/`), demo mode, tests, benchmarks and releases: docs/DEVELOPING.md. In short:
```bash
# dev (Linux/Mac)
python3 -m venv .venv && .venv/bin/pip install -r requirements.lock.txt   # + system tesseract-ocr; Python 3.12 (CI/release) or 3.13
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
# Round 9: bind 127.0.0.1 (the default in start.command / start.bat). Phones use phone mode, which opens its own
# LAN listener (PHONE_PORT, default 8766) only while a pairing is live. Open the WHOLE app to the LAN only on purpose:
GAC_HOST=0.0.0.0 ./start.command      # or: .venv/bin/uvicorn app.main:app --host "${GAC_HOST:-127.0.0.1}" --port 8765
# Docker
docker compose up -d --build     # http://localhost:8765, data in volume gac-data
docker compose exec scanner python -m app.admin create-admin admin "Admin Name"
```
### HTTPS
Not needed on one computer, nor for "Scan with phone". When `certs/cert.pem` and `certs/key.pem` exist, `start.command`, `start.bat`, `scripts/serve.sh` and Docker serve https instead of http.
1. Make the pair in the project folder: `python -m app.make_cert` (browsers warn once; good for 825 days), or with mkcert for no warning (command in `app/make_cert.py`).
2. Docker: uncomment the `./certs:/srv/gac/certs:ro` line in `docker-compose.yml`. On Linux the key can only be read by the person who made it, and the container runs as user 10001: `sudo chown 10001 certs/key.pem`. If this is missing, the scanner does not start, and `docker compose logs scanner` says so. It never falls back to http by itself.
3. Start the scanner again (Docker: `docker compose up -d`; a plain restart does not pick up the line from step 2) and open `https://localhost:8765`. Nothing renews the pair: make a new one before it runs out, and repeat step 2.

Env (main ones): `SCAN_WORKERS` (default 1; OCR is CPU-heavy), `OCR_ENGINE` (hybrid default), `USE_VLM=1` (optional local VLM), `GAC_ALLOW_REMOTE_SETUP=1` (Docker first-run only), `CARD_CROP`, plus:
- `SURE_CHECK=0`, `READ_CHECK=0`: switch off the rules that mark a doubtful field "Check" (`app/surecheck.py`: the card does not back the value up; `app/readcheck.py`: the text readers disagree). Values are the same either way.
- `GAC_ALLOWED_HOSTS`: comma-separated extra host names to trust. First-admin setup and the open `/api/scan` API trust loopback clients only when the request's Host is an IP address, `localhost` or this computer's name (DNS-rebinding guard, audit P0-11); add the name here when you reach the scanner through a reverse proxy or a fixed office name. While it is set, or when a request carries a forwarding header, loopback is not trusted at all (a proxy on the same machine makes every visitor look local): `/api/scan` needs a session, and the first admin is created with `python -m app.admin create-admin <username>` or with `GAC_ALLOW_REMOTE_SETUP=1`. A proxy must set these three headers itself (nginx: `proxy_set_header Host $host; proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for; proxy_set_header X-Forwarded-Proto $scheme;`): the wrong-password limit and the sign-in log use the visitor's address, and the cross-site check compares host and scheme.
- `GAC_PHOTO_PARALLEL` (default 2): how many uploaded photos are opened at the same moment, for everyone together (each one runs in a process of its own, about 200 MB for a 12-megapixel phone photo); the rest wait their turn.
- `GAC_DB_BUSY_MS` (default 30000): how long SQLite waits for another writer before failing ("database is locked").
- `GAC_DATA_DIR` (default `data/`; the desktop app sets it to `%LOCALAPPDATA%\GAC Card Scanner` / `~/Library/Application Support/GAC Card Scanner`). On Mac and Linux a data folder with ordinary rights (0755/0775) is closed to other accounts when the server starts (0700); rights you set yourself, such as 0750 for a backup group, stay (`paths.keep_private`).
- `GAC_BACKUP_DIR`, `BACKUP_KEEP` (default 7): nightly backups. Default location: desktop app `<data folder> Backups` (a sibling of the data folder, e.g. `%LOCALAPPDATA%\GAC Card Scanner Backups`, so an upgrade never touches it); Docker `/srv/gac/backups` = the `gac-backups` volume (docker-compose.yml); source install `backups/` in the checkout. Restore: desktop app **File > Backups and passwords**; source install `scripts/restore_backup.sh <file>`, or in Docker the commands at the top of `docker-compose.yml` (scanner stopped both times). All use `restore_backup()` in `app/restore.py`, which checks the archive first, swaps the files by a list on disk and is finished at the next start after a crash. `GAC_BACKUP=0` switches the schedule off; the result of the last backup is in `data/backup-status.json`.
- `VLM_URL` (default `http://127.0.0.1:8090`), `VLM_API_KEY` (Bearer key for a llama-server started with `--api-key`/`--api-key-file`; the desktop AI helper's own per-start key is read from `<data>/ai-helper/api-key` automatically), `GAC_AI_PORT` (desktop helper port, 8090), `VLM_TIMEOUT` (default 600 s for one card). When `VLM_URL` is this computer, the computer's proxy settings are not used.

## Tests
```bash
.venv/bin/pip install pytest httpx
.venv/bin/python -m pytest -q tests/unit                                    # ~5 min; all data goes to a temp folder
.venv/bin/python tests/gen_cards.py && .venv/bin/python tests/eval.py       # parser accuracy (synthetic)
.venv/bin/python bench/eval_bench.py tests/synth2_gt.json tests/synth2      # full pipeline on synth2 (~4 min)
.venv/bin/python -m pytest -q tests/api                                     # Schemathesis fuzzing of the HTTP API (no 5xx), in-process
.venv/bin/python -m playwright install chromium                             # once, for the next line
.venv/bin/python -m pytest -q tests/e2e                                     # Playwright browser flows; starts its own scanner on a free port
```
CI (`.github/workflows/ci.yml`) runs, on every pull request: the unit tests and a launcher smoke test on Ubuntu, Windows and macOS; the API fuzzing; the browser tests; the main browser flows once more in WebKit, Safari's engine; reading a card, backup and restore in the real container (`tests/docker_restore.sh`); ruff (lint and format); pip-audit on `requirements.lock.txt` (`scripts/audit_packages.sh`; a release runs it again, and `.github/workflows/weekly.yml` runs it every week on main and the latest release and keeps one issue about the result); and the three accuracy gates on generated cards (`tests/cards`, `tests/synth2`, `tests/unseen`; the limits are in the job `accuracy`). `tests/unit/README.md` says which file tests which feature.
The real-card benchmark (`bench/eval_bench.py <set>/gt.json <set>`) needs real cards, which are never in the repository: build a set from a scanner's own database with `bench/extract_eval_set.py`.

After a change to `help.html` or `help-admin.html`, make the two printable guides again: `python scripts/build_help_pdf.py` (needs the Playwright Chromium).

## Packaging
Staff get the desktop installers from GitHub Releases (`.github/workflows/release.yml`, see docs/DEVELOPING.md "Building the installers" and docs/SIGNING.md). `python scripts/build_zip.py` builds `../gac-card-scanner-pilot.zip` for a source install (the files of the last commit, nothing else; needs a git checkout). `requirements.lock.txt` pins every package (transitive ones too) for Python 3.12-3.13 on Linux, Windows and macOS; regenerate it from `requirements.txt` with the `uv pip compile` command in its header. CI, the release builds, Docker and start.command / start.bat all install it.

## Known limits / next steps
1. **Not hardened for the internet.** There is no hosted version. Intended for one office computer / office Wi-Fi. No rate limiting beyond login lockout (CSP, Origin check + CSRF token and body limits exist; see the audit round below and docs/AUDIT-2026-10-15.md). Put it behind proper HTTPS + SSO before wider use.
2. **Single process.** Uploads waiting to be read persist in `data/inbox/` and are read after a restart, but the job list itself is in memory. SQLite (WAL mode) is fine for a few users; move to Postgres for more.
3. **Duplicate check vs MC Trade uses a file.** Until an admin uploads an MC Trade export (Admin → Settings → Contacts file, `app/crm_source.py`), it is the bundled sample (`data/existing_contacts.csv`) and no Profile IDs are assigned. The read-only API search is still to do (RESEARCH.md §2, `mctrade_sync.py`).
4. **Excel column names are unverified** against GAC's Import Profiles template. Upload the real template (Admin → Settings → Import template; stored as `mctrade_template.xlsx` in the data folder) and its header row is used exactly. Non-template data goes to the companion `…-extra-columns.csv`.
5. **Accuracy:** the reader is often wrong on real cards, also where it shows no Check, so every card needs a look by a person. The figures, with the cards they come from and their limits, are in one place: [README.md, Results](README.md#results). Generated cards score much higher than real ones and only catch regressions.
6. Undo covers card changes only (not exports, user admin, or retention deletions): your own changes since you signed in, up to 2 hours back.
7. Retention deletes photos and export copies, not the typed contact data (by design; archive handles that). For a removal request an admin uses **Delete permanently** on the card (`POST /api/admin/cards/{id}/delete`; audited, see the audit round below).
8. The Windows and macOS desktop apps are built and smoke-tested (bundle, installer/DMG) by the release workflow, and CI runs the unit tests and a from-source launcher smoke test on Windows and macOS. CI also builds the Docker image, reads a card and restores a backup in it. `start.bat` and `start.command` are only tried up to the installation of the packages: try them by hand after changing them.
9. Choosing a whole folder works on iPhones and iPads only from iOS 18.4; on older ones choose the photos. The phone page (Scan with phone) needs no HTTPS: it opens the phone's own camera app over plain http (docs/PHONE-MODE.md).
10. Browser support tested: Chromium (desktop + mobile emulation); WebKit, Safari's engine, for the three main flows only (`GAC_E2E_BROWSER=webkit`). Spot-check Safari/Edge before the pilot.

## AI double-check (vision model): Qwen3-VL-4B (Apache-2.0) by default since iteration 10
- Scans now go through `app/pipeline.scan` (QR → hybrid ppocr+tesseract → crop pass → rules), for both the UI and `/api/scan`; the JSON is unchanged (`engine` now reads e.g. `ppocr+tesseract`).
- **AIFILL (2026-11-20, owner decisions in `DECISIONS.md`):** every pending card with a photo is queued for a background **AI read** when `ai_check_enabled` is on and a vision server answers on `127.0.0.1:8090` (1 worker). QR cards are never sent. The queue and review screen show "AI checking…" / "AI-checked". It never blocks scanning. The read asks for ALL fields and sends no hints (`ui._ai_run`: one model call serves both outcomes below).
  - **Apply** (`ui._ai_blocker`, asked before the second OCR and again under `WRITE_LOCK` in one transaction; it returns "" or a reason code): the card is still pending, not archived, not exported, its `card_version` equals the one taken when the read started, no `field_sources` value starts with `edited`/`confirmed`, no `confirmed_ok`, no row in `drafts` for the card (any user), and its history holds only `scanned` and non-applied `ai_checked` rows (a merge from a duplicate or a back photo adds details `pipeline.scan(front photo)` would drop). Then `ui._ai_apply` stores what `scan_limited(photo, None, vlm_result=answer)` returns, i.e. `pipeline.scan`'s own merge and the steps after it (confidences, `needs_review`, post-fixes, sure-check, boxes). This runs OCR a second time (<1 s on the test cards, outside the lock). The OCR child takes the answer as ASCII-only JSON in argv (`reader.run_ocr(vlm_result=...)`, refused above `VLM_ARG_MAX` = 6000 chars). It refuses (suggestions instead) a re-read without first_name/last_name/emails/phones, with emails/phones not lists, or that `fields_shape_problem`/`payload_problems` rejects. Before/after are compared as JSON text (`ui._same`: only None, "" and [] are empty; False is not 0). `ai_detail` = `{diff: {field: {from, to}}, changed: [...], applied: true}`, `ai_status` = `checked`; one `ai_checked` history row lists `changed` from/to for EVERY value key that differs (also keys outside the review form that the re-read drops). No undo snapshot (the worker has no user).
  - **Check flag:** a field whose source is `ai` is listed by `low_fields` until a person edits it (the source becomes `edited:*`) or the card is decided (the card JSON `low` leaves them out for a decided card). The one "name" flag stays while EITHER name part is still `ai`; `social` is never flagged. `_low_after_ai` never drops an `ai` field. There are no Keep/Undo buttons for an applied reading: the review screen lists Field / Earlier value / AI value as plain text, and a person changes a value by editing it (the earlier values also stay in the card's History). `POST /api/cards/{id}/ai-decide` on an applied card answers 409 `stale_suggestion`.
  - **Suggest** (anything else): exactly the 04bf6ef behaviour; nothing on the card changes. A manual "Check with AI" on a card a person touched, or on an already-filled card (history blocker), only suggests.
  - **Why a reading was not applied:** `ai_detail.not_applied`, the `ai_checked` history row and one console line carry a code, never a value: `bad_answer`, `touched:<decided|archived|exported|version|confirmed|edited|draft|history>` (pre-check), `reread_failed` (the second OCR raised or returned nothing), `touched_during:<...>` (check under the lock), `bad_value`.
  - **Unsaved typing:** the review page mirrors unsaved typing to `POST /api/cards/{id}/draft` ~0.4 s after the last key (before, only an idle sign-out did), because the server applies the reading only when no draft exists. A failed mirror or clear is retried once after 2 s with the values of that moment. The open card reloads when the AI finishes (unsaved typing is kept).
  - `AI_MAX_WAIT` (default **14400 s**, was 1800): a background read queued longer than this is skipped and the card keeps its scanned values. A 38-card stack needs ~1 h 45 min on the office laptop (about 3 min per card), so 30 minutes skipped most of it.
  - Known limits: a card that came with a back photo (phone mode) is not auto-filled (`back_added` in its history), it gets suggestions; a filled value is changed by editing it; editing one name part leaves the "name" flag while the other part is still the AI's; with `OCR_CHILD=0` the re-read runs in the web process; a cancelled check still writes its `ai_checked` history row.
- Toggle: Admin → Settings → "AI check on" (`ai_check_enabled`). Status: `GET /api/ai/status`. Manual: `POST /api/cards/{id}/ai-check`.
- Start the model (optional; scanning works without it): run `./start-ai-checker.command`, which does this in the `models/` folder next to the app (or in `GAC_MODELS`):
  `./start-ai-checker.command` → `llama-server -m Qwen3VL-4B-Instruct-Q4_K_M.gguf --mmproj mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf -c 2048 -np 1 --cache-ram 0 --no-slots -t 8 --host 127.0.0.1 --port 8090 --image-max-tokens 768` (`--cache-ram 0` matters: without it llama.cpp keeps up to 8 GB of prompt cache and was OOM-killed on a 16 GB machine) (Qwen3-VL-4B-Instruct, Apache-2.0, up to 6.4 GB RAM in a test; output constrained by the JSON schema in app/vlm.py).
  The model files (~3 GB) are NOT in the pilot zip. Copy them into a `models/` folder next to the app. Expect about 3 minutes per card on an office laptop's CPU (DECISIONS.md).
- Desktop app: Admin → Settings → AI helper downloads a pinned llama.cpp build and the model (pinned Hugging Face revision, SHA-256 checked) and runs `llama-server ... -c 4096 -np 1 --cache-ram 0 --no-slots --api-key-file <data>/ai-helper/api-key` (`app/ai_helper.py`). The key is random and new on every start; `app/vlm.py` sends it as `Authorization: Bearer`. A server started by hand without a key needs nothing (no header is sent unless `VLM_API_KEY` is set or the helper's key file exists). `<data>/ai-helper/server-pid` holds its process number: a server that a crash left behind is ended at the next start, or with Stop or Remove, but only if that process runs a program from the `ai-helper` folder.

## Audit round (2026-10-13): what changed
Reports: `audits/*.md` (SECURITY, ACCESSIBILITY, PRIVACY, CODE-QUALITY, ACCURACY-PHASE6) are not in the public repo; see `PRIVACY-NOTE.md` and `audits/scripts/`.
- Security: CSP and security headers, Origin-based CSRF check, 26 MB body limit, decompression-bomb and format-spoof guards, safe `?next=`, other sessions revoked on password change, `/docs` off.
- Reliability: every accepted upload waits as files in `data/inbox/` (`<job>.bin`/`.pdf`/`.back` = what was sent, `.json` = how to read it, `.reading` = being read now, `.failed` = couldn't be read, kept 24 h for "Try again": `POST /api/jobs/{id}/retry`, on the phone page `POST /m/api/jobs/{id}/retry`; "Delete permanently" removes the kept copy and the card's own unfinished upload too) until it is a card; job results in `data/jobs_done/` (24 h). `card_meta.job_id` (unique) = the upload a card came from, written in the same transaction as the card, so an upload read twice makes one card.
  - Normal stop (`ui.stop_reading`, from the lifespan and from the launcher's `stop_all`): the read in progress is ended and goes back in line; a PDF goes on with the next page. A reader child that was signalled from outside (Ctrl+C, systemd, shutdown) is run once more, so the file is not blamed for it. Crash: the file being read is read again, and set aside after `MAX_CRASHES` (3).
  - People take turns in the reading line and, page by page, in the PDF line (`ui._ReadLine`).
  - The background workers belong to the process that holds `data/.workers.lock`; a reopened app asks for the lock every 3 s until the closing one is gone.
  - AI checks that were waiting or running go back in line at the start and wait until the model has loaded (`ui._ai_ready`).
- Privacy: admin "Delete permanently" (`POST /api/admin/cards/{id}/delete`, secure_delete + VACUUM); files that are in use then stay in the table `files_to_delete` until the hourly clean-up gets them. Undo snapshots are cleared after 2 days and unsaved typing after 30, whatever `retention_enabled` says; orphan photos and export files purged.
- New modules and endpoints: `app/consistency.py`; `/api/validate`, `/api/cards/{id}/ai-decide`, `/api/cards/{id}/back`; settings `corrections_enabled`; env `VLM_TIMEOUT`, `CORRECTIONS_DIR`, `CONSISTENCY`.
- Tests: `tests/unit/` (pytest; all data goes to a temporary folder, see conftest.py), `tests/api`, `tests/e2e`, and by hand `audits/scripts/*` (security probe, axe, load/crash, retention; the settings each one reads are in its first lines).
