# Unit tests: where to look

The test files are named after the pilot's review rounds (`test_r3.py` … `test_r24.py`) and the 2026-10 audit
(`test_audit_*`, `test_accuracy_*`, `test_frontend_*`, `test_packaging_*`). They were deliberately **not** renamed or
regrouped: that would rewrite every file and lose the history that ties each test to the report it came from. This
index lists, per feature, the files with the most tests for it (by test name; a file can appear under several features).

Run: `python -m pytest -q tests/unit` (all data goes to a temporary folder, see `conftest.py`).

- **Sign-in, sessions, roles, CSRF, security headers:** `test_temporary_password.py` (all), `tests/e2e/test_temporary_password.py`, `test_app.py` (3), `test_audit_p0.py` (3), `test_audit_p1_backend.py` (3), `test_demo.py` (2), `test_r5.py` (2), `test_r6_features.py` (2), `test_r22.py` (1), `test_r23.py` (1), `test_protect_signin.py` (all: passwords, sign-out, a changed or deactivated account)
- **Several cards on one photo or page:** `test_multicard.py` (all), `test_r18.py` (3), `tests/e2e/test_several_cards.py`
- **Turned, blurred and small photos:** `test_turned_photos.py` (all), `tests/e2e/test_blurred_photo.py`
- **Uploads, scan jobs, cancel, recovery, PDF/HEIC:** `test_queue_server.py` (38: closing, crashes, PDFs, try again, cancel, turns, the AI line after a restart), `test_r18.py` (11), `test_r20.py` (9), `test_audit_p1_backend.py` (5), `test_frontend_desktop.py` (3), `test_r21.py` (3), `test_r23.py` (3), `test_app.py` (2), `test_audit_p0.py` (2)
- **AI reads and fills the review form (AIFILL):** `test_queue_server.py` (the AI line after a restart), `test_aifill.py` (unit, stubbed model), `tests/e2e/test_aifill.py` (browser, stub model server)
- **AI helper: install, memory and disk, a crash, the proxy:** `test_ai_helper.py` (stand-in servers and programs, no model), `test_packaging_ai_key.py` (the key), `tests/e2e/test_helper_page.py` (the Admin page; cards the AI did not read)
- **Second readings** — `test_compare_front.py` covers photo matching, version checks and temporary suggestions. `test_review_suggestions.py`, `test_multilingual.py` and `test_card_factory.py` check the models, optional language packs and fictional data. See `tests/e2e/test_review_comparison.py` for the reviewer workflow.
- **Printed roles and contact codes** — `test_printed_roles.py` covers roles separated from a name, advertising copy and company domains. `test_qr_robustness.py` covers vCard extensions, ambiguous phone merges and the synthetic QR benchmark.
- **Paired photographs** — `test_paired_views.py` checks label coverage, file validation, exact lists, gains, losses and the three-photo comparison in `bench/eval_views.py`.
- **Recognition: OCR, parser, QR, AI merge:** `test_reading_rules.py` (55), `test_check_marks.py` (which fields get the "Check" mark), `test_r15_realcard_rules.py` (16), `test_accuracy_parser.py` (10), `test_r7.py` (10), `test_r10.py` (8), `test_r11.py` (8), `test_r8.py` (8), `test_plausibility.py` (7), `test_r6.py` (7)
- **Review: validation, misread blocks, confirm-correct:** `test_business_only.py` (cards that name no person: the tick, approving, exports, reading) and `tests/e2e/test_no_person.py`, `test_r23.py` (6), `test_r7.py` (6), `test_r16.py` (4), `test_r21.py` (4), `test_app.py` (3), `test_r11.py` (3), `test_r15ui.py` (3), `test_r20.py` (3)
- **Duplicates and look-alikes (in queue, CRM):** `test_mctrade_updates.py` (whose profile an update goes to, "add as new" as a person's choice, a contacts file that can't be read) and `tests/e2e/test_mctrade_people.py`, `test_contacts_match.py` (contacts, practice list, dry run), `test_dup_export.py` (9), `test_r15_realcard_rules.py` (11), `test_r11.py` (6), `test_r7.py` (6), `test_r10.py` (4), `test_r14.py` (4), `test_r5.py` (4), `test_r6.py` (4), `test_r13.py` (3)
- **Finding a card: search, filters, the needs admin badge, no names in the server log:** `test_search.py` (all), `tests/e2e/test_search.py`
- **Bulk actions, archive, undo:** `test_open_checks.py` (cards with an open Check: dry run, history, export, merge and back photo) and `tests/e2e/test_open_checks.py`, `test_archive_undo.py` (10), `test_dup_export.py` (1), `test_r14.py` (4), `test_r9.py` (3), `test_r13.py` (2), `test_r16.py` (2), `test_r5.py` (2), `test_audit_p1_backend.py` (1), `test_frontend_static.py` (1), `test_r11.py` (1), `test_protect_export.py` (what bulk approve skips, merges, what Undo leaves alone)
- **Exports (CSV, vCard, MC Trade Excel), sign-off, READ-ME:** `test_export_post.py` (all: a link starts no export) and `tests/e2e/test_save_export.py`, `test_dup_export.py` (8), `test_r8.py` (7), `test_r16.py` (4), `test_r7.py` (4), `test_r15ui.py` (3), `test_r17.py` (3), `test_r23.py` (3), `test_r5.py` (3), `test_r6.py` (3), `test_protect_export.py` (what is in a file, and what is not)
- **Privacy: delete on request, retention, tombstones, thumbnails:** `test_privacy.py` (all), `test_queue_server.py` (3: kept copies, unfinished uploads), `test_dup_export.py` (4), `test_audit_p0.py` (3), `test_audit_p1_backend.py` (3), `test_audit_merge.py` (2), `test_r5.py` (2), `test_r8.py` (2), `test_app.py` (1), `test_dm1.py` (1), `test_frontend_static.py` (1), `test_protect_delete.py` (all: the confirmation, exports after a merge, what the daily clean-up leaves alone)
- **Backups and restore:** `test_backups.py` (all), `test_recovery.py` (from the desktop app), `test_audit_p1_backend.py` (4), `test_r8.py` (2), `test_audit_p0.py` (1), `test_r15_realcard_rules.py` (1), `test_r7.py` (1), `test_r9.py` (1)
- **Phone mode:** `test_phone_pairing.py` (how long a code works, new codes), `test_identity.py` (4), `test_queue_server.py` (1: try again), `test_r6_features.py` (4), `test_r9.py` (2), `test_audit_p1_backend.py` (1), `test_r13.py` (1), `test_r15ui.py` (1), `test_r16.py` (1), `test_r18.py` (1), `test_r6.py` (1)
- **Admin settings, users, audit log:** `test_identity.py` (who owns what, command-line reset and list), `test_audit_p1_backend.py` (3), `test_r15ui.py` (2), `test_audit_p0.py` (1), `test_demo.py` (1), `test_dm1.py` (1), `test_r16.py` (1), `test_r17.py` (1), `test_r22.py` (1)
- **Demo mode:** `test_demo.py` (all; also: a folder in use, the login after the demo), `test_identity.py` (2), `test_audit_p1_backend.py` (2), `test_desktop_v021.py` (1)
- **Desktop app, launcher, packaging, CI:** `test_recovery.py` (the window "Backups and passwords", also `tests/e2e/test_recovery_window.py`; the daily version check), `test_audit_p1_backend.py` (4), `test_packaging_files.py` (what the build files say), `test_packaging_scripts.py` (the macOS check, the weekly security check and the start scripts, run for real), `test_r15ui.py` (3), `test_app.py` (2), `test_desktop_v021.py` (2), `test_r24.py` (2), `test_r5.py` (2), `test_r6.py` (2)
- **Database version, upgrades, a database from a newer app:** `test_schema.py` (also: sign in, approve, export and delete with the oldest layout)
- **Review and pilot accuracy** — `test_review_quality.py`, `test_selective_ai.py`, `test_reader_threads.py` and the browser checks in `tests/e2e/test_quality_tab.py`, `tests/e2e/test_reading_report.py` and `tests/e2e/test_open_checks.py`.
- **Frontend static checks:** `test_desktop_v021.py` (3), `test_frontend_static.py` (2), `test_r8.py` (1)
- **Front page and documents (links, anchors, pictures, accuracy figures in one place):** `test_front_page.py`
- **Guides, help pages, privacy texts, licence notices (the texts match the app):** `test_guides.py`
- **Speed with thousands of cards (reads and SQL work per request, one shared copy of the cards, event loop, photo limit):** `test_speed.py` (22)
- **Odd input and trust boundaries (bad characters, slow patterns, size limits, desktop bridge, proxies, audit download, file rights):** `test_input_safety.py` and `tests/e2e/test_v049_export_check.py`
- **Untangled knots (one test per knot, see docs/knots.md):** `test_knots.py`, `test_ui_split.py` (the files split out of `ui.py`: every name they use there exists, and is used through it)
- **Small follow-ups of the 2026-12 reviews (free memory, command-line user list, role change, PDF pages, file handles, Undo text, serve.sh):** `test_followups_2026_12.py`

