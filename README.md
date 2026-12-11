# Ballykeel Price Checker

A small web app for Ballykeel Motor Factors. Staff upload a parts list from a CSV file. Trade garages log in and see their own discounted price and the exact stock for each part. It is built with Python, Flask and SQLite, and it is ready to be hosted behind HTTPS.

Built with Claude Code as an AI assistant. The planning, mistakes and decisions are recorded in [docs/BUILD_LOG.md](docs/BUILD_LOG.md).

## Features

- Garages log in, search by part number or description, and see their own price, the list price and exact stock. Prices show ex VAT by default, and an Ex VAT / Inc VAT toggle shows them with VAT at 23%.
- Discount rates (Bronze 10%, Silver 15%, Gold 20% to start with) are held in the database. Staff change them on the Rates page, and every change is recorded.
- Search needs at least 2 characters, matches every word, uses only the first 5 words, and shows at most 50 results. Part numbers match without dashes, dots, slashes or spaces, so `brk1042` finds `BRK-1042`.
- Garages only ever see their own price. There is no page or URL where a customer number can be typed or changed, and prices are worked out on the server.
- Staff upload a CSV (`part_number,description,list_price,stock`), choose "merge" or "replace", and see a preview before anything changes. The preview has one confirm button per mode, and the mode with warnings has its own tick box.
- Bad rows are skipped and reported with the line number and the reason. A wrong file (for example a customer list) is refused outright.
- Big changes show warnings (many parts removed, large price jumps, many skipped rows). Staff must tick a box to go ahead.
- Staff can put the catalogue back to how it was before any of the last 20 uploads. A restore page shows what will change first, and an upload history shows who did what and when.
- Staff have a Parts page that shows every level's price for a part.
- Staff manage garage accounts: add a garage, edit its details, turn its login off or on, unlock it, or reset its password to a temporary one. Staff actions are recorded.
- Logins lock for 15 minutes after 5 wrong passwords. Anyone can change their own password (12 to 128 characters). A reset password must be changed at the next login.
- Staff can back up the database, restore a backup, and prune old saved catalogue copies from the command line.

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

or skip activation and call the venv's Python directly. Use `.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt` to install (a bare `pip` can hit the global Microsoft Store pip), then `.\.venv\Scripts\python.exe -m flask --app ballykeel seed-demo --yes`, `.\.venv\Scripts\python.exe -m flask --app ballykeel run --debug` and `.\.venv\Scripts\python.exe -m pytest`.

Install the dependencies (this adds pytest, pytest-cov and ruff; use `requirements.txt` alone for a server):

```powershell
pip install -r requirements-dev.txt
```

Create the demo database (this deletes any existing data in it):

```powershell
flask --app ballykeel seed-demo --yes
```

After pulling a newer version of the code, run `flask --app ballykeel seed-demo --yes` (or `init-db --yes` for an empty database) again. There are no migrations, and an older database causes errors. Restore refuses a backup made by a different version.

Start the app, then open http://127.0.0.1:5000/ in a browser:

```powershell
flask --app ballykeel run --debug
```

Run the tests (547 tests; three POSIX-only tests are skipped on Windows, and the setup-script tests use the bash that comes with Git for Windows, so they are skipped if Git for Windows is not installed or git is not on the PATH) and the linter:

```powershell
python -m pytest
ruff check .
```

For a coverage report: `python -m pytest --cov=ballykeel --cov=deploy --cov-branch --cov-report=term-missing`.

### Optional environment variables

| Variable | Effect |
|---|---|
| `BALLYKEEL_SECRET_KEY` | Signs login sessions. If it is not set, a random key is used and everyone is logged out whenever the app restarts. |
| `BALLYKEEL_DATABASE` | Path to the SQLite file. The default is `instance\ballykeel.sqlite`. The folder must already exist. |
| `BALLYKEEL_SECURE_COOKIES` | Set to `1` to mark the session cookie `Secure` and send the `Strict-Transport-Security` header. Only turn this on when the app is served over HTTPS. |
| `BALLYKEEL_PROXY_FIX` | Set to `1` to trust the `X-Forwarded-For`, `-Proto` and `-Host` headers from one reverse proxy in front of the app. Leave it off when the app is reached directly. |
| `BALLYKEEL_BACKUP_DIR` | Where `backup-db` writes, and where `restore-db` puts its safety copy. The default is `ballykeel-backups` in your home folder. |
| `BALLYKEEL_SNAPSHOT_KEEP` | How many of the latest applied uploads keep a saved copy of the catalogue for restore. The default is 20, and it must be at least 1. |

