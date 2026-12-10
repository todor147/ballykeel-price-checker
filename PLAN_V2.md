# PLAN v2: Ballykeel price checker extension (from v1-core, 6281a7c)

This plan extends `PLAN.md`. Where the two disagree, this one wins (mainly PLAN.md sections 2, 4 and 11). All PLAN.md architecture rules still apply.

## 0. Scope and refinements

Build S1 to S4, HTTPS readiness, backups, password change and reset, a staff garage accounts screen, an inc-VAT view, editable rates, snapshot pruning, ruff and a two-form confirm. Then an automated e2e test and a manual browser checklist.

Refinements to the brief:
1. Undo becomes restore, with one code path. The `/undo` route and `rollback_upload` go. Every undo or restore goes through a GET restore page, then a POST with `seen_version` and a required tick. The dashboard "Undo the last upload" panel links to that page.
2. A `session_version` column, bumped on any password change, compared on every request. Without it a staff reset leaves an attacker's session alive.
3. The preview's `?mode=` param is dropped. Order and highlight follow `upload.mode`.
4. Account management moves to a new blueprint `staff_garages` (prefix `/staff/garages`). The existing list and level routes move there with the same paths. Self-service password change is a separate `account` blueprint. Both have a blueprint-level guard.
5. Rates must not decrease from Bronze to Silver to Gold.
6. The temp password is never flashed. It is rendered only in the POST response (already `no-store`).

Migration stance: no migrations. `schema.sql` gets `PRAGMA user_version = 2`; `init-db` and `seed-demo` recreate the DB. README: "After pulling this version run `flask --app ballykeel seed-demo --yes` (or `init-db`). An older database will cause errors." `restore-db` refuses files whose `user_version` differs.

## 1. Final schema (`ballykeel/schema.sql`; batch in brackets)

```sql
PRAGMA user_version = 2;                                  -- [C]
DROP TABLE IF EXISTS account_events;                      -- [B]
DROP TABLE IF EXISTS rate_changes;                        -- [A]
DROP TABLE IF EXISTS discount_rates;                      -- [A]
-- existing DROPs unchanged after these

CREATE TABLE users (
  id                    INTEGER PRIMARY KEY,
  email                 TEXT NOT NULL UNIQUE,
  password_hash         TEXT NOT NULL,
  role                  TEXT NOT NULL CHECK (role IN ('staff','garage')),
  display_name          TEXT NOT NULL,
  garage_id             INTEGER REFERENCES garages(id),
  is_active             INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),             -- [B]
  must_change_password  INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0,1)),  -- [B]
  failed_logins         INTEGER NOT NULL DEFAULT 0 CHECK (failed_logins >= 0),             -- [B]
  locked_until          TEXT,                                                              -- [B] ISO UTC
  session_version       INTEGER NOT NULL DEFAULT 0,                                        -- [B]
  CHECK ((role = 'garage' AND garage_id IS NOT NULL) OR (role = 'staff' AND garage_id IS NULL))
);
CREATE UNIQUE INDEX users_one_login_per_garage ON users(garage_id) WHERE garage_id IS NOT NULL;  -- [B]

CREATE TABLE discount_rates (                                                            -- [A]
  level    TEXT PRIMARY KEY CHECK (level IN ('bronze','silver','gold')),
  percent  INTEGER NOT NULL CHECK (percent BETWEEN 0 AND 50)
);
INSERT INTO discount_rates (level, percent) VALUES ('bronze',10),('silver',15),('gold',20);

CREATE TABLE rate_changes (                                                              -- [A]
  id INTEGER PRIMARY KEY, level TEXT NOT NULL, old_percent INTEGER NOT NULL,
  new_percent INTEGER NOT NULL, changed_by INTEGER NOT NULL REFERENCES users(id),
  changed_at TEXT NOT NULL
);

CREATE TABLE account_events (                                                            -- [B]
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),        -- the login acted on
  action  TEXT NOT NULL CHECK (action IN ('created','details_changed','disabled','enabled','unlocked','password_reset')),
  details TEXT NOT NULL DEFAULT '',                     -- never contains a password
  done_by INTEGER NOT NULL REFERENCES users(id),
  done_at TEXT NOT NULL
);
-- uploads gains:                                                                        -- [C]
--   snapshot_pruned INTEGER NOT NULL DEFAULT 0 CHECK (snapshot_pruned IN (0,1))
```

Seed: `seed-demo` unchanged; rates come from `schema.sql`; demo logins keep `must_change_password = 0`. Conftest sets `BACKUP_DIR = tmp_path/"backups"`.

Audit trail: three narrow tables in the `level_changes` pattern: `level_changes`, `rate_changes`, `account_events`. Only staff actions are logged; lockouts and self-service password changes are not (BUILD_LOG says so).

## 2. Batch A: S3 search, S2 staff parts, editable rates, inc-VAT