## Other test layers

Install the test tools once: `pip install -r requirements.lock.txt -r requirements-dev.txt` (exact pins, see the file).

- **Parser properties (Hypothesis):** `tests/unit/test_props_parser.py`, part of the unit run. Any text: the parser never
  crashes, returns the same shape, is deterministic and never invents an email or phone; generated cards: the planted
  email and phone are found. Reproducible (`derandomize=True`), no example database written.
- **API fuzzing (Schemathesis):** `python -m pytest -q tests/api` (~1.5 min). Every operation of the app's OpenAPI,
  in-process, signed in as an admin with the CSRF header; any 5xx fails. The few excluded operations and why are listed
  at the top of `tests/api/test_fuzz_api.py`; every 500 it found has a plain test in `tests/unit/test_fuzz_regressions.py`.
- **Reading score:** the three accuracy gates of CI (`bench/README.md`). The scoring itself, its limits and the Chamber's own
  test cards: `tests/unit/test_reading_score.py` (13), `test_accuracy_bench.py` (4), `test_extract_eval_set.py` (7).
- **Browser end-to-end (Playwright, Chromium):** `python -m playwright install chromium` once, then
  `python -m pytest -q tests/e2e` (~1 min; needs Tesseract). Starts the real app on a free port with a temp data folder:
  first-run admin, scan a photo, review/edit/approve, CSV export; a reviewer can't open Admin; J/K/A keys; no console errors. CI runs those three (`test_flows.py`) in WebKit too: `python -m playwright install webkit`, then
  `GAC_E2E_BROWSER=webkit python -m pytest -q tests/e2e/test_flows.py`. `test_while_working.py`: the pages on a slow or failing
  network (reload and update during an upload, leaving a card during Approve, lost and late answers, a phone's code ending). `test_merge_bulk_phone.py`: which value a merge keeps, Undo, Reject for
  several cards, and connecting a phone from the Scan page.
- **Accessibility:** `tests/e2e/test_accessibility.py`: axe-core (WCAG 2.2 A and AA) on the main screens in the light and the
  dark theme, and keyboard, focus, field errors and sizes; the colours of the theme as pairs: `test_v04_screens.py`