Example (a folder under your home folder, outside AppData and OneDrive):

```powershell
New-Item -ItemType Directory -Force "$HOME\ballykeel-data"
$env:BALLYKEEL_DATABASE = "$HOME\ballykeel-data\ballykeel.sqlite"
```

The database folder is not under `$env:LOCALAPPDATA` on purpose. With the Microsoft Store build of Python, a database in a folder that PowerShell created under `%LOCALAPPDATA%\ballykeel` failed with "unable to open database file" when this was tried. A folder under the system Temp folder was not affected. The cause was not investigated further, so the advice is to keep the database under your home folder.

### OneDrive caveat

If this folder is inside OneDrive, `.gitignore` does not stop OneDrive syncing `.venv` (thousands of files) or locking the SQLite file, which can cause "database is locked" errors. Either pause OneDrive sync while you work, or keep the venv and the database outside OneDrive and outside AppData:

```powershell
python -m venv $HOME\venvs\ballykeel
```

```powershell
New-Item -ItemType Directory -Force "$HOME\ballykeel-data"
$env:BALLYKEEL_DATABASE = "$HOME\ballykeel-data\ballykeel.sqlite"
```

Then activate with `& $HOME\venvs\ballykeel\Scripts\Activate.ps1`. During the build the venv was created inside the project folder in OneDrive without any problems, so this is a precaution.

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

