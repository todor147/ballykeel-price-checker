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

## AI mistakes caught

1. Planning session: the planner agent wrote the expected preview counts for uploading `parts_sample.csv` against the seeded catalogue as "2 changed and 4 skipped". Claude checked the planner's output by working through the files row by row and found the correct figures are 0 new, 3 changed, 1 unchanged and 3 skipped (lines 2, 7, 8). PLAN.md was corrected before the build started, and test T-U9 asserts exact counts so a wrong number would fail.
2. Scaffold step: the build brief reconstructed `parts_sample.csv` from PLAN.md's expected results because the brief's file was not in the folder, and guessed line 8's price as 4850.00. It was caught by checking against the brief's real file (52.00) and fixed before any commit used it (it was never committed with the wrong value).

## Build progress

- Step 0 (scaffold, sample data, venv): done.
- Step 1 (core/pricing.py + tests): done, 14 tests green.
- Step 2 (core/csv_import.py + tests): done. Sample file gives the 4 expected rows and skipped lines 2, 7, 8; parts_bad_rows.csv gives 3 valid, 14 skipped, 1 blank.
- Step 3 (core/catalogue_diff.py + tests): done. 73 tests green in total.
- Step 4 (app factory, db, auth, seed, base templates, CSS, test_auth): done. A placeholder `garage.prices` route exists until step 5. The full stylesheet and favicon were written in this step because base.html needs them.
- Step 5 (parts search, garage /prices page, test_search S1-S8, test_isolation I1-I4, I6-I8): done. I5 is written for all staff URLs in the plan but each case skips until the staff blueprint exists (step 6). 98 passed, 9 skipped. Two test-writing slips fixed while building (wrong escaped apostrophe form in two assertions); the application code needed no fix, so nothing is logged under AI mistakes.
