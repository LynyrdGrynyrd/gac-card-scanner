# Knots (2026-12-15)

A pass over the code for leaky abstractions, copies that drifted apart, workarounds left in place and empty wrappers.
The work is on branch `refactor/untangle-knots`, one commit per knot, not pushed or merged. Line numbers point at `main`
before the pass (6a3996a). The wiring diagram, with every knot's status, is [knots.html](knots.html).

Each knot was gated before its commit: ruff with CI's rules, `compileall`, the launcher smoke test and `tests/unit`.
Knots 2, 3, 5, 6, 7, 10, 11, 12 and 13 also ran the API fuzz, and knots 3, 5, 6, 7, 12 and 13 the browser tests. Knots 5,
10, 12 and 13 also ran both accuracy gates and a diff of recognition output on 57 test cards, which had to match byte for
byte. The last gate (knot 5) ran all of these.

## Fixed
| # | Knot | What changed | Test |
|---|------|--------------|------|
| 1 | `mctrade-dryrun/dryrun.py:133` read `NeedsAttention`, a column the export has called `Check` since v0.3.0, so a card approved anyway was never NEEDS REVIEW in the dry run | Reads `Check`, falls back to `NeedsAttention` for old files. Follow-up (2026-12-25): it also finds the extra-columns CSV and the UPDATES file under the names the app gives since v0.4.6 (`NOT-FOR-IMPORT_…`, `IMPORT-ME-UPDATES_…`); until then it read no notes at all from a real download | `test_knots.py::test_dryrun_reads_the_check_column`, `test_dryrun_finds_the_companions_under_the_names_the_app_gives` |
| 2 | `app/main.py:80` read memory from `/proc` only, so on the Windows and macOS apps the memory guard never fired and `/health` showed `rss_mb: null` | Uses `reader._rss_mb`, which reads memory on all three (your OK, 2026-12-15) | `test_health_reports_memory_on_every_system` |
| 3 | `app/ui.py:1009` cached the contacts same-name hint under `id(list)` without holding the list, so a new list could reuse a freed id and get names from a removed contacts file | `_crm_names()` holds the list and compares it by identity, as `_crm_index` does | `test_contacts_name_hint_follows_the_loaded_list` |
| 5 | Names keyed four ways (`exporting.py:211`, `mctrade_export.py:156`, `ui.py:311`, `mctrade_sync.py:27`): José matched Jose in some checks only, Łukasz lost its ł in two, and a name in Chinese had no name at all in the MC Trade match | One key, `mctrade_sync.name_key` (your OK, 2026-12-15). Old export records are read as they are, with their stored file's keys added, and looked up by the old form once that file is gone; delete on request also finds the old forms | `test_one_name_key`, `test_plain_names_keep_their_keys`, `test_letters_without_a_separate_accent_still_stop_the_second_approve`, `test_old_export_record_finds_a_cut_short_name_through_its_file`, `test_old_export_record_is_still_found_after_its_file_expired`, `test_delete_on_request_removes_old_form_keys` |
| 6 | `app/main.py:98` started the memory watcher on import and reset `ui`'s private caches | Starts once from serving; `ui.drop_caches()` owns the reset | `test_importing_main_starts_no_memory_watcher_and_ui_drops_its_own_caches` |
| 7 | Browser `core/api.js:5` imported the Scan page and `core/store.js:4` the Review page, a loop through every page | Pages register their part with core (`onSignInLost`, `onDraftVals`); core imports only core | `test_browser_core_imports_no_page`, `tests/e2e/test_knots.py` |
| 10 | 18 names in 7 files that nothing calls, kept "for callers" | Deleted after a search of the whole checkout | the gates; recognition output unchanged |
| 11 | `app/privacy.py:111,237` cleared `exporting`'s caches and pruned `phone`'s throttle table by reaching into them | `exporting.forget_people()` and `phone.prune_bad()` | `test_privacy_clears_export_and_phone_state_through_their_owners` |
| 12 | Conditions switched on or off for good: `if True:` (`ui.py:923,927,936`, `exporting.py:760`), `and False` / `or True` (`parser.py:100,228,438`) | Dead parts deleted, blocks dedented | `test_no_switched_off_conditions`; recognition output unchanged |
| 13 | `app/mctrade_export.py:258` turned old `crm_profile`/`crm_exact` callbacks into a `crm_look` for two tests only | Those tests pass `crm_look`; adapter and parameters deleted | the two `test_r6.py` tests |

Knot 7's first gate run failed two browser tests, both new ones: one scanned a photo that a later test also scans (the
second scan became a look-alike and blocked that test's Approve), and one cleared the cookies before setting up the waiting
photo, so a background request sent the page to /login. Both were fixed in the tests, and the whole browser suite then passed.