1. Log in as each garage and search `brake`, `BRK-1042`, `brk1042` and `zz`. The same part shows a different price for each level, and `brk1042` finds `BRK-1042`. A search with no match says so. Press "Inc VAT" to see every price with 23% VAT added, then "Ex VAT" to go back.
2. Log in as staff and upload `sample_data/parts_sample.csv` in merge mode. The preview shows 0 new, 3 changed, 1 unchanged and 3 skipped rows (lines 2, 7 and 8). The Replace form below it would remove 29 parts, which needs a tick, while BRK-1042 and EXH-7710 are kept because they are named in skipped rows. Press "Apply as Merge" (no tick needed).
3. Open the dashboard and use "Undo this upload". The restore page shows what comes back and what changes back, and asks for a tick before it restores.
4. Upload `sample_data/parts_wrong_file.csv` (a customer list). It is rejected because the columns are wrong, and nothing changes.
5. Upload `sample_data/parts_suspicious_update.csv` in replace mode. It has the right headers but prices in cents and only 8 parts, so the preview shows warnings. The Replace form is blocked until you tick "I've read the warnings and want to go ahead".
6. Upload `sample_data/parts_bad_rows.csv`. The preview shows 3 valid rows, 14 skipped rows with the reason for each, and 1 blank line ignored.
7. On the Garages page, change O'Brien Motors to Gold. Log in as `obrien@garage.test` and check the prices dropped to the Gold level.
8. On the Rates page, set Silver to 17. The Parts page now shows "Silver (17%)", and O'Brien's prices follow on the next click (if O'Brien is still Silver).
9. On the Garages page, add a garage. The temporary password is shown once. Log in as that garage: you are sent to the change password page and can't go anywhere else until you choose a new password.
10. Enter a wrong password for a garage 5 times. The login is paused for 15 minutes. On the garage's Manage page, press Unlock. Turn a login off while that garage is logged in: its next click goes to the login page.
11. Use "Reset password" on a garage's Manage page (tick the box). The old session ends, and the temporary password leads to the change password page.
12. Open the upload history. Older uploads that lost their saved copy say "Can't restore".
13. Run `flask --app ballykeel backup-db`, delete the parts some way you like, then stop the app and run `flask --app ballykeel restore-db <the file> --yes`.
14. Log out and press the browser back button. No price page is shown from cache.

## Backups

`backup-db` writes a consistent copy of the database using the SQLite backup API. It is safe to run while the app is running:

```powershell
flask --app ballykeel backup-db
```

Files go to `BALLYKEEL_BACKUP_DIR` (default `ballykeel-backups` in your home folder) and are named like `ballykeel-20261210-020000Z.sqlite`. Use `--dir PATH` for another folder. Old backups are never deleted for you.

`restore-db FILE` replaces all data with a backup. It checks the file first (a SQLite database, not damaged, the same schema version, the right tables), saves a safety copy of the current data into the backup folder as `...-before-restore.sqlite` (skipped when there is no data yet, for example on a new machine), then restores. On a new machine, create the database folder first; the restore creates the database file. **Stop the app before you run it**, and set a new `BALLYKEEL_SECRET_KEY` before you start it again so every session ends (a backup can bring back older user ids and session numbers). The catalogue version moves forward on its own, so a preview that was open during the restore is refused as out of date. Add `--yes` to skip the question.

```powershell
flask --app ballykeel restore-db "$HOME\ballykeel-backups\ballykeel-20261210-020000Z.sqlite"
```

`prune-snapshots --keep N` removes the saved catalogue copies for all but the latest N applied uploads. The app does this by itself after every upload, so you only need it after lowering `BALLYKEEL_SNAPSHOT_KEEP`.

To back up every night with Task Scheduler, set the environment variables for your user once (a scheduled task does not see variables set in a PowerShell window), then register a task. The example assumes the app is in `$HOME\ballykeel` and the venv is in `$HOME\venvs\ballykeel` (as in the OneDrive section above), and that backups go to the default folder. Add a `BALLYKEEL_BACKUP_DIR` line like the first one to use another folder. Adjust the paths to match your install:

```powershell
[Environment]::SetEnvironmentVariable("BALLYKEEL_DATABASE", "$HOME\ballykeel-data\ballykeel.sqlite", "User")
$action = New-ScheduledTaskAction -Execute "$HOME\venvs\ballykeel\Scripts\python.exe" -Argument "-m flask --app ballykeel backup-db" -WorkingDirectory "$HOME\ballykeel"
$trigger = New-ScheduledTaskTrigger -Daily -At 2am
Register-ScheduledTask -TaskName "Ballykeel backup" -Action $action -Trigger $trigger
```

Copy the backup folder to another machine or a cloud drive as well. A backup on the same disk does not survive that disk failing.

## HTTPS

### Locally

Flask's development server can make a temporary certificate if the optional `cryptography` package is installed (it is not in the requirements):

```powershell
pip install cryptography
$env:BALLYKEEL_SECURE_COOKIES = "1"
flask --app ballykeel run --cert=adhoc
```

Browse to https://127.0.0.1:5000 (not `localhost`). With `BALLYKEEL_SECURE_COOKIES=1`, open the app only over `https://`. On a real hostname over plain `http://` the browser drops the session cookie and every login attempt shows "Form expired". Chromium-based browsers make an exception for `127.0.0.1` and `localhost`, so the problem shows up on a real hostname; Firefox was not checked. The browser warns that the certificate is self-signed; accept it for local use. Use the IP address because `BALLYKEEL_SECURE_COOKIES=1` also turns on the `Strict-Transport-Security` header, and a browser that sees it for `localhost` would insist on HTTPS for `localhost` for a year.

Over HTTPS, Flask-WTF also requires a same-origin `Referer` header on every form post. Browsers send one (the app sets `Referrer-Policy: same-origin`), but a privacy extension that strips `Referer` makes forms fail with "Form expired".

### Deployment

The built-in `flask run` server is for development. A Windows-friendly production server, waitress, is in `requirements.txt`. Run it on the local machine and put a reverse proxy that handles TLS in front of it:

```powershell
waitress-serve --host 127.0.0.1 --port 8080 --call ballykeel:create_app
```

Set these before you start it:

- `BALLYKEEL_SECRET_KEY`: a long random value, kept private and kept the same between restarts.
- `BALLYKEEL_SECURE_COOKIES=1`: cookies only travel over HTTPS, and browsers are told to insist on HTTPS.
- `BALLYKEEL_PROXY_FIX=1`: only when the app is reached through the proxy and nowhere else, because it trusts the forwarded headers. The proxy must set `X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host` itself and must replace any copies a client sends.
- `BALLYKEEL_DATABASE` and `BALLYKEEL_BACKUP_DIR`: folders outside the project's web-facing files and outside OneDrive.

Change the demo logins before real use, or start from `init-db` and add real garages from the Garages page. The app has not had an independent security review.

#### PythonAnywhere (public demo)

This puts a demo on a free PythonAnywhere account, filled by `seed-demo`. It needs Python 3.11 or newer.

1. Sign up for a free Beginner account at pythonanywhere.com.
2. In a Bash console, run `cd ~`, then `git clone https://github.com/<you>/ballykeel-price-checker.git`, then `bash ballykeel-price-checker/deploy/pythonanywhere_setup.sh`. The clone must be at `~/ballykeel-price-checker`; the script refuses to run from anywhere else. The script makes the virtualenv, installs the requirements, creates the secret key file, loads the demo data and prints the values for the next step.
3. In the Web tab, choose Add a new web app, then Manual configuration, with the same Python version the script printed. Set the source code folder, the virtualenv and the static files mapping (`/static/` to `ballykeel/static` inside the project) to the printed values, and turn on Force HTTPS.
4. Now that the web app exists, re-run `bash ~/ballykeel-price-checker/deploy/pythonanywhere_setup.sh`. It copies the WSGI file into place. Then click Reload.
5. Open `https://<username>.pythonanywhere.com`.

Notes:

- Free web apps must be renewed every month: log in and click "Run until 1 month from today" in the Web tab, or the site is switched off. PythonAnywhere emails a week before.
- The demo logins are public, so anyone can change the demo data. To reset it, run `cd ~/ballykeel-price-checker && BALLYKEEL_SECRET_KEY="$(cat ~/.ballykeel_secret)" BALLYKEEL_DATABASE=~/ballykeel-data/ballykeel.sqlite ~/.virtualenvs/ballykeel/bin/flask --app ballykeel seed-demo --yes`. Use the same `BALLYKEEL_DATABASE` as the WSGI file.
- To update the site, run `git pull` in `~/ballykeel-price-checker`, re-run `bash deploy/pythonanywhere_setup.sh` (it installs new requirements and recopies the WSGI file), then click Reload. Run `seed-demo --yes` again if the update changes the database layout.
- The secret key lives in `~/.ballykeel_secret`. Keep it private.

## Project layout

Three layers. Each layer only calls the one below it.

| Layer | Folder | Rule |
|---|---|---|
| core | `ballykeel/core/` | Pure logic (`pricing.py`, `csv_import.py`, `catalogue_diff.py`, `accounts.py`). No Flask, no SQL. Unit tested directly. |
| data | `ballykeel/data/` | The only place SQL lives (`parts.py`, `uploads.py`, `users.py`, `garages.py`, `accounts.py`, `rates.py`). Parameterised queries only. |
| web | `ballykeel/web/` | Flask blueprints `auth`, `garage`, `staff`, `staff_garages` and `account`, plus `errors.py`. Calls data and core. |

Other files:

- `ballykeel/__init__.py`: the app factory, settings and security headers.
- `ballykeel/db.py`: the only code that opens the database, plus backup and restore.
- `ballykeel/timefmt.py`: UTC storage and Dublin time display.
- `ballykeel/schema.sql`: the tables.
- `ballykeel/cli.py`: the commands (`init-db`, `seed-demo`, `backup-db`, `restore-db`, `prune-snapshots`).
- `ballykeel/templates/` and `ballykeel/static/`.
- `tests/`: the automated tests, including `test_e2e.py` (one long journey) and `test_csrf.py`.
- `sample_data/`: the demo catalogue and the CSV files used in the demo script.
- `deploy/`: the PythonAnywhere setup script, WSGI file and the shared secret key rule.
- `docs/`: the plan (`PLAN.md`), the build record (`BUILD_LOG.md`), the submission note and the reply to Mary.
- `requirements.txt` (what the app needs), `requirements-dev.txt` (adds pytest, pytest-cov and ruff), `ruff.toml` and `pytest.ini`.
- `instance/`: where the default database goes (not in git).

## Design decisions

The decisions, with reasons, are in [docs/PLAN.md](docs/PLAN.md) (part 1 section 11 and part 2 section 6) and [docs/BUILD_LOG.md](docs/BUILD_LOG.md). The main ones:

- Money is stored as integer cents and prices are worked out with `Decimal`, rounded half up, per unit price. VAT is added to the rounded net unit price. No floats.
- Discount rates are in the database (whole numbers, 0 to 50, never lower for a higher level) and changes are audited.
- Nothing changes until staff see a preview and confirm. Skipped rows never delete parts in replace mode.
- Restore goes back to before any of the latest 20 applied uploads, using a full snapshot of the catalogue taken at each apply. Older snapshots are pruned.
- A catalogue version number detects stale previews and stale restore pages, and one transaction blocks double submits.
- Sessions carry a version number, so turning a login off or changing or resetting a password ends its other sessions.

## Security notes

- Passwords are hashed (Werkzeug scrypt). Login is by email, with one generic error message for a wrong email, a wrong password, a locked account or a turned-off login.
- Five wrong passwords lock a login for 15 minutes. A temporary password is shown once, is never stored in clear and must be changed at first login.
- Every form carries a CSRF token (Flask-WTF), and a test checks that every POST route, including logout, refuses a request without one. Cookies are HttpOnly and SameSite=Lax, and the session lasts 8 hours.
- Garage routes take no customer id. The garage is always read from the session, and automated tests check that one garage cannot see another's data. Garages get 403 on staff pages.
- All SQL is parameterised. Templates autoescape output, and there is no `|safe`.
- Responses carry a strict Content-Security-Policy (no inline scripts or styles), `X-Frame-Options: DENY` and `nosniff`. Pages for logged-in users are sent with `Cache-Control: no-store`. With secure cookies on, `Strict-Transport-Security` is sent too.
- The login page has no `next` redirect, so there is no open redirect.
- Uploads are limited to 2 MB and 20,000 rows.

## Dependencies

- Flask, the web framework.
- Flask-WTF, used only for CSRF protection.
- tzdata, because Windows has no time zone database and Python needs one to show times in Europe/Dublin.
- waitress, a production web server that runs on Windows.
- Development only: pytest and pytest-cov for the tests and coverage, ruff for linting.

## Known limits

- Hosting is not set up. The app is ready for HTTPS (secure cookies, HSTS, proxy headers), but you still need a real host, a certificate and a reverse proxy. The claim that one garage cannot see another's prices assumes HTTPS once the app is hosted.
- A restore can't be undone. The restore page says so, and the way back is to upload the files again.
- Only the latest 20 applied uploads (or `BALLYKEEL_SNAPSHOT_KEEP`) can be restored. The seed import (upload 1) can't be restored at all, because that would empty the catalogue.
- Backups run only when you run them or schedule them, and old backup files are never deleted for you.
- There is no migration tool. A new version means reseeding, so existing data must be re-entered (or re-uploaded) after an upgrade.
- There is no email reset. Staff reset a garage's password and pass on the temporary one. Only the one seeded staff login exists, and the app has no screen for staff accounts.
- The lockout counts attempts per account, not per address. Anyone who knows an email can keep that account paused, and staff can unlock it. There is no limit by IP address.
- Rate changes apply to every garage at once, from the next click.
- Files over 2 MB get a "File too large" page (HTTP 413). A 3.25 MB upload showed that page in a real browser, and a test checks the handler.
- Each applied upload stores a full snapshot of the catalogue until it is pruned. That is fine for a few thousand parts.
- Search is case-insensitive for plain ASCII only.
