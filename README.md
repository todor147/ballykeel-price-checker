# Ballykeel Price Checker

A small web app for Ballykeel Motor Factors. Staff upload a parts list from a CSV file. Trade garages log in and see their own discounted price and the exact stock for each part. It runs locally only (Python, Flask, SQLite).

Built with Claude Code as an AI assistant. The planning, mistakes and decisions are recorded in [BUILD_LOG.md](BUILD_LOG.md).

## Features

- Garages log in, search by part number or description, and see their own price (list price less 10% Bronze, 15% Silver, 20% Gold), the list price, and exact stock. All prices are ex VAT.
- Search needs at least 2 characters, matches every word, and shows at most 50 results.
- Garages only ever see their own price. There is no page or URL where a customer number can be typed or changed, and prices are worked out on the server.
- Staff upload a CSV (`part_number,description,list_price,stock`), choose "merge" or "replace", and see a preview before anything changes.
- Bad rows are skipped and reported with the line number and the reason. A wrong file (for example a customer list) is refused outright.
- Big changes show warnings (many parts removed, large price jumps, many skipped rows). Staff must tick a box to go ahead.
- Staff can undo the latest catalogue change, and an upload history shows who did what and when.
- Staff can change a garage's price level. Each change is recorded.

## Setup (Windows PowerShell)

You need Python 3.11 or newer. Run everything from the project folder.

Create a virtual environment:

```powershell
python -m venv .venv
```

Activate it:

```powershell
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks the script, either allow local scripts for your user:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

or skip activation and call the venv's Python directly, for example `.\.venv\Scripts\python.exe -m pytest` and `.\.venv\Scripts\python.exe -m flask --app ballykeel run --debug`.

Install the dependencies:

```powershell
pip install -r requirements.txt
```

Create the demo database (this deletes any existing data in it):

```powershell
flask --app ballykeel seed-demo --yes
```

Start the app, then open http://127.0.0.1:5000/ in a browser:

```powershell
flask --app ballykeel run --debug
```

Run the tests (145 pass):

```powershell
python -m pytest
```

### Optional environment variables

| Variable | Effect |
|---|---|
| `BALLYKEEL_SECRET_KEY` | Signs login sessions. If it is not set, a random key is used and everyone is logged out whenever the app restarts. |
| `BALLYKEEL_DATABASE` | Path to the SQLite file. The default is `instance\ballykeel.sqlite`. |
| `BALLYKEEL_SECURE_COOKIES` | Set to `1` to mark the session cookie `Secure`. Only turn this on when the app is served over HTTPS. |

Example:

```powershell
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\ballykeel"
$env:BALLYKEEL_DATABASE = "$env:LOCALAPPDATA\ballykeel\ballykeel.sqlite"
```

### OneDrive caveat

If this folder is inside OneDrive, `.gitignore` does not stop OneDrive syncing `.venv` (thousands of files) or locking the SQLite file, which can cause "database is locked" errors. Either pause OneDrive sync while you work, or keep the venv and the database outside OneDrive:

```powershell
python -m venv $env:LOCALAPPDATA\venvs\ballykeel
```

```powershell
$env:BALLYKEEL_DATABASE = "$env:LOCALAPPDATA\ballykeel\ballykeel.sqlite"
```

(Create the `ballykeel` folder under `%LOCALAPPDATA%` first, then activate with `& $env:LOCALAPPDATA\venvs\ballykeel\Scripts\Activate.ps1`.) During the build the venv was created inside the project folder in OneDrive without any problems, so this is a precaution.

## Test logins (demo only)

These accounts are created by `seed-demo` and are published here on purpose. They are for local demos only. Never use them, or passwords like them, on anything real.

| Role | Account | Level | Email | Password |
|---|---|---|---|---|
| Staff | Ballykeel Counter | n/a | counter@ballykeel.test | Counter-Demo-2026! |
| Garage | Murphy's Garage (BK-1001) | Bronze | murphys@garage.test | Bronze-Demo-2026! |
| Garage | O'Brien Motors (BK-1002) | Silver | obrien@garage.test | Silver-Demo-2026! |
| Garage | Shannonside Autos (BK-1003) | Gold | shannonside@garage.test | Gold-Demo-2026! |

## Demo script

`seed-demo` loads `sample_data/parts_catalogue.csv` (35 parts) as upload 1. Then:

1. Log in as each garage and search `brake`, `BRK-1042` and `zz`. The same part shows a different price for each level. A search with no match says so.
2. Log in as staff and upload `sample_data/parts_sample.csv` in merge mode. The preview shows 0 new, 3 changed, 1 unchanged and 3 skipped rows (lines 2, 7 and 8). Switch the mode to replace on the preview: 29 parts would be removed, which triggers a warning, while BRK-1042 and EXH-7710 are kept because they are named in skipped rows. Confirm the merge, then use Undo.
3. Upload `sample_data/parts_wrong_file.csv` (a customer list). It is rejected because the columns are wrong, and nothing changes.
4. Upload `sample_data/parts_suspicious_update.csv` in replace mode. It has the right headers but prices in cents and only 8 parts, so the preview shows warnings. Confirm is blocked until you tick "I've read the warnings and want to go ahead".
5. Upload `sample_data/parts_bad_rows.csv`. The preview shows 3 valid rows, 14 skipped rows with the reason for each, and 1 blank line ignored.
6. On the Garages page, change O'Brien Motors to Gold. Log in as `obrien@garage.test` and check the prices dropped to the Gold level.
7. Log out and press the browser back button. No price page is shown from cache.

## Project layout

Three layers. Each layer only calls the one below it.

| Layer | Folder | Rule |
|---|---|---|
| core | `ballykeel/core/` | Pure logic (`pricing.py`, `csv_import.py`, `catalogue_diff.py`). No Flask, no SQL. Unit tested directly. |
| data | `ballykeel/data/` | The only place SQL lives. Parameterised queries only. |
| web | `ballykeel/web/` | Flask blueprints `auth`, `garage` and `staff`, plus error pages. Calls data and core. |

Other files: `ballykeel/schema.sql`, `ballykeel/cli.py` (the `init-db` and `seed-demo` commands), `ballykeel/templates/` and `ballykeel/static/`, `tests/`, `sample_data/`, and `docs/`.

## Design decisions

The 20 original decisions, with reasons, are in section 11 of [PLAN.md](PLAN.md); decision 21 is in [BUILD_LOG.md](BUILD_LOG.md). The main ones:

- Money is stored as integer cents and the discount is worked out with `Decimal`, rounded half up, per unit price. No floats.
- Discount rates are in code, not the database, so there is one tested source of truth.
- Nothing changes until staff see a preview and confirm. Skipped rows never delete parts in replace mode.
- Undo is single step, backed by a full snapshot of the catalogue.
- A catalogue version number detects stale previews, and one transaction blocks double submits.

## Security notes

- Passwords are hashed (Werkzeug scrypt). Login is by email, with one generic error message for a wrong email or password.
- Every form carries a CSRF token (Flask-WTF). Cookies are HttpOnly and SameSite=Lax, and the session lasts 8 hours.
- Garage routes take no customer id. The garage is always read from the session, and automated tests check that one garage cannot see another's data. Garages get 403 on staff pages.
- All SQL is parameterised. Templates autoescape output, and there is no `|safe`.
- Responses carry a strict Content-Security-Policy (no inline scripts or styles), `X-Frame-Options: DENY` and `nosniff`. Pages for logged-in users are sent with `Cache-Control: no-store`.
- The login page has no `next` redirect, so there is no open redirect.
- Uploads are limited to 2 MB and 20,000 rows.

## Dependencies

- Flask, the web framework.
- Flask-WTF, used only for CSRF protection.
- tzdata, because Windows has no time zone database and Python needs one to show times in Europe/Dublin.
- pytest, for the tests.

## Known limits

- Local only. There is no HTTPS, so cookies are not `Secure` unless `BALLYKEEL_SECURE_COOKIES=1`. The claim that one garage cannot see another's prices assumes HTTPS once the app is hosted.
- Undo is single step. If a second upload is applied first, the earlier one cannot be undone from the UI.
- The seed import (upload 1) can't be undone, because that would empty the catalogue. Upload a corrected file instead.
- Files over 2 MB get a "File too large" page (HTTP 413). The Werkzeug development server may reset the connection instead of showing that page for very large uploads in a real browser. The test client confirms the handler works.
- No password reset, no staff screen for managing garage accounts, no inc-VAT view, and no login lockout.
- Each applied upload stores a full snapshot of the catalogue. That is fine for a few thousand parts but is not pruned.
- Search is case-insensitive for plain ASCII only.
