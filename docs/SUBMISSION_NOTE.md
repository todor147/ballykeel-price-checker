# Submission note

## What I built

A web app for Ballykeel Motor Factors, in Python, Flask and SQLite. Staff upload a parts CSV and see a preview with new, changed, removed and skipped rows before anything is applied. Warnings must be ticked, bad rows are reported by line, and staff can put the catalogue back to how it was before any of the last 20 uploads. Garages log in and see their own discounted price and exact stock, ex VAT or inc VAT. A garage cannot see another's prices. Staff can change the discount rates, search parts with all three level prices, add garages, turn a login off, unlock it or reset its password. Logins lock for 15 minutes after 5 wrong passwords, and everyone can change their own password. There are commands to back up and restore the database.

The app is ready for HTTPS (secure cookies, HSTS, proxy header support and waitress), but it is not hosted. There are 520 tests (three POSIX-only tests are skipped on Windows), covering every line and branch of the app except one race-only guard, and `ruff check .` is clean. One long test walks through the whole journey with CSRF protection on. The code is split into core, data and web layers. Setup and demo steps are in the README.

## Next steps

- Host it behind a real HTTPS proxy and schedule the backups (the README has a Task Scheduler example). Copy backups off the machine.
- An independent security check before real use.
- IP-based rate limiting for logins, so nobody can keep an account locked.
- Password reset by email. Staff reset passwords by hand for now.
- Screens for managing staff accounts. There is one seeded staff login.
- Schema migrations. A new version currently means reseeding.

## One real AI mistake, and how it was caught

The CSV parser was written without strict quote handling. A single unterminated quote in a file swallowed every later row into one record, and those rows vanished without being reported. In replace mode those parts would have been deleted from the catalogue. The plan, the code and 73 passing tests all missed it. A separate validator agent found it by hand-testing malformed files. It was fixed with `strict=True`, so a broken quote now rejects the whole file with the line number, and a regression test now guards it. The planner also got the expected sample counts wrong (2 changed and 4 skipped, instead of 0 new, 3 changed, 1 unchanged and 3 skipped). Claude caught it when checking the planner's figures against the files row by row, before the build started. Later rounds had smaller ones in the same pattern, for example a test count of 346 in a report when the suite actually had 334; BUILD_LOG lists them.

## Key prompts

1. Interview me fully about the brief before writing any plan.
2. A planner brief built from my answers: Flask, SQLite and pytest, local only, skip and report bad rows, preview then confirm then undo, exact stock, seeded garages.
3. Implement PLAN.md milestone by milestone through implementer, validator and reviewer agents, keeping pytest green.
4. Extend it (PLAN_V2.md) in four batches: rates, VAT and search; accounts and lockout; restore, pruning and backups; then HTTPS readiness, linting, an end to end test and docs.
