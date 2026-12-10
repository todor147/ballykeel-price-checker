# BUILD_LOG

## Prompts

1. The user asked Claude to interview them fully about the brief before writing any plan.
2. The planner brief, built from the interview answers: stack Flask + SQLite + Jinja + pytest, local only, skip-and-report bad rows, preview/confirm/undo uploads, exact stock, seeded garages, mobile-first trade-counter UI, Claude drafts docs and the user edits.
3. The build brief: implement PLAN.md milestone by milestone through implementer, validator and reviewer agents, keeping pytest green.

## Decisions

The full reasoning is in PLAN.md section 11. In brief:

1. Garages see list price as well as their own price.
2. Prices shown ex VAT only.
3. Discount percentages live in code, not the DB.
4. Discount per unit price, rounded half up with Decimal; money stored as integer cents.
5. Part numbers trimmed and upper-cased.
6. Identical duplicate rows imported once; conflicting duplicates skip all copies.
7. Price of zero rejected, zero stock allowed; leading euro sign accepted; thousands separators and over 2 decimals rejected.
8. Column order free, headers normalised, extra columns ignored with a note, blank rows ignored.
9. A file with zero valid rows is rejected outright.
10. In replace mode, parts named in skipped rows are kept unchanged.
11. Mode radio has no default and can be changed on the preview.
12. Warnings need an explicit tick before confirming.
13. Single-step undo backed by full snapshots.
14. Stale previews detected by catalogue version; double submits by pending-status check in one transaction.
15. Staff cannot open the garage price page; garages get 403 on staff pages.
16. Login by email, no `next` redirect, 8 hour session.
17. Search needs 2+ characters, matches all words, shows at most 50 results.
18. Login lockout is a stretch goal.
19. Seed imports the demo catalogue through the normal upload code.
20. Limits: 2 MB per file, 20,000 rows.
21. Extends decision 13 (same aim as decision 9: no action may empty the catalogue): the seed import (upload 1) can't be undone, because its snapshot is empty and restoring it would leave the catalogue with no parts. The undo button is hidden for it and the undo route refuses with a clear message. Staff upload a corrected file instead.
22. Discount rates live in the DB, seeded 10/15/20. Supersedes 3.
23. Rates are whole numbers 0 to 50, not decreasing Bronze to Silver to Gold. Each change writes an audit row and applies from the next request. Core pricing takes the percent as input.
24. Inc-VAT view via `?vat=inc` at 23%. VAT added to the rounded net unit price, rounded half up again. List price shown inc VAT too in that mode. Amends 2.
25. Part number search ignores `- . /` and spaces. Descriptions matched as typed.
26. Multi-step restore to before any applied upload that still has a snapshot. That upload and all later applied ones become rolled_back. Needs `seen_version` plus a tick; a restore can't itself be undone. Supersedes 13, keeps 21.
27. Only the latest 20 applied uploads keep snapshots (configurable). Pruned inside the apply transaction after the upload is marked applied. Pruned uploads can't be restored and the UI says why.
28. One confirm form per mode, each with its own `required` tick when that mode has warnings. Server check stays. Amends 11 and 12.
29. Lockout (supersedes 18): 5 consecutive failures lock for 15 minutes; counter resets when the lock starts; attempts during a lock don't extend it; generic message; unknown emails not tracked.
30. Disabled logins get the generic message; an existing session ends on its next request.
31. Passwords 12 to 128 characters. Temp passwords 12 characters from an unambiguous alphabet, shown once, never flashed or stored. Must-change gate. `session_version` ends other sessions on change or reset. A wrong current password on the change page doesn't count toward lockout.
32. One login per garage (unique index). Staff actions audited in `account_events`. Staff accounts not managed in the UI.
33. Backups use the SQLite backup API into `~/ballykeel-backups` by default. Restore checks the schema version and saves a safety copy first. Stop the app first.
34. No migrations. `PRAGMA user_version = 2`; reseed after upgrade.
35. A search word needs at least 2 characters once the separators are removed before the punctuation-free part number match is used, so typing "b-" matches only literal "b-" and not every part with a B in it (fix round A/B, VA1).
36. Changing a garage's login email does not end its live session. The session is tied to the user id, not the email, and staff can turn the login off or reset the password if they need to cut access (fix round A/B).

## AI mistakes caught

