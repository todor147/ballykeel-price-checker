# Submission note

## What I built

A local web app for Ballykeel Motor Factors, in Python, Flask and SQLite. Staff upload a parts CSV and see a preview with new, changed, removed and skipped rows before anything is applied. Warnings must be ticked, bad rows are reported by line, and the latest change can be undone. Garages log in and see their own discounted price (10%, 15% or 20% off list, ex VAT) and exact stock. A garage cannot see another's prices. There are 142 passing tests, and the code is split into core, data and web layers. Setup and demo steps are in the README.

## Next steps

- Host it with HTTPS and set up backups. Turn on secure cookies at that point.
- Password reset, and staff-managed garage accounts instead of seeded ones.
- An inc-VAT view.
- Multi-step restore, so older uploads can be undone, and pruning of old snapshots.
- Discount rates editable in the app instead of in code.
- Login lockout after repeated wrong passwords.
- An independent security check before real use.

## One real AI mistake, and how it was caught

The CSV parser was written without strict quote handling. A single unterminated quote in a file swallowed every later row into one record, and those rows vanished without being reported. In replace mode those parts would have been deleted from the catalogue. The plan, the code and 73 passing tests all missed it. A separate validator agent found it by hand-testing malformed files. It was fixed with `strict=True`, so a broken quote now rejects the whole file with the line number, and a regression test now guards it. The planner also got the expected sample counts wrong (2 changed and 4 skipped, instead of 0 new, 3 changed, 1 unchanged and 3 skipped). Claude caught it when checking the planner's figures against the files row by row, before the build started.

## Key prompts

1. Interview me fully about the brief before writing any plan.
2. A planner brief built from my answers: Flask, SQLite and pytest, local only, skip and report bad rows, preview then confirm then undo, exact stock, seeded garages.
3. Implement PLAN.md milestone by milestone through implementer, validator and reviewer agents, keeping pytest green.