### A1. Core pricing (`ballykeel/core/pricing.py`)
Remove `discount_percent` and `price_for_level`. Add:
```python
LEVELS = ("bronze", "silver", "gold"); LEVEL_LABELS = {...}
DEFAULT_RATES = {"bronze": 10, "silver": 15, "gold": 20}   # must equal schema.sql seed
MIN_RATE, MAX_RATE = 0, 50
VAT_PERCENT = 23                                            # Irish standard rate
def net_price(list_price_cents: int, percent_off: int) -> int   # ValueError unless 0 <= percent_off <= 100
def add_vat(net_cents: int, vat_percent: int = VAT_PERCENT) -> int
def parse_rates(form: Mapping[str, str]) -> tuple[dict[str, int], list[str]]
def format_eur(cents: int) -> str                           # unchanged
```
Rounding rule: discount the unit list price, round half up to the cent (the net). Add VAT to that rounded net and round half up again. Decimal throughout. `add_vat(net_price(104, 10)) == 116` (rounding once from list gives 115).

`parse_rates` strips each value, requires `^\d{1,2}$` and 0..50. Bad field: "{Label}: enter a whole number from 0 to 50." If any field is bad, return early. Order violated: "Silver must be at least Bronze, and Gold at least Silver." Equal values allowed.

### A2. Data
- New `data/rates.py`: `get_rates(db) -> dict[str,int]`; `update_rates(db, new, staff_user_id) -> list[tuple[str,int,int]]` (one `transaction()`, one UPDATE plus one `rate_changes` row per changed level, returns (level, old, new)); `recent_rate_changes(db, limit=20)` joined to staff name.
- `data/users.get_session_user`: `LEFT JOIN discount_rates r ON r.level = g.price_level`, select `r.percent AS discount_percent`.

### A3. S3 search (`data/parts.py`)
```python
SQUASH_CHARS = ("-", " ", ".", "/")
_SQUASHED_PN = "REPLACE(REPLACE(REPLACE(REPLACE(part_number,'-',''),' ',''),'.',''),'/','')"  # constant SQL text
def squash(text: str) -> str
```
- Per term: `(part_number LIKE ? ESCAPE '\' OR description LIKE ? ESCAPE '\' OR <_SQUASHED_PN> LIKE ? ESCAPE '\')`. Third pattern is `%` + `_like_escape(squash(term))` + `%`. Squash first, then escape. If `squash(term)` is empty, leave out the third clause.
- Ordering: `CASE WHEN <_SQUASHED_PN> = ? THEN 0 WHEN <_SQUASHED_PN> LIKE ? ESCAPE '\' THEN 1 ELSE 2 END, part_number` with params `squash(query).upper()` and its escaped prefix pattern.
- 2-char minimum (on the normalised query), 5 terms and limit unchanged.

### A4. Garage view (`web/garage.py`, `garage/prices.html`)
- `vat = request.args.get("vat") == "inc"`; any other value means ex VAT. Percent from `g.user["discount_percent"]`.
- In inc mode both ticket and list price are inc VAT.
- Labels: ticket "ex VAT" / "inc VAT"; list "List €48.50" / "List €59.66 inc VAT"; lede "{Level} account: {p}% off list. Prices ex VAT." / "... Prices include VAT at 23%."
- Toggle: `<p class="vat-toggle">` with links "Ex VAT" and "Inc VAT" via `url_for('garage.prices', q=q, vat=...)`; current one has `aria-current="true"`.
- Search form carries `<input type="hidden" name="vat" value="inc">` in inc mode.
- GET param: stateless, no new POST route, isolation tests stay plain GETs.

### A5. Staff parts (S2) and rates (`web/staff.py`)
| Method | Path | Behaviour |
|---|---|---|
| GET | `/staff/parts?q=` | Same states and messages as garage page. Table: Part no, Description, Stock, List, "Bronze (10%)", "Silver (15%)", "Gold (20%)" using current rates. Lede "All prices ex VAT." |
| GET | `/staff/rates` | Three `type="number" min=0 max=50 step=1 required` inputs labelled "Bronze (% off list)" etc., plus "Recent rate changes" table |
| POST | `/staff/rates` | `parse_rates`. Errors: re-render with posted values, 400, nothing changed. No change: flash "No change". Otherwise flash "Discount rates saved. Silver 15% to 17%." (several joined with "; ") and redirect |

Garages page level `<select>` uses DB rates: "Silver (17% off)". Staff nav gains "Parts" and "Rates". New templates `staff/parts.html`, `staff/rates.html`. CSS adds `.vat-toggle` only.

