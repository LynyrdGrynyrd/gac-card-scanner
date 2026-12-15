# Knots (2026-12-15)

A pass over the code for leaky abstractions, copies that drifted apart, workarounds left in place and empty wrappers.
The work is on branch `refactor/untangle-knots`, one commit per knot, not pushed or merged. Line numbers point at `main`
before the pass (6a3996a). The wiring diagram, with every knot's status, is [knots.html](knots.html).

Each knot was gated before its commit: ruff with CI's rules, `compileall`, the launcher smoke test and `tests/unit`.
Knots 3, 6, 7, 10, 11, 12 and 13 also ran the API fuzz, and knots 3, 6, 7, 12 and 13 the browser tests. Knots 10, 12 and
13 also ran both accuracy gates and a diff of recognition output on 57 test cards, which had to match byte for byte. The
last gate (knot 13, commit 31601e9) ran all of these.

## Fixed
| # | Knot | What changed | Test |
|---|------|--------------|------|
| 1 | `mctrade-dryrun/dryrun.py:133` read `NeedsAttention`, a column the export has called `Check` since v0.3.0, so a card approved anyway was never NEEDS REVIEW in the dry run | Reads `Check`, falls back to `NeedsAttention` for old files | `test_knots.py::test_dryrun_reads_the_check_column` |
| 3 | `app/ui.py:1009` cached the contacts same-name hint under `id(list)` without holding the list, so a new list could reuse a freed id and get names from a removed contacts file | `_crm_names()` holds the list and compares it by identity, as `_crm_index` does | `test_contacts_name_hint_follows_the_loaded_list` |
| 6 | `app/main.py:98` started the memory watcher on import and reset `ui`'s private caches | Starts once from serving; `ui.drop_caches()` owns the reset | `test_importing_main_starts_no_memory_watcher_and_ui_drops_its_own_caches` |
| 7 | Browser `core/api.js:5` imported the Scan page and `core/store.js:4` the Review page, a loop through every page | Pages register their part with core (`onSignInLost`, `onDraftVals`); core imports only core | `test_browser_core_imports_no_page`, `tests/e2e/test_knots.py` |
| 10 | 18 names in 7 files that nothing calls, kept "for callers" | Deleted after a search of the whole checkout | the gates; recognition output unchanged |
| 11 | `app/privacy.py:111,237` cleared `exporting`'s caches and pruned `phone`'s throttle table by reaching into them | `exporting.forget_people()` and `phone.prune_bad()` | `test_privacy_clears_export_and_phone_state_through_their_owners` |
| 12 | Conditions switched on or off for good: `if True:` (`ui.py:923,927,936`, `exporting.py:760`), `and False` / `or True` (`parser.py:100,228,438`) | Dead parts deleted, blocks dedented | `test_no_switched_off_conditions`; recognition output unchanged |
| 13 | `app/mctrade_export.py:258` turned old `crm_profile`/`crm_exact` callbacks into a `crm_look` for two tests only | Those tests pass `crm_look`; adapter and parameters deleted | the two `test_r6.py` tests |

Knot 7's first gate run failed two browser tests, both new ones: one scanned a photo that a later test also scans (the
second scan became a look-alike and blocked that test's Approve), and one cleared the cookies before setting up the waiting
photo, so a background request sent the page to /login. Both were fixed in the tests, and the whole browser suite then passed.

Together the fixes take 48 lines out of the app (84 added, 132 deleted) and add 125 lines of tests. The diagram keeps the same
272 feature-to-file lines: every knot sat inside files the features already touched.

## Rolled back
None.

## Left out
| # | Knot | Why |
|---|------|-----|
| 2 | `app/main.py:80` reads memory from `/proc` only, so on the Windows and macOS apps the memory guard never fires and `/health` shows `rss_mb: null`; `reader._rss_mb` (`reader.py:103`) already handles all three | Needs your OK: the fix turns the guard on there and changes `/health` `rss_mb` from null to a number |
| 4 | Two CSRF token makers: `app/auth.py:168` (plain SHA-256) and `app/phone.py:38` (HMAC with a server key) | Needs your OK: it changes sign-in code and the token every open page holds. The web token is safe as it is: it is a hash of a random 256-bit session token that only the HttpOnly session cookie holds |
| 5 | Person keys built four ways (`exporting.py:211`, `mctrade_export.py:156`, `ui.py:311`, `mctrade_sync.py:27`) | Needs your OK: export records store these keys, so one key changes what earlier exports match |
| 8 | Split modules call `ui`'s private names (`U._kept` and others; `ui.py:3302` re-exports them) | CLAUDE.md prescribes this layout; changing it is your call |
| 9 | Web-domain stripping written three ways in four places (`plausibility.py:141`, `consistency.py:23`, `postfix.py:15`, `ui.py:2898`); only `plausibility` handles a dotless "www" | One helper changes recognition output, and the parser and OCR are frozen (2026-11-20) |
| 14 | Identical helpers: `ui._lev` = `postfix._ed`; `_n` in `merge.py`, `postfix.py`, `surecheck.py` | Not worth it: the copies still match, and sharing them means importing another module's private helper (knot 8's problem). `plausibility._lev` is a different function. |

## Not checked
- Callers outside this checkout, such as the pilot's copy or offline scripts. The deleted `formats.expand_safe` ("offline
  tools") and `surecheck.apply_cached` ("benchmark helper") said they had such callers; nothing in this checkout calls them.
- Windows, Linux and Python 3.12. CI runs those, and nothing was pushed.

## Noticed, not changed
- `ui._s` (the plural helper) has no test: a deliberately broken plural passed all unit tests.
- `ui/toast.js` imports `header.js`, another upward import in the browser code; it causes no failure today.

## Next run
No knot was rolled back. Start with the knots that wait on a decision: 2, 4, 5 and 9, and 8 if the layout rule changes.
