# Submission note

Live demo: https://todor147.pythonanywhere.com (test logins are in the README)
Code: https://github.com/todor147/ballykeel-price-checker

## What I built

A Flask and SQLite web app. Staff upload a parts CSV and see a preview of new, changed, removed and skipped rows before anything is saved. Big changes need a ticked warning, and staff can put the catalogue back to how it was before any of the last 20 applied uploads, apart from the first import. Garages log in and see their own discounted price next to the list price, with the exact stock, ex or inc VAT. Staff also manage garage logins, move garages between the three price levels and set the discount rates. There are 547 automated tests.

## Calls I made where the brief was open

- A part number that appears twice with different values has both rows skipped and reported, so staff fix the file.
- Staff choose on each upload between replacing the whole catalogue and only adding and updating parts.
- Garages see the list price next to their own price, but never another level's price.
- Discounts are applied per unit and rounded half up to the cent.

## Next steps

- Real hosting with off-site backups and an independent security check.
- Password reset by email, and screens for staff accounts.
- Database migrations, so an upgrade doesn't need a reseed.

## One thing the AI got wrong

The CSV parser didn't handle quotes strictly. One unterminated quote swallowed every later row without reporting any of them, and in replace mode those parts would have been deleted. 73 passing tests missed it, and a separate validator agent found it by testing broken files by hand. A broken quote now rejects the file with its line number, and a test guards it. A second mistake was only caught on the live site: HEAD requests to three forms ran their form code without a CSRF check. That one is fixed and tested too.

## Key prompts

1. "Interview me fully before commencing this task."
2. Build PLAN.md milestone by milestone through implementer, validator and reviewer agents, keeping the tests green.
3. Deploy it and do a full live end-to-end check.