### A6. Tests
- `test_pricing.py`: P1 to P3, P5 kept using `net_price(list, DEFAULT_RATES[level])`. P4 `net_price(1000, 101)` and `(1000, -1)` raise. P6 `add_vat`: 4365->5369, 4123->5071, 3880->4772, 4850->5966, 1->1, 5->6. P7 float traps: `add_vat(150) == 185`, `add_vat(350) == 431`. P8 `add_vat(net_price(104, 10)) == 116`. P9 `parse_rates`: valid, " 12 ", "", "abc", "12.5", "-1", "51", order violation, equal values, bounds 0 and 50.
- `test_rates.py`: R1 after init `get_rates == DEFAULT_RATES`. R2 inserting 51 raises IntegrityError. R3 POST silver 17: exact flash, audit row (level, 15, 17, staff id, timestamp), row shows on page. R4 invalid: 400, unchanged, no audit. R5 same values: "No change", no audit. R6 logged-in silver garage sees "17% off list" and €40.26 for BRK-1042 next request. R7 garages page shows "Silver (17% off)". R8 `update_rates(db, {"bronze": 11, "silver": 99, "gold": 20}, 1)` raises IntegrityError; bronze still 10, no audit rows.
- `test_vat.py`: V1 default silver €41.23 "ex VAT". V2 `?vat=inc`: €50.71, "List €59.66 inc VAT", "include VAT at 23%", no €41.23 or €48.50. V3 per level inc: Bronze €53.69, Silver €50.71, Gold €47.72, none of the other five ex or inc prices. V4 `?vat=inc&level=gold&garage_id=3` own price. V5 hidden vat input present, toggle hrefs keep `q`. V6 `vat=yes` shows ex VAT.
- `test_search.py`: S10 `brk1042`, `brk.1042`, `brk/1042`, `BRK 1042` put BRK-1042 first. S10b with ABC-BRK-1042 and BRK-10420 inserted, "brk1042" orders BRK-1042, BRK-10420, ABC-BRK-1042. S10c "frontbrake" returns nothing. S10d "--" returns []. S4 still passes.
- `test_staff_parts.py`: SP1 "brk1042" shows €48.50, 22, €43.65, €41.23, €38.80. SP2 after silver 17, header "Silver (17%)" and €40.26. SP3 short-query and no-match states.
- Add new URLs to I5 in `test_isolation.py`; assert rates unchanged after the garage POST.

Commit: "Editable discount rates, inc VAT view, staff parts search and punctuation-free part number search"

## 3. Batch B: accounts screen, S1 lockout, password change and reset, disable

### B1. `timefmt.py`
Add `utc_now() -> datetime` (aware UTC); `utc_now_iso()` calls it. Callers use `timefmt.utc_now()` via the module so tests can monkeypatch `ballykeel.timefmt.utc_now`.

### B2. New `core/accounts.py` (pure)
```python
MAX_FAILED_LOGINS = 5; LOCK_MINUTES = 15
MIN_PASSWORD_LENGTH = 12; MAX_PASSWORD_LENGTH = 128
TEMP_PASSWORD_LENGTH = 12
TEMP_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
def is_locked(locked_until: str | None, now: datetime) -> bool   # now < locked_until; exact expiry is unlocked
def lock_expiry(now: datetime) -> str
def account_status(is_active, locked_until, now) -> str          # "disabled" > "locked" > "active"
def new_password_errors(current: str, new: str, confirm: str) -> list[str]
def generate_temp_password() -> str                              # secrets.choice
def clean_garage_fields(form, *, new_account: bool) -> tuple[dict, list[str]]
```
Messages: "The new password must be at least 12 characters." / "The new password must be 128 characters or fewer." / "The two new passwords don't match." / "The new password must be different from the current one." / "Account code must be 2 to 20 letters, digits or hyphens, e.g. BK-1004." (regex `^[A-Z0-9][A-Z0-9-]{1,19}$` after strip and upper) / "Enter the garage name." / "Garage name must be 100 characters or fewer." / "Town must be 60 characters or fewer." / "Choose Bronze, Silver or Gold." / "Enter a valid email address." (regex `^[^@\s]+@[^@\s]+\.[^@\s]+$`, max 254, lower-cased).

### B3. Data
- `data/users.py`: `get_by_id`; `get_session_user` also selects `is_active, must_change_password, session_version`; `hash_password(password, hash_method)`, used by `create_user`; `create_user(..., must_change_password=False)`; `record_failed_login(db, user_id, now) -> bool` in `transaction()`: read count, add 1, if >= 5 set `failed_logins=0, locked_until=lock_expiry(now)` and return True, else store count; `clear_failed_logins(db, user_id)`; `set_password(db, user_id, password, *, hash_method, must_change)`: one UPDATE setting hash and flag, `failed_logins=0, locked_until=NULL`, `session_version = session_version + 1`, no transaction of its own.
- New `data/accounts.py`: `AccountError`; `list_garage_accounts(db)` (garages LEFT JOIN users, by account_code); `get_garage_account(db, garage_id)`; `create_garage_account(db, *, account_code, name, town, price_level, email, password, hash_method, staff_id) -> int`; `update_garage_details(db, garage_id, *, name, town, email, staff_id) -> list[str]` (also updates `users.display_name`; details like "email a -> b"); `set_login_active(db, garage_id, active, staff_id) -> bool`; `unlock_login(db, garage_id, staff_id) -> bool`; `reset_login_password(db, garage_id, password, hash_method, staff_id)`; `recent_account_events(db, garage_id, limit=20)`. Each write in one `transaction()` with its audit row. Duplicate checks inside the transaction: "Account code BK-1004 is already used." / "Email x is already used by another login."

### B4. Login and session gate (`web/auth.py`)
- Restore `require_login()`.
- `load_logged_in_user`: if user missing, or not `is_active`, or `session.get("session_version") != user["session_version"]`: `session.clear()`, `g.user = None`.
- Gate: if `g.user` and `must_change_password` and `request.endpoint not in {"account.change_password", "auth.logout", "static"}`: redirect to `account.change_password`.
- Login order: (1) unknown email: dummy hash, fail. (2) Locked: `check_password_hash` on the real hash, ignore result, fail; not counted, lock not extended. (3) Wrong password: `record_failed_login`. (4) Right password but not active: fail. (5) Any failure: 401 "Email or password is incorrect." (6) Success: `clear_failed_logins`, `session.clear()`, set `user_id` and `session_version`, `permanent=True`.
- `login.html`: `<p class="hint">After 5 wrong attempts an account is paused for 15 minutes.</p>`.