1. Planning session: the planner agent wrote the expected preview counts for uploading `parts_sample.csv` against the seeded catalogue as "2 changed and 4 skipped". Claude checked the planner's output by working through the files row by row and found the correct figures are 0 new, 3 changed, 1 unchanged and 3 skipped (lines 2, 7, 8). PLAN.md was corrected before the build started, and test T-U9 asserts exact counts so a wrong number would fail.
2. Scaffold step: the build brief reconstructed `parts_sample.csv` from PLAN.md's expected results because the brief's file was not in the folder, and guessed line 8's price as 4850.00. It was caught by checking against the brief's real file (52.00) and fixed before any commit used it (it was never committed with the wrong value).
3. CSV parser, unterminated quote (found by the validator agent, not by tests). The parser was written without strict quote handling. The plan, the implementation and 73 passing tests all missed it. The validator agent found it by hand-testing a file with one unterminated quote: the open quote swallowed every following line into a single record, so later rows vanished without being reported. In replace mode those parts would then have been deleted from the catalogue, and the "kept because skipped" protection could not help because their part numbers were never parsed. Fixed with `csv.reader(..., strict=True)` (a broken quote now rejects the whole file with the line number) plus regression tests, including one checking that a legitimate inch mark in the middle of a field (`Wiper blade 24" inch`) still parses.
4. CSV parser, smaller edge cases from the same validator pass. A UTF-8 BOM followed by non-UTF-8 bytes was decoded as cp1252 and the header became "ï»¿part_number"; the BOM is now stripped before the fallback. A blank first line gave the confusing error "Found: ."; it now says the first line is empty and lists the expected column names. Both have tests.
5. Step 5 test slip: two test assertions (S6 and I4) expected a raw apostrophe where Jinja autoescape outputs `&#39;`. The failing tests caught it and the test expectations were corrected. The app was right; the tests were wrong.
6. Preview race (found by the reviewer agent reading the code, not by tests). The staff preview worked out the diff first and read the catalogue version last. If another staff member applied or undid an upload in between, the page showed an old diff but carried the new version, so confirm could apply a diff nobody had seen. That broke the plan's claim that it stays correct with two staff at once. The version is now read first, so a change while the page is built makes confirm treat it as stale. A test (U6d) now covers this: it bumps the version in the middle of building the page and checks that confirm rejects it. The test fails if the version read is moved back after the diff.
7. Test gaps (found by the reviewer agent's mutation testing). The reviewer broke the code on purpose in four ways and 135 tests stayed green: ROLLBACK changed to COMMIT in the transaction helper, the version bump removed from undo, BEGIN IMMEDIATE changed to BEGIN, and the dummy password check removed from login. Tests were added for the first, second and fourth (a failed apply leaves nothing behind, an undo makes an open preview stale, an unknown email still runs one hash check). BEGIN IMMEDIATE is now covered by U7b, which uses two database connections at once.
8. An invisible BOM character (U+FEFF) was typed literally into csv_import.py and a test, so on screen the code read `name.replace("", "")`. It is now written as the escape `"\ufeff"`, and no other literal U+FEFF is left in the .py files.

## Build progress

- Step 0 (scaffold, sample data, venv): done.
- Step 1 (core/pricing.py + tests): done, 14 tests green.
- Step 2 (core/csv_import.py + tests): done. Sample file gives the 4 expected rows and skipped lines 2, 7, 8; parts_bad_rows.csv gives 3 valid, 14 skipped, 1 blank.
- Step 3 (core/catalogue_diff.py + tests): done. 73 tests green in total.
- Step 4 (app factory, db, auth, seed, base templates, CSS, test_auth): done. A placeholder `garage.prices` route exists until step 5. The full stylesheet and favicon were written in this step because base.html needs them.
- Step 5 (parts search, garage /prices page, test_search S1-S8, test_isolation I1-I4, I6-I8): done. I5 is written for all staff URLs in the plan but each case skips until the staff blueprint exists (step 6). 98 passed, 9 skipped. Two test-writing slips fixed while building (see AI mistakes caught, item 5).
- Failure-loop fixes for steps 0 to 3 (strict quote handling, BOM fallback, blank header line): done, 5 regression tests added.
- Step 6 (data/uploads.py, staff blueprint, upload/preview/confirm/discard/undo/history pages, seed-demo imports the catalogue, conftest uses the real import path, test_upload_flow U1-U13 plus a 200-row cap test and a 404 test, I5 now fully runs): done. 129 passed, 0 skipped. The garages page and level-change route were built in this step too, because I5 needs those URLs to exist; step 7 adds their tests. Four test-writing slips fixed while building (an escaped apostrophe in flash text, a wrong string replace in one assertion, and table cells matched without allowing for the template whitespace). The application code needed no fix.
- Step 7 (garages page, level change, audit list, test_staff_levels L1-L3): done. 135 passed, 0 skipped. The page and route itself landed in step 6 (see above); this step adds the tests and verifies them.
- Step 8 (UI pass): done. Header and staff nav share the content column; garage search is one row; garages page is a stacked list on phones and columns from 48rem; part numbers, dates and codes no longer wrap; history table has a minimum width; garage h1 is now "Find a part" with the garage name in the lede. Two test assertions updated for the new markup (class="pn" on part number cells, class="code" on account codes). Checked by rendering every page with the test client: every class used exists in style.css, and there is no style=, `<style`, `<script` or `|safe` in the templates. Then checked by the lead in the in-app browser at 375px and 1280px: garage search (Gold and Silver), the 5-word notice, staff dashboard, upload preview, history, garages page and the 403 page all render as designed, and logout then Back shows the login page.
- Small fixes: the garage page now says "Only the first 5 words were used." when a search has more than 5 words (test S9); seed_users_and_garages runs in one transaction (test checks a failure leaves no users or garages). 137 tests pass.
- Step 9 (README, docs/MARY_REPLY.md, whose body is 241 words including greeting and sign-off, docs/SUBMISSION_NOTE.md, humanizer pass, BUILD_LOG finalised): done. 137 tests pass. README steps checked from a clean clone in a fresh venv outside OneDrive: pip install, seed-demo, 137 tests at the time, and GET /login returned 200. That check ran the venv's python directly and did not exercise Activate.ps1.
- Review fixes: preview version order, atomicity and undo-staleness tests, dummy-hash test, plus small tidy-ups (one shared big-price-change rule, one last-change query, change_level returns the old level, named fields in the duplicate check, unused require_login removed). 141 tests pass.
- Final review fixes: truthful submission note, preview race test (U6d), words notice also shown when nothing matches, small tidy-ups. 142 tests pass.
- Follow-up changes: the seed import can't be undone (test U5 seed test, confirm message only offers Undo when it is possible), BEGIN IMMEDIATE test (U7b), and the unused `failed_logins` and `locked_until` columns plus their two helper functions removed because login lockout (S1) was not built. 145 tests pass. PLAN.md section 4 still describes the old `undoable_upload_id`, and PLAN.md sections 2 and 4 still show the lockout columns and helpers.
- Batch A (PLAN_V2.md section 2): punctuation-free part number search, staff Parts page, editable discount rates with an audit table and Rates page, inc-VAT view for garages, and the core pricing refactor (`net_price`, `add_vat`, `parse_rates`; `discount_percent` and `price_for_level` removed). The garages page level menu now shows the live rates. New tests for pricing, rates, VAT, staff parts, search and isolation.
- Batch B (PLAN_V2.md section 3): login lockout after 5 wrong passwords, self-service password change, a staff garage accounts screen (add a garage, edit details, turn a login off or on, unlock, reset to a temporary password), a forced password change after a reset, and sessions that end when a login is turned off or its password changes. The garage list and level routes moved to a new `staff_garages` blueprint. Only staff actions are audited in `account_events`; lockouts and self-service password changes are not.
- Batch C (PLAN_V2.md section 4): staff can now restore the catalogue to before any recent upload through one restore page (the old single-step undo route is gone and the dashboard Undo link goes to the same page), old saved catalogue copies are pruned after each apply (latest 20 by default), the preview has one confirm form per mode so only the form with warnings asks for a tick, and there are `backup-db`, `restore-db` and `prune-snapshots` commands. A rolled-back upload's detail page now says "Rolled back by" instead of "Undone by", because a restore can roll back several uploads at once. A seed import that is later pruned reads "removed to save space" instead of "would leave the catalogue empty", which is accurate but a small change from the plan's wording.
- Fix round A/B. Found by the validators (A and B) and by a live browser check at 375px and 1280px, all fixed here. Browser check: the staff Parts page hid most columns on a phone, so it now shows one card per part on narrow screens and the table from 48rem (LA1); the Rates link lost its current-page marker after a validation error, because the nav only knew the GET endpoint, and the same gap was fixed for a failed Upload (LA2); the Ex/Inc VAT links carried an empty `q=` (LA3); on a locked account the red "Turn login off" button came before Unlock, so Unlock is now first (LB1). Validator A: "b-" matched every part with a B (VA1); the rates check accepted Unicode digits (VA2); extra tests for escaping after squashing, the Bronze and Gold bad values, the ISO UTC audit time, `vat=INC` and HTML escaping on the Parts page (VA3, VA4). Validator B: a garage with no login showed "Disabled" and the text "None" and a Manage link that gave a 404, now "No login" with no email and no link (VB1); a database uniqueness failure that got past the pre-check gave a 500, now the normal duplicate message (VB2); turning a login off or on twice flashed success twice, now "No change" (VB3); the dummy password hash now uses the configured hash method and is made once per app (VB4); the temporary password page now reads as the plan says (VB6); many test gaps closed, including unit tests for `core/accounts.py` (VB5). Left for later rounds: the CSRF-enabled test suite (batch D), batch C item LC1, and the survivor mutant M12 (`random` instead of `secrets`), which is report-only. Honest note: the validator reports and the browser check found these, the original tests did not.