Together the fixes take 38 lines out of the app (134 added, 172 deleted) and add 209 lines of tests. The diagram keeps the same
272 feature-to-file lines: every knot sat inside files the features already touched.

## Knot 5: acceptance criteria (written before the change, 2026-12-15)
The owner chose to unify the name keys and to translate old export records when they are read, with no stored data changed.
1. One name key, `mctrade_sync.name_key`: accents folded (José = Jose), case, punctuation and spacing ignored (Straße =
   Strasse, O'Brien = OBrien), letters of every script and digits kept (two Chinese names stay different). Changed on
   2026-12-25: letters that are not a plain letter plus an accent (ł, ø, đ, ð, þ, æ, œ, ı, ħ) get their plain spelling too
   (Łukasz = Lukasz). As first written, Łukasz kept its ł, and Søren and Soren Hansen at one company were no longer
   look-alikes, so both could be approved without a question.
2. Every "same person" name check uses it: the stored export keys (without spaces), the export's row merging, the MC Trade
   name checks and the same-name hints. `mctrade_export._nm` and `mctrade_sync._nname` are gone.
3. Plain names (ASCII letters) give byte-identical keys before and after, checked on every name in `tests/ground_truth.json`
   and `tests/synth2_gt.json`, so "already exported" stays as it was for them.
4. Old export records are not rewritten. When read, their keys are translated as before, and the keys of their stored file
   are added while the file exists, so a person whose name the old key cut short (Łukasz Nowak) is found as exported. Once
   the file is gone, a card is also looked up by the key older versions wrote for its name (added 2026-12-25).
5. Delete on request still removes the person's keys from export records, in the old form as well as the new.
6. All gates pass; recognition output is unchanged (recognition does not use these keys).

Result: all six hold. Each of the four knot 5 tests failed with its part of the fix taken out, and the full gate passed.
The limit noted here at first (once a record's stored file is gone, after 30 days by default, a name like Łukasz in it was
matched by email only) was removed on 2026-12-25: `test_old_export_record_is_still_found_after_its_file_expired`. What is
left is what the old key never held: in such a record, Łukasz is not found from a second card that says Lukasz, and a name
with no a-z letters at all (王伟) is matched by email only.

## Rolled back
None.

## Left out
| # | Knot | Why |
|---|------|-----|
| 4 | Two CSRF token makers: `app/auth.py:168` (plain SHA-256) and `app/phone.py:38` (HMAC with a server key) | You chose to leave it (2026-12-15): unifying changes sign-in code and the token every open page holds. The web token is safe as it is: it is a hash of a random 256-bit session token that only the HttpOnly session cookie holds |
| 8 | Split modules call `ui`'s private names (`U._kept` and others; `ui.py:3302` re-exports them) | CLAUDE.md prescribes this layout; changing it is your call |
| 9 | Web-domain stripping written three ways in four places (`plausibility.py:141`, `consistency.py:23`, `postfix.py:15`, `ui.py:2898`); only `plausibility` handles a dotless "www" | One helper changes recognition output, and the parser and OCR are frozen (2026-11-20) |
| 14 | Identical helpers: `ui._lev` = `postfix._ed`; `_n` in `merge.py`, `postfix.py`, `surecheck.py` | Not worth it: the copies still match, and sharing them means importing another module's private helper (knot 8's problem). `plausibility._lev` is a different function. |

## Not checked
- Callers outside this checkout, such as the pilot's copy or offline scripts. The deleted `formats.expand_safe` ("offline
  tools") and `surecheck.apply_cached` ("benchmark helper") said they had such callers; nothing in this checkout calls them.
- Windows, Linux and Python 3.12. CI runs those, and nothing was pushed.
- Knot 5 against a real database: no older export records were at hand, so the tests build them by hand.

## Noticed, not changed
- `ui._s` (the plural helper) has no test: a deliberately broken plural passed all unit tests. Changed since (2026-12): it
  has one, `test_identity.py::test_one_card_two_cards`.
- `ui/toast.js` imports `header.js`, another upward import in the browser code; it causes no failure today.
  Changed since (2026-12): the header registers its Undo with the message (`onCardUndo`), as the pages do with core.
- `mctrade-dryrun/dryrun.py:36` keeps its own name rule (`nname`). The dry run is a stand-alone tool that does not import
  the app, so it was left as it is. Changed since (2026-12): it uses the app's name and nickname rule, because its own one
  dropped every letter outside a-z and answered differently from the review page.

## Next run
No knot was rolled back, so nothing restarts. What is left waits on you: 9 when the parser and OCR freeze ends, 8 if the
layout rule changes, and 4 if you change your mind. 14 is not worth doing.