### B5. Self-service password change (new `web/account.py`)
Blueprint `account`, prefix `/account`, `bp.before_request(require_login)`.
| Method | Path | Behaviour |
|---|---|---|
| GET | `/account/password` | Current, new, confirm fields (`autocomplete` current-password/new-password, `minlength=12`). If must change: `<p class="flash flash-info">You must choose a new password before you continue.</p>` |
| POST | `/account/password` | Wrong current: 400 "Your current password is not right." (not counted toward lockout). `new_password_errors`: 400. Else `set_password(must_change=False)`, `session.clear()`, set `user_id`, new `session_version`, `permanent`; flash "Your password has been changed." redirect `/` |

Header gets a "Change password" link. Template `account/password.html`.

### B6. Staff accounts screen (new `web/staff_garages.py`)
Blueprint `staff_garages`, prefix `/staff/garages`, `require_role("staff")`. Remove `garages_page` and `change_garage_level` from `staff.py`; update endpoints in `base.html` and `dashboard.html`. Paths unchanged.
| Method | Path | Behaviour |
|---|---|---|
| GET | `` | List: name, code, town, level badge, login email, status ("Active", "Disabled", "Locked until {dublin_time}"), "Must change password" hint, "Manage" link, level form. "Add a garage" button. "Recent level changes" stays |
| POST | `/<id>/level` | Unchanged (moved) |
| GET/POST | `/new` | Account code, name, town, level, email. Errors: 400, nothing created. Success: render `staff/temp_password.html`, 200 |
| GET | `/<id>` | Manage page: edit form (name, town, email), status, Disable/Enable, Unlock (only when locked or failed_logins > 0), Reset password with required `confirm_reset` tick, account events table. 404 if missing |
| POST | `/<id>/details` | "Details saved for {name}." or "No change". Errors 400 |
| POST | `/<id>/disable` | "Login turned off for {name}. They are logged out on their next click." |
| POST | `/<id>/enable` | "Login turned on for {name}." |
| POST | `/<id>/unlock` | "{name} can log in again." or "This account was not locked." |
| POST | `/<id>/reset-password` | No tick: "Tick the box to confirm the reset.", nothing changes. Else render temp password page; also clears lockout |

Temp password page: "Temporary password for {email}: {pw}" in `<p class="temp-password"><code>`. Under it: "It is shown only once. Give it to {name}. They must choose a new password when they log in." Templates `staff/garage_new.html`, `staff/garage_manage.html`, `staff/temp_password.html`. CSS `.temp-password`, `.status-locked`, `.status-disabled`.

### B7. Tests
- `test_auth.py`: A7a 4 wrong then right succeeds, counter 0. A7b 5 wrong locks (`locked_until` = patched time + 15 min); right password then 401 generic, no session. A7c +14:59 refused, +15:00 accepted, counters cleared. A7d wrong attempt while locked leaves `locked_until` unchanged. A7e 4 wrong, success, 4 wrong: not locked. A7f locked login makes exactly one `check_password_hash` call, on the real hash. A7g login page shows the sentence. A7h unknown emails write nothing.
- `test_accounts.py`: C1 create Kerry Kars (BK-1004, Tralee, Gold); page shows 12-char password from the alphabet; list shows email, Active, "Must change password"; 'created' audit row. C2 duplicate code or email: 400, row counts unchanged. C3 each invalid field message. C4 name with `<b>` escaped. C5 second login for same garage raises IntegrityError. E1 edit name/town/email: new email logs in, old fails, header shows new name, 'details_changed' row. E2 duplicate email 400. E3 unknown id 404 on every manage route. D1 disabled + right password: 401 generic. D2 live garage session goes to `/login` on next GET after disable. D3 re-enable lets garage log in; audit rows for both. U1 staff unlock lets garage log in at once; 'unlocked' row. RS1 after reset old fails, temp works; `/prices`, `/`, `/staff/garages` redirect to `/account/password`; POST `/logout` works; after change `/prices` 200 and flag 0. RS2 garage's existing session ends at reset. RS3 no tick, no change. RS4 temp password in no DB column, no `account_events.details`, no flash or session. RS5 reset clears lockout.
- `test_passwords.py`: PW1 change works for garage and staff. PW2 wrong current: 400, no change. PW3 too short, mismatch, same-as-current messages. PW4 second client as same user logged out after change; changing client stays in. PW5 stored hash starts with `pbkdf2:sha256:1000`.
- Every new staff URL (both methods) into I5.

Commit: "Garage accounts screen, login lockout, password change and reset, and disabled logins"

## 4. Batch C: S4 restore, pruning, backups, two-form confirm

### C1. Config (`__init__.py`)
`SNAPSHOT_KEEP = int(env BALLYKEEL_SNAPSHOT_KEEP or 20)`, ValueError if < 1. `BACKUP_DIR = env BALLYKEEL_BACKUP_DIR or str(Path.home() / "ballykeel-backups")`.

### C2. Uploads (`data/uploads.py`)
- `_UPLOAD_SELECT` adds `EXISTS(SELECT 1 FROM part_snapshots ps WHERE ps.upload_id = up.id) AS has_snapshot`.
- Rename `CannotUndo` to `CannotRestore`; remove `rollback_upload`.
- `restore_blocker(upload_row) -> str | None`:
  - Not applied: "Upload {id} is not live (it was never applied, or it was already rolled back), so the catalogue can't be restored to before it."
  - Pruned: "The saved copy of the catalogue from before upload {id} was removed to save space, so it can't be restored."
  - No snapshot: "Restoring to before upload {id} would leave the catalogue empty, so it can't be restored. Upload a corrected file instead."
- `get_snapshot_parts(db, upload_id) -> list[Part]`.
- `restore_preview(db, upload_id) -> CatalogueDiff` = `compute_diff(load_catalogue(db), get_snapshot_parts(...), set())` (added = brought back, changed = changed back, not_in_file = removed).
- `uploads_rolled_back_by(db, upload_id)`: applied uploads with `version_after >= target.version_after`.
- `restore_before(db, upload_id, *, seen_version, user_id) -> list[int]` in one `transaction()`: re-read row, `restore_blocker` -> `CannotRestore`; version changed -> `StaleCatalogue("The catalogue changed since you opened this page. Please check it again.")`; collect ids; `DELETE FROM parts` then `INSERT ... SELECT` from snapshot; `_bump_version`; `UPDATE uploads SET status='rolled_back', rolled_back_by=?, rolled_back_at=? WHERE status='applied' AND version_after >= ?`.
- `undoable_upload_id`: latest applied upload whose `version_after == current_version` and `restore_blocker` is None.
- `_prune_snapshots(db, keep) -> int`, no transaction of its own:
  ```sql
  UPDATE uploads SET snapshot_pruned = 1
   WHERE snapshot_pruned = 0 AND status IN ('applied','rolled_back')
     AND id NOT IN (SELECT id FROM uploads WHERE status='applied' ORDER BY version_after DESC LIMIT ?);
  DELETE FROM part_snapshots
   WHERE upload_id NOT IN (SELECT id FROM uploads WHERE status='applied' ORDER BY version_after DESC LIMIT ?);
  ```
  Returns the UPDATE rowcount. Public `prune_snapshots(db, keep)` wraps it in `transaction()`.
- `apply_upload(..., keep_snapshots: int = 20)` calls `_prune_snapshots` as the last step, after the upload is marked applied. Web passes `current_app.config["SNAPSHOT_KEEP"]`.

### C3. Routes (`web/staff.py`)
Remove `/undo`.
| Method | Path | Behaviour |
|---|---|---|
| GET | `/staff/uploads/<id>/restore` | 404 if missing. Blocked: show reason, no form. Else: h1 "Restore the catalogue to before upload {id}"; `seen_version` read first; counts "Parts now", "Parts after restore", "Brought back", "Changed back", "Removed"; list "These uploads will be marked rolled back"; "This can't be undone. To bring these changes back, upload the files again."; `panel-danger` form with hidden `seen_version`, `<input type="checkbox" name="confirm_restore" required>` labelled "I want to restore the catalogue to how it was before upload {id}", button "Restore catalogue" |
| POST | same | Non-int `seen_version`: 400. No tick: flash "Tick the box to confirm the restore." redirect to GET. StaleCatalogue or CannotRestore: flash message, redirect to GET. Success: flash "Catalogue restored to how it was before upload {id}. Uploads rolled back: {ids}." redirect `/staff` |

Dashboard panel "Undo the last upload" stays and links to the restore page with text "Undo this upload". History: applied row action is link "Restore to before this" or text "Can't restore" linking to detail. Detail page: applied uploads show "Restore to before this upload" or the blocker message.

### C4. Two-form confirm (`_preview`, `upload_detail.html`)
- `options`: one per mode with `mode`, `label`, `button` ("Apply as Merge" / "Apply as Replace"), `outcome`, `warnings = build_warnings(diff, mode, ...)`. Outcome text stays "Parts not in this file ({n}) stay as they are." / "{n} part(s) not in this file will be removed."
- Reverse order when `upload["mode"] == "replace"`.
- Each option: `<form id="confirm-{mode}" class="panel confirm-option{% if loop.first %} confirm-chosen{% endif %}">`, heading adds "(chosen at upload)" on the first. Holds csrf, `seen_version`, hidden `mode`. If that mode has warnings: list them and `<input type="checkbox" id="ack-{mode}" name="ack_warnings" value="1" required>` labelled "I've read the warnings and want to go ahead".
- Top warnings panel stays without a checkbox, plus "You tick a box next to the button you choose."
- Discard stays separate. Server-side ack check stays; redirects drop `mode=`.

### C5. Backups (`db.py`, `cli.py`)
```python
SCHEMA_VERSION = 2
REQUIRED_TABLES = {"users","garages","parts","uploads","catalogue_state","discount_rates"}
def backup_database(dest_dir: str, suffix: str = "") -> Path   # ballykeel-YYYYMMDD-HHMMSSZ{suffix}.sqlite; error if exists
def check_backup_file(path: str) -> None                       # ValueError with user-facing message
def restore_database(path: str, safety_dir: str) -> Path       # check, safety copy "-before-restore", then src.backup(get_db())
```
Messages: "That file is not a SQLite database." / "That database is damaged (integrity check failed)." / "That backup is from a different version of the app (schema {n}, this app needs 2)." / "That database is missing tables: {list}." / "That is the live database." Close every connection (Windows file locks).

CLI: `backup-db [--dir PATH]` echoes "Backup written to {path}". `restore-db FILE [--yes]` (`click.Path(exists=True, dir_okay=False)`), prompt "This replaces all data with the backup. Continue?", echoes "Restored from {file}. The previous data was saved to {safety}.", `ClickException` on check failures. `prune-snapshots [--keep N]` echoes "Saved copies kept for the latest {N} applied uploads. Removed {m}." README: stop the app before `restore-db`.

### C6. Tests
- `test_upload_flow.py` keeps every assertion, swapping mechanism via an `undo(client, app, id)` helper (GET restore page, post scraped `seen_version` plus tick). Second-restore message contains "can&#39;t be restored". Older-upload case becomes S4-2. Seed: no "Undo this upload" or "Restore to before this" text; direct POST shows "would leave the catalogue empty". U6b restore makes open preview stale. U13 history shows "Restore to before this".
- Preview: TF1 a 1-row file `NEW-1` has a replace-only warning; `confirm-replace` block has a `required` ack, `confirm-merge` has no `ack_warnings`. TF2 upload chosen as replace puts `confirm-replace` first with `confirm-chosen`. TF3 each form has hidden mode, `seen_version`, csrf. U8 unchanged.
- `test_restore.py`: S4-1 GET restore page does not modify DB, counts right. S4-2 apply A then B, restore before A: catalogue equals pre-A, A and B rolled_back, version +1. S4-3 stale `seen_version` refused, nothing changes. S4-4 double POST: second shows not-live message. S4-5 restore before rolled_back or pending refused. S4-6 restore makes pending preview stale. S4-7 `_bump_version` failing mid-restore: nothing changes. S4-8 garage prices follow restore.
- `test_pruning.py` (`SNAPSHOT_KEEP=2`): PR1 after 3 applied uploads the oldest has no snapshot rows, `snapshot_pruned = 1`, restore page shows "removed to save space", POST refused, catalogue unchanged. PR2 keep=1: just-applied keeps snapshot and can be undone. PR3 `_prune_snapshots` raising inside apply rolls back the whole apply. PR4 CLI `prune-snapshots --keep 1` output and effect. PR5 `create_app` with `SNAPSHOT_KEEP=0` raises.
- `test_backup.py` (`app.test_cli_runner()`): B1 backup file exists, same parts, user_version 2. B2 delete parts, `restore-db --yes` brings them back, safety copy exists. B3 without `--yes`, "n" aborts, no change. B4 text file, user_version 1 DB, live DB path each refused with message. B5 second backup same second: clear error, no overwrite.

Commit: "Restore to before any recent upload, snapshot pruning, backup commands, and one confirm form per mode"

## 5. Batch D: HTTPS readiness, linter, coverage, e2e test, docs

### D1. `__init__.py`
- `PROXY_FIX = env BALLYKEEL_PROXY_FIX == "1"`; if set, `app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)`.
- `after_request`: when `SESSION_COOKIE_SECURE`, `Strict-Transport-Security: max-age=31536000`.
- Add `waitress>=3,<4` to `requirements.txt`. Move pytest to new `requirements-dev.txt` (`-r requirements.txt`, `pytest>=8,<10`, `ruff` pinned to the installed version). `cryptography` not added; README gives `pip install cryptography` as optional for `flask --app ballykeel run --cert=adhoc`.

### D2. `ruff.toml`
```toml
target-version = "py311"
line-length = 120
[lint]
select = ["E", "W", "F", "I", "B", "UP"]
[lint.isort]
known-first-party = ["ballykeel", "conftest"]
```
Fix every finding of `ruff check .` (no `ruff format`).

### D3. `tests/test_https.py`
H1 no HSTS by default. H2 `SESSION_COOKIE_SECURE=True`: HSTS header and `Secure` on login Set-Cookie. H3 `isinstance(app.wsgi_app, ProxyFix)` only with the flag. H4 `waitress` imports.

### D4. Close coverage gaps from the audit
Audit at 6281a7c: 93.6% lines, 89.0% branches. Full report summary below; after batches A to C, re-run coverage (`pytest --cov=ballykeel --cov-branch`, pytest-cov in requirements-dev) and close anything new the same way.

Defects to fix:
- G-D1 (medium, docs): the README `BALLYKEEL_DATABASE` example under `$env:LOCALAPPDATA` fails with the Microsoft Store Python (MSIX file virtualisation: Python can't see the folder PowerShell created; "unable to open database file"). Change the README examples (DB path and the OneDrive venv path) to a folder under `$HOME` that is not inside AppData or OneDrive, e.g. `$HOME\ballykeel-data`, and add one line explaining why.
- G-D2 (low): no clear error when the DB folder doesn't exist. In `db.get_db` (or `create_app`), if the parent folder of the DB path doesn't exist, raise a `RuntimeError("Database folder does not exist: {folder}. Create it or change BALLYKEEL_DATABASE.")`; CLI shows it as a `ClickException`. Test it.
- G-D3: merge preview showed a replace-only warning with an unticked box. Fixed by C4 (two forms); assert it in TF1.
- G-D4 (trivial): `core/catalogue_diff.py` percentage uses `round()` (banker's): 41 of 200 shows "(20%)". Use Decimal half up. Test 41/200 -> 21%.
- G-D5 (docs): README fallback for skipped activation must say `.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt` and `.\.venv\Scripts\python.exe -m flask --app ballykeel seed-demo --yes` (bare `pip` hits the global Store pip). README "Other files" layout list is incomplete (db.py, timefmt.py, docs/, sample_data/, PLAN files, requirements files, ruff.toml, instance/). README line about 50 results should also say only the first 5 words are used.

Tests to add (class a = reachable behaviour):
- csv_import: cp1252 decode failure (byte 0x81) -> "This doesn't look like a text CSV file."; BOM-only file -> "The file is empty."; unclosed quote in the header -> line 1 quote message; description of 201 chars skipped, 200 accepted.
- uploads/web: POST discard on an applied upload -> flash and redirect, nothing changes; `last_catalogue_change` None after `init-db` -> dashboard "No upload has changed the catalogue yet."; GET `/staff/upload` 200 with the form; confirm with `mode=platinum` -> 400 "Request not understood"; confirm with `seen_version=abc` and missing -> 400; confirm where `apply_upload` raises `UploadNotPending` after the pre-check (monkeypatch) -> flash, nothing changes.
- auth: session whose user_id no longer exists -> cleared, redirect to /login; anonymous GET / -> /login; `create_user` without hash_method stores `scrypt:` (production path).
- errors: each error page's title and message (400, 403, 404, 413, 500 via a route that raises in a test app, CSRF "Form expired").
- CSRF: a test app with CSRF enabled shows every staff POST (confirm, discard, restore, level, rates, accounts routes) and logout return 400 without a token.
- Isolation: add POST discard to I5; extend I7 to check anonymous POST on every POST rule (redirect to login, no change) and drop the weak `checked >= 1` guard for a real count.
- Templates: "and N more" in changed/removed/skipped tables (build a preview with > the display limit); "No new parts.", "No changed parts.", "Replace would not remove any parts.", "No rows were skipped."; plural "29 parts not in this file will be removed." and singular "1 part"; changed-row old and new prices and the big-change class; the result block for applied, rolled back and discarded uploads ("Applied by", "Undone by"/restored, "Discarded by"); dashboard "Last change" line, "Uploads waiting for a decision", undo panel; history "No uploads yet." and "Review" link; garages "No level changes yet."; garage footer "Prices and stock as of"; stock-out class; role badge and `aria-current` in nav.
- CLI: `init-db` without `--yes` answering n (aborts, data kept) and y (wiped); `seed-demo` output lists the four logins and loads 35 parts; missing `BALLYKEEL_SECRET_KEY` logs the warning (create_app with no test_config, env cleared via monkeypatch); `BALLYKEEL_SECURE_COOKIES=1` sets `SESSION_COOKIE_SECURE`; `BALLYKEEL_DATABASE` is used as the DB path.
- Plan-weaker tests to strengthen: C4 parametrised list add line 16 (identical duplicate); A6 assert X-Frame-Options and CSP on `/prices` too; S5 assert a one-character query renders no results list.
- Defensive guards (class c): unit-test directly where one line does it (`change_level` unknown level and missing garage, `search_parts(db, "a") == []`, `create_pending_upload`/`apply_upload` bad mode, `dublin_time(None) == ""`). Remove the dead `else 'info'` flash fallback in base.html. Leave race-only rowcount guards, marked `# pragma: no cover` with a one-line reason.
- Rename csv tests `test_d1_*`/`test_d2_*`/`test_d3_*` to `test_csv_d1_*` etc. so they don't collide with the diff test IDs.

Target after D: 100% of reachable lines and branches covered; any remaining `pragma: no cover` listed in BUILD_LOG with its reason.

### D5. `tests/test_e2e.py`
One test `test_full_journey`. App with `WTF_CSRF_ENABLED=True`, `SNAPSHOT_KEEP=2`, tmp DB and backup dir. Data via `runner.invoke(args=["seed-demo","--yes"])`. Helper scrapes `csrf_token` after each login.
1. Staff logs in; dashboard shows 35 parts.
2. Rates: Silver to 17.
3. `/staff/parts?q=brk1042` shows €43.65, €40.26, €38.80.
4. Create Kerry Kars (Gold), capture temp password.
5. Upload `parts_sample.csv` as merge, apply with the merge form.
6. Upload `parts_suspicious_update.csv` as replace; without ack refused, with ack applied.
7. Murphy, O'Brien, Shannonside each see only their own price, ex and inc VAT.
8. Kerry logs in with temp password, is gated, changes password, sees Gold prices.
9. O'Brien fails 5 times, locked, right password refused; staff unlocks; O'Brien logs in.
10. Staff disables Murphy while logged in; Murphy's next request lands on login; staff re-enables.
11. Staff resets Shannonside; old session ends; temp password leads to change page.
12. Restore page for upload 1 says the copy was removed. Restore to before the sample upload rolls back 2 uploads; catalogue equals the seed.
13. A stale restore POST is refused.
14. `backup-db`, delete parts directly, `restore-db --yes` brings them back.
15. Logout; `/prices` redirects to login.

### D6. Docs (humanizer on all prose, no em or en dashes)
- README: features; setup with `requirements-dev.txt`; `python -m pytest` and `ruff check .`; env vars `BALLYKEEL_PROXY_FIX`, `BALLYKEEL_BACKUP_DIR`, `BALLYKEEL_SNAPSHOT_KEEP`; reseed-after-upgrade note; backups section incl. Task Scheduler; local HTTPS (install cryptography, `--cert=adhoc`, `BALLYKEEL_SECURE_COOKIES=1`, browse https://127.0.0.1:5000 not localhost); deployment with `waitress-serve --host 127.0.0.1 --port 8080 --call ballykeel:create_app` behind a TLS reverse proxy with `PROXY_FIX=1`, `SECURE_COOKIES=1`, a secret key and the DB outside the web root; demo script and known limits.
- BUILD_LOG: decisions 22 to 36, progress per batch, AI mistakes caught.
- `docs/SUBMISSION_NOTE.md`: test count, "what I built", next steps: real hosting, scheduled backups, independent security check, IP rate limiting, email reset, staff account management, schema migrations.
- `docs/MARY_REPLY.md`: undo sentence becomes "Staff can put the catalogue back to how it was before any of the last 20 uploads"; test count; "HTTPS hosting (the app is ready for it), scheduled backups (a backup command is built in)". Recount with `len(text.split())`, must stay under 250.

Commit: "HTTPS readiness, ruff linting, end to end journey test and updated docs"

## 6. Decisions for BUILD_LOG (22 onward)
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
35. HTTPS readiness: ProxyFix behind an env flag, HSTS when secure cookies are on, waitress. cryptography optional and documented.
36. Ruff with a small rule set; pytest and ruff in `requirements-dev.txt`.

## 7. Validation (every batch)
Automated: `.venv/Scripts/python.exe -m pytest`; `python -m compileall -q ballykeel tests`; from batch D, `ruff check .`.

Greps (each must find nothing): `float(` in `ballykeel/`; `execute(f"`; `|safe`, `style=`, `<style`, `<script` in templates; every `<form method="post"` has a `csrf_token`; no write SQL outside `transaction()` except the documented single statements (`clear_failed_logins`, `set_password`, `_prune_snapshots` inside its caller's transaction).

Smoke: `seed-demo --yes`, start `flask run` in the background, GET `/login` 200, stop it. From batch D, the same with `waitress-serve`.

Mutation checks (on a scratchpad copy, never the project; each must fail at least one test):
1. Lockout: `>= 5` to `> 5`; `is_locked` branch removed; `clear_failed_logins` on success removed; `<` to `<=` in `is_locked`.
2. Isolation with VAT and rates: level from `request.args`; `add_vat` on list instead of net; VAT via float multiply; JOIN in `get_session_user` to a fixed level.
3. Restore: `version_after >= ?` to `>`; `seen_version` check removed; empty-snapshot or pruned guard removed.
4. Pruning: call moved before marking applied; `DESC` to `ASC`; call removed.
5. Gate and sessions: gate removed; endpoint allow-list widened to `None`; `session_version` comparison removed; `is_active` check removed from `load_logged_in_user` or login.
6. Required checkbox: `required` removed from template; server ack check removed.
7. Search: squash clause removed; escaping before squashing.
8. Rates: order check removed; audit insert removed.

## 8. Manual browser checklist (375px and 1280px)
1. Login page shows the lockout sentence; a 6th attempt shows the generic message.
2. Garage page: VAT toggle, labels and ticket fit at 375px; toggle keeps the query.
3. Staff nav (7 links) wraps cleanly.
4. Parts and Rates tables scroll inside `.table-wrap` on phones.
5. Garages list shows email and status; Manage page controls are 44px+ high.
6. Add-garage shows the temp password; Back does not show it again.
7. Change-password gate: every link goes to the change page; logout works.
8. Preview: two forms, chosen one first and highlighted; browser blocks submit until the box is ticked on the form with warnings; the other form submits freely.
9. Restore page counts and required tick.
10. History shows "Restore to before this" and "Can't restore".
11. Logout, then Back shows no prices.
12. HTTPS at https://127.0.0.1:5000 with secure cookies: login works, HSTS present.

## 9. Risks
- Lockout denial of service: anyone who knows an email can keep pausing that account. Staff can unlock; IP rate limiting is a next step. The only staff account waits 15 minutes; no CLI unlock now.
- Restore is not undoable; the page says so.
- An old DB after upgrade gives 500s; README reseed note. No runtime schema check.
- ProxyFix trusts forwarded headers; enable only behind a proxy.
- HSTS on "localhost" could pin http://localhost for a year; use 127.0.0.1.
- Windows file locks in backup tests: close every connection explicitly.
- Rate edits are live at once; intended and stated.
- Mary's reply word count is near the limit; recount.
- Not doing: email reset, a migration framework, a session-stored VAT preference, flashing temp passwords, staff-account management, IP throttling, `cryptography` in requirements.
