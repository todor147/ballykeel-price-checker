# PLAN.md: Ballykeel Motor Factors online price checker

## 0. Requirement restated

Build a small, local-only web app for Ballykeel Motor Factors. It has two kinds of user:

- **Staff** upload a parts CSV (`part_number,description,list_price,stock`). They see a preview first and confirm before anything changes, and they can undo the last applied upload. Staff also change a garage's price level.
- **Garages** (trade customers, seeded only) log in, search parts by number or description, and see their own price plus exact stock. Price is list less 10% (Bronze), 15% (Silver) or 20% (Gold), ex VAT.

Deliverables: public GitHub repo (pushed only after the user reviews it), README with PowerShell run steps and test logins, `docs/MARY_REPLY.md` (under 250 words), `docs/SUBMISSION_NOTE.md` (half a page), and `BUILD_LOG.md` kept up to date during the build.

The user has already decided stack, policies and scope (section 11 lists the small open calls made here). Nothing blocks the plan.

Environment facts checked: Python 3.11.9 is on PATH. Flask is not installed globally, so it goes in the venv. git 2.56 is available. The target folder does not exist yet.

---

## 1. Architecture

There are three layers. Each one may only call the layer below it.

| Layer | Folder | Rule |
|---|---|---|
| core (pure logic) | `ballykeel/core/` | No Flask, no SQL. Plain functions and dataclasses. Unit tested directly. |
| data (SQL) | `ballykeel/data/` | The only place SQL lives. Parameterised queries only. Takes a `sqlite3.Connection`. |
| web (HTTP) | `ballykeel/web/` | Flask blueprints `auth`, `garage`, `staff`, plus error handlers. Calls data and core. |

Pricing runs only on the server, in `core/pricing.py`, at render time in the garage view. Discounted prices are never stored and never accepted from the client.

### File tree

```
ballykeel-price-checker/
  .gitignore
  README.md
  BUILD_LOG.md
  requirements.txt
  pytest.ini
  ballykeel/
    __init__.py            # create_app(test_config=None)
    cli.py                 # flask init-db, flask seed-demo
    db.py                  # get_db, close_db, transaction(), init_db, init_app
    schema.sql
    timefmt.py             # utc_now_iso(), Jinja filter dublin_time
    core/
      __init__.py
      pricing.py
      csv_import.py
      catalogue_diff.py
    data/
      __init__.py
      users.py
      garages.py
      parts.py
      uploads.py
    web/
      __init__.py
      auth.py              # blueprint "auth" + load_logged_in_user + role guards
      garage.py            # blueprint "garage"
      staff.py             # blueprint "staff", url_prefix="/staff"
      errors.py            # 400/403/404/413/500 + CSRFError handlers
    templates/
      base.html
      login.html
      error.html
      garage/prices.html
      staff/dashboard.html
      staff/upload.html
      staff/upload_detail.html   # preview when pending, summary otherwise
      staff/uploads.html         # history
      staff/garages.html
      staff/parts.html           # stretch S2
    static/
      css/style.css
      favicon.svg
  sample_data/
    parts_sample.csv             # exact copy from brief
    parts_catalogue.csv          # 35-row realistic catalogue (seeded)
    parts_wrong_file.csv         # customer list: file-level rejection demo
    parts_suspicious_update.csv  # right headers, prices in cents: warnings demo
    parts_bad_rows.csv           # one row per bad-row class
  docs/
    MARY_REPLY.md
    SUBMISSION_NOTE.md
  tests/
    conftest.py
    test_pricing.py
    test_csv_import.py
    test_catalogue_diff.py
    test_auth.py
    test_isolation.py
    test_search.py
    test_upload_flow.py
    test_staff_levels.py
```

### Dependencies (`requirements.txt`)

```
Flask>=3.0,<4
Flask-WTF>=1.2,<2      # CSRFProtect only; no WTForms form classes used
tzdata>=2024.1         # Windows has no IANA tz database; needed for zoneinfo("Europe/Dublin")
pytest>=8,<10
```

Justification for the README: Flask-WTF gives a well-tested CSRF implementation, which is less to get wrong than a hand-rolled one. tzdata is needed because `zoneinfo.ZoneInfo("Europe/Dublin")` raises `ZoneInfoNotFoundError` on Windows without it. Werkzeug (password hashing) and Jinja come with Flask.

### `.gitignore`

```
.venv/
instance/
__pycache__/
*.pyc
.pytest_cache/
*.sqlite
*.sqlite-journal
.env
```

### `pytest.ini`

```
[pytest]
testpaths = tests
addopts = -q
```

---

## 2. Data model (`ballykeel/schema.sql`)

Money is stored as **integer cents**. Floats are never used. Timestamps are ISO-8601 UTC TEXT (`utc_now_iso()`) and are shown in Europe/Dublin time through a Jinja filter.

```sql
DROP TABLE IF EXISTS level_changes;
DROP TABLE IF EXISTS part_snapshots;
DROP TABLE IF EXISTS upload_skipped_rows;
DROP TABLE IF EXISTS upload_rows;
DROP TABLE IF EXISTS uploads;
DROP TABLE IF EXISTS catalogue_state;
DROP TABLE IF EXISTS parts;
DROP TABLE IF EXISTS users;
DROP TABLE IF EXISTS garages;

CREATE TABLE garages (
  id            INTEGER PRIMARY KEY,
  account_code  TEXT NOT NULL UNIQUE,
  name          TEXT NOT NULL,
  town          TEXT NOT NULL DEFAULT '',
  price_level   TEXT NOT NULL CHECK (price_level IN ('bronze','silver','gold'))
);

CREATE TABLE users (
  id             INTEGER PRIMARY KEY,
  email          TEXT NOT NULL UNIQUE,          -- stored lower-cased
  password_hash  TEXT NOT NULL,                 -- werkzeug generate_password_hash
  role           TEXT NOT NULL CHECK (role IN ('staff','garage')),
  display_name   TEXT NOT NULL,
  garage_id      INTEGER REFERENCES garages(id),
  failed_logins  INTEGER NOT NULL DEFAULT 0,    -- used by stretch S1
  locked_until   TEXT,                          -- used by stretch S1
  CHECK ((role = 'garage' AND garage_id IS NOT NULL) OR
         (role = 'staff'  AND garage_id IS NULL))
);

CREATE TABLE parts (
  part_number       TEXT PRIMARY KEY,           -- normalised upper-case
  description       TEXT NOT NULL,
  list_price_cents  INTEGER NOT NULL CHECK (list_price_cents > 0),
  stock             INTEGER NOT NULL CHECK (stock >= 0),
  updated_at        TEXT NOT NULL
);

-- Single row. Bumped on every apply and every undo. Used for stale-preview detection.
CREATE TABLE catalogue_state (
  id       INTEGER PRIMARY KEY CHECK (id = 1),
  version  INTEGER NOT NULL
);
INSERT INTO catalogue_state (id, version) VALUES (1, 0);

CREATE TABLE uploads (
  id              INTEGER PRIMARY KEY,
  filename        TEXT NOT NULL,                -- display only, never used as a path
  mode            TEXT NOT NULL CHECK (mode IN ('replace','merge')),
  status          TEXT NOT NULL CHECK (status IN ('pending','applied','rolled_back','discarded')),
  uploaded_by     INTEGER NOT NULL REFERENCES users(id),
  uploaded_at     TEXT NOT NULL,
  data_rows       INTEGER NOT NULL,
  valid_rows      INTEGER NOT NULL,
  skipped_rows    INTEGER NOT NULL,
  blank_rows      INTEGER NOT NULL DEFAULT 0,
  notes           TEXT NOT NULL DEFAULT '',     -- file-level notes, newline separated
  applied_by      INTEGER REFERENCES users(id),
  applied_at      TEXT,
  added_count     INTEGER,
  changed_count   INTEGER,
  removed_count   INTEGER,
  version_after   INTEGER,                      -- catalogue version produced by applying
  rolled_back_by  INTEGER REFERENCES users(id),
  rolled_back_at  TEXT,
  discarded_by    INTEGER REFERENCES users(id),
  discarded_at    TEXT
);

CREATE TABLE upload_rows (            -- staged valid rows of a pending upload
  upload_id         INTEGER NOT NULL REFERENCES uploads(id),
  line_no           INTEGER NOT NULL,
  part_number       TEXT NOT NULL,
  description       TEXT NOT NULL,
  list_price_cents  INTEGER NOT NULL,
  stock             INTEGER NOT NULL,
  PRIMARY KEY (upload_id, part_number)
);

CREATE TABLE upload_skipped_rows (
  upload_id    INTEGER NOT NULL REFERENCES uploads(id),
  line_no      INTEGER NOT NULL,
  part_number  TEXT NOT NULL DEFAULT '',
  reason       TEXT NOT NULL
);

CREATE TABLE part_snapshots (         -- whole catalogue as it was BEFORE an upload was applied
  upload_id         INTEGER NOT NULL REFERENCES uploads(id),
  part_number       TEXT NOT NULL,
  description       TEXT NOT NULL,
  list_price_cents  INTEGER NOT NULL,
  stock             INTEGER NOT NULL,
  updated_at        TEXT NOT NULL,
  PRIMARY KEY (upload_id, part_number)
);

CREATE TABLE level_changes (
  id          INTEGER PRIMARY KEY,
  garage_id   INTEGER NOT NULL REFERENCES garages(id),
  old_level   TEXT NOT NULL,
  new_level   TEXT NOT NULL,
  changed_by  INTEGER NOT NULL REFERENCES users(id),
  changed_at  TEXT NOT NULL
);
```

### `db.py` behaviour

- `get_db()` opens `sqlite3.connect(app.config["DATABASE"], isolation_level=None)`, sets `row_factory = sqlite3.Row`, runs `PRAGMA foreign_keys = ON` and caches the connection on `g`.
- `isolation_level=None` means autocommit. **Every multi-statement write must go through `transaction(db)`**:

```python
@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
```

- `DATABASE` defaults to `os.path.join(app.instance_path, "ballykeel.sqlite")`. It can be overridden with env var `BALLYKEEL_DATABASE` (for example, to put the DB outside OneDrive). Call `os.makedirs(app.instance_path, exist_ok=True)`.
- Do not enable WAL mode. It creates `-wal` and `-shm` side files, which OneDrive syncs badly.

---

## 3. Core modules (pure)

### `core/pricing.py`

```python
LEVELS: dict[str, int] = {"bronze": 10, "silver": 15, "gold": 20}   # percent off list
LEVEL_LABELS = {"bronze": "Bronze", "silver": "Silver", "gold": "Gold"}

def discount_percent(level: str) -> int            # ValueError on unknown level
def price_for_level(list_price_cents: int, level: str) -> int
def format_eur(cents: int) -> str                  # 4850 -> "€48.50", 485000 -> "€4,850.00"
```

```python
def price_for_level(list_price_cents: int, level: str) -> int:
    pct = discount_percent(level)
    net = Decimal(list_price_cents) * (Decimal(100 - pct) / Decimal(100))
    return int(net.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
```

Rounding rule: discount the unit list price, then round half up to the nearest cent. Values were verified with Python before writing this plan:

| list cents | Bronze | Silver | Gold |
|---|---|---|---|
| 4850 | 4365 | 4123 | 3880 |
| 995 | 896 | 846 | 796 |
| 11200 | 10080 | 9520 | 8960 |
| 1420 | 1278 | 1207 | 1136 |
| 26500 | 23850 | 22525 | 21200 |
| 3990 | 3591 | **3392** | 3192 |
| 1 | 1 | 1 | 1 |
| 5 | 5 | 4 | 4 |

Float trap for the test suite and the note: `round(39.90 * 0.85, 2)` gives `33.91`, but the correct half-up result is `33.92`. In the demo catalogue the same thing happens for 18.90, 6.10, 21.50, 74.50, 39.50 and 23.90 at Silver.

### `core/csv_import.py`

```python
REQUIRED_COLUMNS = ("part_number", "description", "list_price", "stock")
MAX_DATA_ROWS = 20_000
MAX_PRICE_CENTS = 10_000_000        # €100,000.00 sanity cap
MAX_STOCK = 1_000_000
MAX_DESCRIPTION = 200
PART_NUMBER_RE = re.compile(r"^[A-Z0-9][A-Z0-9._/-]{0,39}$")

class CsvFileError(Exception):       # message is user-facing; whole file rejected

@dataclass(frozen=True)
class PartRow:
    line_no: int; part_number: str; description: str; list_price_cents: int; stock: int

@dataclass(frozen=True)
class SkippedRow:
    line_no: int; part_number: str; reason: str     # part_number "" if blank or unreadable

@dataclass
class ParseResult:
    rows: list[PartRow]
    skipped: list[SkippedRow]        # sorted by line_no
    notes: list[str]                 # e.g. "Ignored extra column(s): supplier"
    data_rows: int                   # non-blank data rows seen
    blank_rows: int
    @property
    def skipped_part_numbers(self) -> set[str]: ...   # non-empty normalised pns among skipped

def parse_parts_csv(data: bytes) -> ParseResult     # raises CsvFileError
def parse_price(text: str) -> int                   # raises ValueError(reason)
def parse_stock(text: str) -> int                   # raises ValueError(reason)
def normalise_part_number(text: str) -> str         # strip + upper
def normalise_header(name: str) -> str              # strip BOM/space, lower, spaces/hyphens -> "_"
```

**File-level checks.** Each raises `CsvFileError` with a plain-English message. No pending upload is created.

1. Empty bytes: "The file is empty."
2. Starts with `PK\x03\x04`: "This is an Excel workbook (.xlsx), not a CSV. In Excel use File > Save As > CSV UTF-8."
3. Contains `\x00`: "This doesn't look like a text CSV file."
4. Decode with `utf-8-sig`, which strips the Excel BOM. On `UnicodeDecodeError`, fall back to `cp1252` and add the note "File was not UTF-8; read as Windows-1252."
5. Read with `csv.reader(io.StringIO(text, newline=""))` and catch `csv.Error`, which becomes `CsvFileError`.
6. The header is line 1. Normalise it. Duplicate header names: error. Missing required columns: "Missing column(s): list_price, stock. Found: account_code, garage_name, .... This doesn't look like a parts price file." If the header has `;` and no `,`, add the hint "the file seems to use semicolons; save as CSV with commas". Column order is free. Extra columns are ignored and listed in `notes`.
7. No data rows after the header: "The file has a header but no parts."
8. More than `MAX_DATA_ROWS` data rows: error.
9. Zero valid rows after validation: "No valid rows found, nothing to import." Show the first few reasons. This prevents a replace upload from wiping the catalogue.

**Row-level rules.** Each failing row is skipped with its line number and reason. Line number = `reader.line_num` after reading the row, so quoted multi-line fields stay correct and the header is line 1.

- A fully blank row (all fields empty after strip) is ignored and counted in `blank_rows`. It is not reported as skipped.
- Field count: more fields than the header is allowed only if the extras are empty, since Excel leaves trailing commas. Otherwise: "expected 4 columns, found 5". Fewer fields: "expected 4 columns, found 3".
- `part_number`: blank gives "part number is missing". If it fails the regex after normalising: "part number has unexpected characters".
- `description`: blank gives "description is missing". Over 200 chars: "description is longer than 200 characters".
- `list_price`: strip and allow one leading `€`. Then require `^\d+(\.\d{1,2})?$`. Messages:
  - empty: "list price is missing"
  - leading `-`: "list price is negative"
  - contains `,`: "use plain numbers like 1250.00 (no thousands separators)"
  - more than 2 decimals: "list price has more than 2 decimal places"
  - other: "list price 'TBC' is not a number"
  - equals 0: "list price must be more than €0.00"
  - over the cap: "list price is above €100,000.00"

  Convert with `Decimal` to cents.
- `stock`: strip and require `^\d+$`. Messages: "stock is missing", "stock is negative", "stock must be a whole number" (for `2.5`), "stock 'lots' is not a number", and a cap at 1,000,000.
- Duplicates are checked after per-row validation. Group all rows that have a non-blank normalised part number, whether or not they were valid:
  - Group of 1: unchanged.
  - All rows valid and identical (description, price, stock): keep the first, and report each later copy as "identical duplicate of line N; imported once".
  - Anything else: skip **all** copies. Valid copies get the reason "part number BRK-1042 appears on lines 2, 8 with different values; all copies skipped". Invalid copies keep their own reason with " (also a duplicate part number)" added.

Expected result for `parts_sample.csv`:

- rows: FLT-0310 (995, 140), BAT-0075 (11200, 6), WPR-2400 (1420, 0), CLT-5531 (26500, 3)
- skipped: line 2 BRK-1042 (conflicting duplicate), line 7 EXH-7710 (list price is missing), line 8 BRK-1042 (conflicting duplicate)

### `core/catalogue_diff.py`

```python
@dataclass(frozen=True)
class Part:
    part_number: str; description: str; list_price_cents: int; stock: int

@dataclass(frozen=True)
class PartChange:
    old: Part; new: Part; fields: tuple[str, ...]   # subset of ("description","list_price","stock")

@dataclass
class CatalogueDiff:
    added: list[Part]
    changed: list[PartChange]
    unchanged_count: int
    not_in_file: list[Part]            # would be removed in replace mode
    kept_because_skipped: list[Part]   # absent from valid rows but named in a skipped row

REMOVAL_WARN_FRACTION = 0.20
PRICE_CHANGE_WARN_FRACTION = 0.50
SKIPPED_WARN_FRACTION = 0.50

def compute_diff(current: dict[str, Part], incoming: list[Part], skipped_part_numbers: set[str]) -> CatalogueDiff
def removals_for_mode(diff: CatalogueDiff, mode: str) -> list[Part]   # replace -> not_in_file, merge -> []
def build_warnings(diff: CatalogueDiff, mode: str, current_count: int, data_rows: int, skipped_count: int) -> list[str]
```

Warnings are plain strings:

- Replace mode with `current_count > 0` and `len(not_in_file) / current_count > 0.20`: "This will remove 25 of 35 parts (71%)."
- Any change where `abs(new - old) / old > 0.50`: "8 parts change price by more than 50%, e.g. BRK-1042 €48.50 -> €4,850.00". List up to 5 examples.
- `skipped_count / data_rows > 0.50`: "More than half the rows in this file were skipped."

The diff is the same for both modes. Only removals differ, so the preview can show both outcomes without re-uploading.

---

## 4. Data layer signatures

`data/users.py`
```python
def get_by_email(db, email: str) -> sqlite3.Row | None
def get_session_user(db, user_id: int) -> sqlite3.Row | None
    # users LEFT JOIN garages: id, email, role, display_name, garage_id,
    # garage_name, account_code, price_level
def create_user(db, *, email, password, role, display_name, garage_id=None, hash_method=None) -> int
def record_failed_login(db, user_id) / reset_failed_logins(db, user_id)   # stretch S1
```

`data/garages.py`
```python
def create_garage(db, *, account_code, name, town, price_level) -> int
def list_garages(db) -> list[sqlite3.Row]
def get_garage(db, garage_id: int) -> sqlite3.Row | None
def change_level(db, garage_id: int, new_level: str, staff_user_id: int) -> bool
    # ValueError if level unknown; LookupError if garage missing; False if unchanged.
    # UPDATE + INSERT level_changes in one transaction().
def recent_level_changes(db, limit: int = 20) -> list[sqlite3.Row]   # joined with garage and staff names
```

`data/parts.py`
```python
SEARCH_LIMIT = 50
def load_catalogue(db) -> dict[str, Part]
def count_parts(db) -> int
def search_parts(db, query: str, limit: int = SEARCH_LIMIT) -> tuple[list[sqlite3.Row], bool]  # (rows, more_exist)
def last_catalogue_update(db) -> str | None    # applied_at/rolled_back_at of latest catalogue change
```

Search rules:

- Strip the query and collapse whitespace. Fewer than 2 chars returns `([], False)`. Truncate to 100 chars.
- Split into at most 5 terms. Each term adds `(part_number LIKE ? ESCAPE '\' OR description LIKE ? ESCAPE '\')`, joined with AND. Escape `\`, `%` and `_` in the term before wrapping it in `%...%`.
- Order: `ORDER BY CASE WHEN part_number = ? THEN 0 WHEN part_number LIKE ? ESCAPE '\' THEN 1 ELSE 2 END, part_number`. The params are the upper-cased full query and a prefix pattern.
- Use `LIMIT limit + 1` and set `more_exist = len(rows) > limit`.
- SQLite LIKE is case-insensitive for ASCII, which is enough here.

`data/uploads.py`
```python
class UploadError(Exception)            # base, message user-facing
class UploadNotPending(UploadError)
class StaleCatalogue(UploadError)
class CannotUndo(UploadError)

def current_version(db) -> int
def create_pending_upload(db, *, user_id: int, filename: str, mode: str, parsed: ParseResult) -> int
def get_upload(db, upload_id: int) -> sqlite3.Row | None
def get_staged_parts(db, upload_id: int) -> list[Part]
def get_skipped_rows(db, upload_id: int) -> list[sqlite3.Row]
def staged_skipped_part_numbers(db, upload_id: int) -> set[str]
def list_uploads(db, limit: int = 50) -> list[sqlite3.Row]        # joined with user display names
def apply_upload(db, upload_id: int, *, mode: str, seen_version: int, user_id: int) -> CatalogueDiff
def discard_upload(db, upload_id: int, user_id: int) -> None
def undoable_upload_id(db) -> int | None
def rollback_upload(db, upload_id: int, user_id: int) -> None
```

`apply_upload` does all of this inside `transaction(db)`:

1. Load the upload. If status is not `pending`, raise `UploadNotPending` ("This upload was already applied or discarded"). This is the double-submit guard.
2. If `current_version(db) != seen_version`, raise `StaleCatalogue` ("The catalogue changed since you opened this preview. Please review it again.").
3. Recompute `compute_diff(load_catalogue, staged parts, skipped pns)`.
4. Snapshot: `INSERT INTO part_snapshots SELECT ?, part_number, description, list_price_cents, stock, updated_at FROM parts`.
5. Upsert the staged rows: `INSERT ... ON CONFLICT(part_number) DO UPDATE SET description=excluded.description, list_price_cents=..., stock=..., updated_at=excluded.updated_at`. Only upsert added and changed parts so unchanged ones keep their `updated_at`.
6. In replace mode, delete each part in `diff.not_in_file`. Parts in `kept_because_skipped` are never deleted.
7. `UPDATE catalogue_state SET version = version + 1`, then read the new version.
8. `UPDATE uploads SET status='applied', mode=?, applied_by=?, applied_at=?, added_count=?, changed_count=?, removed_count=?, version_after=? WHERE id=? AND status='pending'`, and assert `rowcount == 1`.

`undoable_upload_id`: the applied upload with the highest `version_after`, but only if `version_after == current_version(db)`. Otherwise `None`. This gives single-step undo of the latest catalogue change only.

`rollback_upload`: inside `transaction()`, check that `upload_id == undoable_upload_id(db)` or raise `CannotUndo`. Then `DELETE FROM parts`, `INSERT INTO parts SELECT ... FROM part_snapshots WHERE upload_id=?`, bump the version and set status to `rolled_back` with the who and when.

---

## 5. Web layer: routes

### Auth and session (`web/auth.py`, blueprint `auth`)

| Method | Path | Who | Behaviour |
|---|---|---|---|
| GET | `/` | anyone | anon -> `/login`; staff -> `/staff`; garage -> `/prices` |
| GET | `/login` | anyone | form (email, password). If already logged in, redirect home |
| POST | `/login` | anyone | see below |
| POST | `/logout` | logged in | `session.clear()`, flash "Logged out", redirect `/login` |

- `@bp.before_app_request load_logged_in_user`: `g.user = get_session_user(db, session.get("user_id"))`. If the id is in the session but the user no longer exists, clear the session. Because the user row and garage level are reloaded on every request, a staff level change takes effect on the garage's next request.
- POST `/login`:
  1. Lower-case and strip the email.
  2. Look up the user. If not found, still call `check_password_hash(DUMMY_HASH, password)` so the timing is roughly constant. `DUMMY_HASH` is computed once at import.
  3. On failure, re-render with status 401 and the one generic message: "Email or password is incorrect."
  4. On success, `session.clear()` (prevents session fixation), set `session["user_id"]`, set `session.permanent = True` and redirect to `/`.
  5. There is no `next` parameter, so there is no open-redirect risk.
- Guards (defined in `auth.py`):
  - `require_login()` returns a redirect to `/login` if `g.user is None`.
  - `require_role(role)`: anon is redirected to login, a logged-in user with the wrong role gets `abort(403)`.
  - These are attached at **blueprint level**, so no route can forget them: `garage_bp.before_request(lambda: require_role("garage"))` and `staff_bp.before_request(lambda: require_role("staff"))`.

### Garage (`web/garage.py`, blueprint `garage`)

| Method | Path | Behaviour |
|---|---|---|
| GET | `/prices?q=` | Search page and results for the logged-in garage |

- This is the only garage route, and it has **no URL converters or id parameters**. Level and garage come only from `g.user`. Any other query params (such as `garage_id` or `level`) are ignored.
- For each result the view computes `price_for_level(row["list_price_cents"], g.user["price_level"])` and passes display-ready values to the template: part number, description, your price, list price, stock text and stock class.
- Stock text: `0` shows "Out of stock", anything else shows "{n} in stock".
- States:
  - no query: hint ("Search by part number or description, e.g. BRK-1042 or brake pads focus")
  - 1 char: "Type at least 2 characters"
  - no results: "No parts match 'xyz'. Phone the counter if you need help."
  - more exist: "Showing the first 50 results. Add more words to narrow it down."
- Header shows garage name, account code and "Silver account: 15% off list. Prices ex VAT."
- Footer line: "Prices and stock as of {dublin_time(last_catalogue_update)}" (cuttable S5).

### Staff (`web/staff.py`, blueprint `staff`, prefix `/staff`)

| Method | Path | Behaviour |
|---|---|---|
| GET | `/staff` | Dashboard: part count, last change (who, when), pending uploads, Undo panel if `undoable_upload_id`, links |
| GET | `/staff/upload` | Form: file input (`accept=".csv"`), mode radios **with no default** (required), short help text for each mode |
| POST | `/staff/upload` | Validate file present, `.csv` extension (case-insensitive) and mode in `{"replace","merge"}`. Read bytes and call `parse_parts_csv`. `CsvFileError` re-renders the form with the message (400). On success, `create_pending_upload` and redirect to the detail page |
| GET | `/staff/uploads` | History table: id, when, who, filename, mode, status, valid/skipped, added/changed/removed, Undo button on the eligible row |
| GET | `/staff/uploads/<int:upload_id>` | If pending, show the **preview**. Otherwise show a read-only summary with skipped rows |
| POST | `/staff/uploads/<int:upload_id>/confirm` | Form fields `mode`, `seen_version`, `ack_warnings` |
| POST | `/staff/uploads/<int:upload_id>/discard` | Mark discarded (only if pending) |
| POST | `/staff/uploads/<int:upload_id>/undo` | Requires checkbox `confirm_undo`, then `rollback_upload` |
| GET | `/staff/garages` | Table of garages: name, code, town, current level (badge) and a small form per row with a level `<select>` and Save. Below it, recent level changes |
| POST | `/staff/garages/<int:garage_id>/level` | Validate `level` in `LEVELS` (else 400 with flash), 404 if the garage is missing, `change_level`, flash "O'Brien Motors moved from Silver to Gold" or "No change" |
| GET | `/staff/parts?q=` | Stretch S2: staff catalogue search showing list price, stock and all three level prices |

The preview page (pending upload) shows, in this order:

1. Header with filename, uploader, time and file notes.
2. Warnings box. If there are warnings, a required checkbox "I've read the warnings and want to go ahead".
3. Summary counts: rows in file, valid, skipped, blank ignored, new, changed, unchanged, not in file.
4. Mode block: a radio pre-selected with the mode chosen at upload, showing both outcomes. "Replace: N parts not in this file will be removed." "Merge: they stay as they are." Also: "M parts named in skipped rows are kept unchanged in both modes."
5. Tables for new parts, changed parts (old -> new for each changed field, with big price changes highlighted), parts that replace mode would remove, and skipped rows (line, part number, reason). Show the first 200 rows of each table with "and N more".
6. A form with a hidden `seen_version = current_version(db)` captured at render time, plus Confirm and Discard buttons.

The confirm handler, step by step:

1. Parse `mode` (must be replace or merge) and `seen_version` (int, else 400).
2. Recompute the diff and the warnings for the posted mode. If there are warnings and `ack_warnings` is missing, flash and redirect back to the preview.
3. Call `apply_upload`.
4. On `StaleCatalogue`, flash and redirect to the preview, which now shows the fresh diff. On `UploadNotPending`, flash "already applied" and redirect to the detail page.
5. On success, flash "Catalogue updated: 3 new, 1 changed, 0 removed. You can undo this from the dashboard." and redirect to `/staff`.

### Errors and app config (`__init__.py`, `web/errors.py`)

- `SECRET_KEY = os.environ.get("BALLYKEEL_SECRET_KEY")`. If it is missing and the app isn't in testing, use `secrets.token_hex(32)` and log a warning: "BALLYKEEL_SECRET_KEY not set; using a random key, sessions reset on restart."
- `MAX_CONTENT_LENGTH = 2 * 1024 * 1024`. The 413 handler renders `error.html` with "File too large (max 2 MB)."
- `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE="Lax"`, `SESSION_COOKIE_SECURE` from env `BALLYKEEL_SECURE_COOKIES=1` (off locally), `PERMANENT_SESSION_LIFETIME=timedelta(hours=8)`.
- `CSRFProtect(app)` with `WTF_CSRF_TIME_LIMIT=None`, so the token lives as long as the session. Without this a preview left open for more than an hour fails on confirm. Every POST form includes `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">`. The `CSRFError` handler returns 400: "This form expired. Go back, refresh and try again."
- `PASSWORD_HASH_METHOD` config: `None` means the werkzeug default (scrypt). Tests set `"pbkdf2:sha256:1000"` for speed.
- An `after_request` hook sets security headers:
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: same-origin`
  - `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; form-action 'self'`
  - `Cache-Control: no-store` whenever `g.user` is set, so the back button after logout on a shared counter PC doesn't show prices
- Error handlers for 400, 403 ("This page isn't available for your account."), 404, 413 and 500 all use `error.html`.
- Register the Jinja filters `eur` (format_eur) and `dublin_time`.
- Templates never use `|safe`. Autoescape stays on.
- No inline `<script>`, because the CSP forbids it. No JS is needed.
- No inline `style="..."` attributes or `<style>` blocks either: `default-src 'self'` also blocks inline styles. All styling goes in `static/css/style.css`.

### CLI (`cli.py`)

- `flask --app ballykeel init-db [--yes]`: drop and recreate tables from schema.sql. Prompts with `click.confirm` unless `--yes`.
- `flask --app ballykeel seed-demo [--yes]`: runs init-db, then creates:
  - staff `counter@ballykeel.test` / `Counter-Demo-2026!` ("Ballykeel Counter")
  - BK-1001 Murphy's Garage, Mallow, **Bronze**: `murphys@garage.test` / `Bronze-Demo-2026!`
  - BK-1002 O'Brien Motors, Killarney, **Silver**: `obrien@garage.test` / `Silver-Demo-2026!`
  - BK-1003 Shannonside Autos, Nenagh, **Gold**: `shannonside@garage.test` / `Gold-Demo-2026!`

  Then it imports `sample_data/parts_catalogue.csv` through the same path as staff: `parse_parts_csv`, then `create_pending_upload(mode="merge")`, then `apply_upload`. Upload #1 appears in history, attributed to the staff user. It prints the logins. The README states these passwords are demo-only. The apostrophe in O'Brien doubles as an escaping check.

---

## 6. Sample data files

`sample_data/parts_sample.csv`: copy the brief's 8 lines exactly (header plus 7 rows, `\n` endings, no BOM).

`sample_data/parts_catalogue.csv` has 35 rows. It overlaps the sample file so that uploading the sample shows changes, and it includes a 0-stock part for the "Out of stock" display.

```
part_number,description,list_price,stock
BRK-1042,Front brake pads Ford Focus 2015-2018,48.50,22
BRK-1043,Rear brake pads Ford Focus 2015-2018,39.90,14
BRK-2210,Front brake discs pair VW Golf Mk7,96.00,5
BRK-3305,Brake fluid DOT 4 1L,11.40,48
FLT-0310,Oil filter VW 1.6 TDI,9.50,120
FLT-0422,Oil filter Toyota 1.4 D-4D,8.75,64
FLT-1180,Air filter Ford Fiesta 1.25,15.60,31
FLT-2051,Cabin pollen filter Nissan Qashqai,18.90,12
FLT-3007,Fuel filter Peugeot 1.6 HDi,24.30,9
BAT-0075,075 car battery 12V 60Ah,109.00,8
BAT-0096,096 car battery 12V 70Ah,128.00,4
BAT-0110,110 car battery 12V 80Ah AGM,189.00,2
WPR-2400,Wiper blade 24 inch,14.20,4
WPR-1800,Wiper blade 18 inch,11.80,27
WPR-RR12,Rear wiper blade 12 inch,9.40,16
CLT-5531,Clutch kit Toyota Corolla 2009-2013,265.00,3
CLT-6120,Clutch kit VW Golf 1.6 TDI 2013-2019,289.00,2
EXH-7710,Exhaust clamp 50mm,6.80,15
EXH-7725,Exhaust rubber hanger universal,4.20,60
EXH-8100,Rear silencer Ford Focus 1.6 2011-2018,138.00,1
SPK-0101,Spark plug NGK standard,6.10,200
SPK-0220,Glow plug Bosch 1.6 TDI,21.50,18
BLT-4401,Timing belt kit Skoda Octavia 2.0 TDI,172.00,3
BLT-1290,Auxiliary drive belt 6PK1290,19.80,11
SUS-3101,Front shock absorber Ford Fiesta 2013-2017,74.50,6
SUS-3150,Front coil spring VW Polo 2010-2017,46.00,0
SUS-4022,Anti-roll bar drop link Toyota Yaris,17.30,20
LMP-H7-55,Headlamp bulb H7 12V 55W,5.90,85
LMP-H4-60,Headlamp bulb H4 12V 60/55W,5.40,70
LMP-W5W,Sidelight bulb W5W pack of 10,4.80,40
OIL-5W30-5,Engine oil 5W-30 fully synthetic 5L,42.00,36
OIL-5W40-5,Engine oil 5W-40 diesel 5L,39.50,22
ADB-1001,AdBlue 10L,16.50,30
CLN-0500,Coolant antifreeze concentrate 5L,23.90,19
TYR-VLV,Tyre valve TR413 pack of 50,12.00,0
```

Uploading `parts_sample.csv` against this catalogue in merge mode should show 0 new, 3 changed (FLT-0310 price and stock, BAT-0075 price and stock, WPR-2400 stock 4 -> 0), 1 unchanged (CLT-5531), and 3 skipped rows (lines 2, 7, 8). In replace mode, 29 parts would be removed, which triggers the removal warning. BRK-1042 and EXH-7710 are kept because they are named in skipped rows. The implementer must assert the exact numbers in a test (see T-U9).

`sample_data/parts_wrong_file.csv` is a customer list and must be rejected at file level:
```
account_code,garage_name,town,phone,price_level
BK-1001,Murphy's Garage,Mallow,021 000 0001,Bronze
BK-1002,O'Brien Motors,Killarney,064 000 0002,Silver
BK-1003,Shannonside Autos,Nenagh,067 000 0003,Gold
```

`sample_data/parts_suspicious_update.csv` has the right headers but prices in cents and only 8 parts. It triggers the price warning in both modes and the removal warning in replace mode:
```
part_number,description,list_price,stock
BRK-1042,Front brake pads Ford Focus 2015-2018,4850,22
FLT-0310,Oil filter VW 1.6 TDI,995,140
BAT-0075,075 car battery 12V 60Ah,11200,6
WPR-2400,Wiper blade 24 inch,1420,0
CLT-5531,Clutch kit Toyota Corolla 2009-2013,26500,3
SPK-0101,Spark plug NGK standard,610,200
OIL-5W30-5,Engine oil 5W-30 fully synthetic 5L,4200,36
ADB-1001,AdBlue 10L,1650,30
```

`sample_data/parts_bad_rows.csv` must be saved as UTF-8 because of the `€`. It has one row per class, plus a blank line before the last row:
```
part_number,description,list_price,stock
GOOD-001,Valid part for comparison,10.00,5
,Missing part number,12.00,3
BAD-002,Price is text,TBC,4
BAD-003,Negative price,-5.00,4
BAD-004,Zero price,0.00,4
BAD-005,Too many decimals,12.345,4
BAD-006,Negative stock,12.00,-3
BAD-007,Stock not a whole number,12.00,2.5
BAD-008,Stock is text,12.00,lots
BAD-009,Too few columns,12.00
BAD-010,Too many columns,12.00,4,extra
BAD-011,,12.00,4
OK-012,Euro sign and spaces are fine, €12.50 ,7
DUP-013,Identical duplicate,8.00,2
DUP-013,Identical duplicate,8.00,2
BAD-014,Thousands separator,"1,250.00",1

BAD 015!,Odd characters in part number,3.00,1
```
Expected: 3 valid (GOOD-001, OK-012 at 1250 cents, DUP-013 once), 14 skipped, 1 blank. More than half skipped, so it warns.

---

## 7. UI (planned at page level; the implementer must invoke the `frontend-design` skill before writing any template or CSS)

- **Style**: practical trade-counter look. High contrast, large type, mobile-first single column, widening to a table on desktop. Wordmark: "BALLYKEEL" in a bold condensed stack with "Motor Factors" underneath, in CSS text. `favicon.svg` is a simple "B" mark. One accent colour. Level badges in bronze, silver and gold tones, with text labels so colour is never the only cue.
- **base.html**: header with wordmark and, when logged in, the user's name, level badge (garages) or "Staff", and a Log out button (POST form). Flash messages. Main container. Staff get a nav: Dashboard, Upload, History, Garages (plus Parts if S2 is built).
- **login.html**: centred card with email, password and submit, the generic error area, and a small note "Accounts are set up by Ballykeel. Phone the counter for help."
- **garage/prices.html**: big search box at the top (GET form, `autofocus`, `type="search"`, `autocomplete="off"`). Result cards on mobile show the part number (monospace), description, **your price** (largest text, "ex VAT"), list price (small, struck-through style or "List €48.50") and a stock pill (green "22 in stock" or red "Out of stock"). On wide screens the cards become a table.
- **Staff pages**: plain tables. The preview uses coloured section headers (new, changed, removed, skipped) and a warning box with a strong border. Confirm is a primary button; Discard is secondary. The Undo button sits in a bordered "danger" panel with its checkbox.
- Accessibility: labels on every input, visible focus styles, buttons at least 44px tall.

---

## 8. Tests (pytest). Temp DB per test

### `tests/conftest.py`
- `app` fixture: `create_app({"TESTING": True, "DATABASE": str(tmp_path / "test.sqlite"), "SECRET_KEY": "test", "WTF_CSRF_ENABLED": False, "PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000"})`. Inside an app context, call `init_db()` and seed with helpers: the staff user, the 3 garages with the same emails, passwords and levels as the demo, and a small catalogue inserted with the real import path. The catalogue contains BRK-1042 4850/22, BRK-1043 3990/14, FLT-0310 950/120, WPR-2400 1420/0 and EXH-7710 680/15.
- `client` fixture, plus `login(client, email, password)` and `logout(client)` helpers.
- `upload(client, content: bytes, mode="merge", filename="parts.csv")`: posts multipart and returns the response.
- `SAMPLE = Path(__file__).parents[1] / "sample_data"`.

### `test_pricing.py` (pure)
- P1: the parametrised table from section 3, every row for all 3 levels.
- P2: float trap: `price_for_level(3990, "silver") == 3392`.
- P3: half-up at exactly .5: `price_for_level(4850, "silver") == 4123` and `price_for_level(5, "bronze") == 5`.
- P4: unknown level raises `ValueError`.
- P5: `format_eur` gives `"€0.01"`, `"€48.50"` and `"€4,850.00"`.

### `test_csv_import.py` (pure)
- C1: the sample file gives exactly the 4 expected rows with the right cents and stock, and skipped lines [2, 7, 8] with the stated reasons.
- C2: a UTF-8 BOM with mixed-case or spaced headers (`"\ufeffPart Number, Description ,LIST_PRICE,Stock"`) parses.
- C3: a cp1252 file containing `€` parses, with a note.
- C4: one test per row-level class (parametrised over the `parts_bad_rows.csv` cases), checking the line number and a reason substring.
- C5: identical duplicates import once and report the later line.
- C6: conflicting duplicates skip all copies. A valid and an invalid copy of the same pn also skip both.
- C7: a blank row is ignored and counted. A trailing empty extra field is accepted.
- C8: column order swapped still works. An extra column is ignored, with a note.
- C9: file-level errors raise `CsvFileError`: empty bytes; header only; wrong headers (the `parts_wrong_file.csv` content, message mentions the missing columns); xlsx magic bytes; NUL bytes; duplicate header; semicolon-delimited (hint in message); all rows invalid; more than `MAX_DATA_ROWS` rows (monkeypatch the constant smaller).
- C10: a quoted description with a comma and a newline parses, and the line numbers of later rows stay correct.
- C11: lower-case part numbers are upper-cased.

### `test_catalogue_diff.py` (pure)
- D1: added, changed (with the right fields), unchanged and not_in_file classification.
- D2: a pn in the skipped set goes to `kept_because_skipped`, not `not_in_file`.
- D3: `removals_for_mode` returns nothing for merge and `not_in_file` for replace.
- D4: warnings: the removal threshold just under and just over 20% (replace only); a price change over 50% up and down; skipped over 50%; no warnings for a normal update; empty current catalogue gives no removal warning.

### `test_auth.py`
- A1: good login for each role redirects to the right home.
- A2: wrong password and unknown email give the same message and the same status (401).
- A3: logout clears the session, and `/prices` then redirects to `/login`.
- A4: login clears any pre-existing session keys (set a key with `session_transaction`, log in, check it is gone).
- A5: CSRF enforced. An app with `WTF_CSRF_ENABLED=True` rejects POST `/login` without a token (400). Fetch the token from the GET `/login` HTML with a regex, POST with it and get 302.
- A6: response headers include `X-Frame-Options`, `Content-Security-Policy`, and `Cache-Control: no-store` on `/prices` when logged in.
- A7 (stretch S1): 5 failures lock the account. A correct password is then refused with the same generic message, and the lock expires (monkeypatch time).

### `test_isolation.py` (answers Mary's Q1)
- I1: the Bronze garage searching "BRK-1042" sees `€43.65` and does **not** see `€41.23` (Silver) or `€38.80` (Gold). Repeat for Silver and Gold, each seeing only its own price.
- I2: Bronze `GET /prices?q=BRK-1042&garage_id=3&level=gold&user_id=4` still shows `€43.65`.
- I3: every URL rule whose endpoint starts with `garage.` has an empty `rule.arguments` (introspect `app.url_map`).
- I4: the garage page HTML contains only the logged-in garage's name. No other garage name appears anywhere (check all 3 seeded names).
- I5: a garage gets 403 on every staff URL: GET `/staff`, `/staff/upload`, `/staff/uploads`, `/staff/uploads/1`, `/staff/garages`; POST `/staff/upload`, `/staff/uploads/1/confirm`, `/staff/uploads/1/undo`, `/staff/garages/1/level` (level unchanged afterwards).
- I6: staff get 403 on `/prices`.
- I7: anon: walk `app.url_map`, skipping `static` and `auth.*`, substitute 1 for int args, and assert GET (or POST where that is the only method) returns 302 to `/login`.
- I8: escaping. A part whose description is `<script>alert(1)</script>` renders escaped (`&lt;script&gt;`) in garage results.

### `test_search.py`
- S1: part number partial and case-insensitive (`brk-10` finds BRK-1042 and BRK-1043).
- S2: description multi-word AND (`brake focus rear` finds BRK-1043 only).
- S3: exact part number match sorts first.
- S4: `%` and `_` are treated literally (`"%"` returns no rows rather than everything).
- S5: a 1-char query shows the "at least 2 characters" message and no results. An empty query shows the hint.
- S6: no-results message, with the query escaped in it.
- S7: the limit. Insert 60 matching parts, get 50 shown plus the "Showing the first 50" message.
- S8: stock display shows "Out of stock" for WPR-2400 and "22 in stock" for BRK-1042.

### `test_upload_flow.py` (answers Mary's Q2)
- U1: the **preview does not modify the DB**. Upload the sample as staff: the parts table is byte-for-byte identical (compare `load_catalogue` before and after), the version is unchanged and the upload status is `pending`. The preview page lists the skipped lines 2, 7 and 8 with their reasons.
- U2: confirm in merge mode applies added and changed, removes nothing and bumps the version.
- U3: confirm in replace mode removes parts not in the file, but keeps parts named in skipped rows (BRK-1042 and EXH-7710 survive the sample upload).
- U4: changing the mode on the preview form is honoured (upload as merge, confirm as replace, so removals happen).
- U5: **undo restores** the exact previous catalogue (dict equality) and status becomes `rolled_back`. A second undo is refused. Undoing an older upload after a newer one was applied is refused.
- U6: **stale preview rejected**. Open preview A (capture `seen_version`), apply upload B, then post confirm A with the old `seen_version`. A is not applied and the catalogue still equals the state after B.
- U7: **double submit**. Confirm twice. The second gets the "already applied" flash and the catalogue is unchanged by the second post.
- U8: warnings require acknowledgement. The suspicious file in replace mode without `ack_warnings` is not applied; with it, it is applied.
- U9: exact counts for the sample against the test catalogue. Write the numbers into the test after computing them by hand from the conftest catalogue.
- U10: route-level file errors: no file, `.xlsx` extension, wrong headers, empty file, missing mode. Each gives 400 with the message, **no pending upload row is created** and the catalogue is unchanged.
- U11: oversized. With `MAX_CONTENT_LENGTH=1024`, posting 2 KB gives 413 with the friendly message.
- U12: discard sets status `discarded`. Confirm after discard is refused.
- U13: the history page lists uploads with the uploader name and counts.

### `test_staff_levels.py`
- L1: staff move Bronze to Gold. The garage's **next lookup** shows the Gold price (log in as the garage after the change, and also run with an already-logged-in garage client before and after).
- L2: an audit row exists with old, new, staff id and a timestamp. It shows on `/staff/garages`.
- L3: an invalid level (`"platinum"`) gives 400 and no change. An unknown garage id gives 404. Setting the same level gives "No change" and no audit row.

Target: about 70 test cases including parametrised ones, all passing with `python -m pytest`.

---

## 9. Build order (core first, about 3.5 to 4 hours)

Each step ends with `python -m pytest` green, a `BUILD_LOG.md` update (prompts used, decisions, AI mistakes caught) and the commit shown. Use the commit attribution lines from the session instructions.

| # | Time | Step | Files | Verify | Commit |
|---|---|---|---|---|---|
| 0 | 10m | Scaffold: create folder, `git init`, `.gitignore`, `requirements.txt`, `pytest.ini`, empty package dirs, `BUILD_LOG.md` (template headings: Prompts, Decisions, AI mistakes caught), all 5 sample CSVs | root files, `sample_data/*` | `python -m venv .venv`; `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`; `python -c "import flask, flask_wtf, zoneinfo; zoneinfo.ZoneInfo('Europe/Dublin')"` | "Scaffold project and sample data" |
| 1 | 20m | `core/pricing.py` + `test_pricing.py` | core, tests | pytest | |
| 2 | 35m | `core/csv_import.py` + `test_csv_import.py` | core, tests | pytest; sample gives the expected 4 rows | |
| 3 | 15m | `core/catalogue_diff.py` + `test_catalogue_diff.py` | core, tests | pytest | "Pure pricing, CSV parsing and diff with tests" |
| 4 | 30m | App factory, config, security headers, `db.py`, `schema.sql`, `timefmt.py`, `data/users.py`, `data/garages.py`, `web/auth.py`, `web/errors.py`, `cli.py` (init-db and seed-demo, catalogue import added in step 6), `base.html`, `login.html`, `error.html`, conftest, `test_auth.py` | as listed | pytest; `flask --app ballykeel seed-demo --yes`; `flask --app ballykeel run --debug` and log in manually | "App skeleton, auth, seed" |
| 5 | 25m | `data/parts.py` search, `web/garage.py`, `garage/prices.html`, `test_search.py`, `test_isolation.py` (staff parts of I5 can come in step 6) | | pytest; manual search as each garage | "Garage price lookup with isolation tests" |
| 6 | 50m | `data/uploads.py`, staff blueprint (dashboard, upload, detail/preview, confirm, discard, history, undo), templates, seed-demo imports the catalogue, `test_upload_flow.py`, finish I5 | | pytest; manual demo with all 5 sample files | "Staff upload with preview, confirm and undo" |
| 7 | 15m | Garages page, level change, audit, `test_staff_levels.py` | | pytest | "Staff price level changes with audit" |
| 8 | 25m | UI pass with the `frontend-design` skill: CSS, wordmark, mobile layout, states | templates, `style.css`, `favicon.svg` | Manual at 375px and desktop width; pytest still green | "UI styling" |
| 9 | 20m | README (PowerShell steps, logins, design notes, test command), `docs/MARY_REPLY.md`, `docs/SUBMISSION_NOTE.md`, finalise BUILD_LOG. Run the humanizer skill on all prose | docs | Word count of the Mary reply under 250; README steps re-run from a clean clone into a fresh venv | "Docs and submission drafts" |

**Stretch goals** (only after step 9, each independent and cuttable):
- S1: login lockout. 5 failures lock the account for 15 min, using the generic message. The login page says "After 5 wrong attempts an account is paused for 15 minutes."
- S2: `/staff/parts` staff catalogue search showing all level prices.
- S3: hyphen and space-insensitive part number search (`brk1042` finds `BRK-1042`).
- S4: multi-step undo (restore to before any earlier upload).
- S5: the "prices and stock as of" line on the garage page.

If time runs short, cut in this order: S-items, then the depth of step 8 polish. Steps 0 to 7 and 9 are the core.

---

## 10. Validation approach

- Automated: `python -m pytest` (the whole suite) and `python -m compileall -q ballykeel tests` as a syntax check. There is no linter, and adding one is out of scope.
- Smoke run (PowerShell, from the project folder):
  ```powershell
  .\.venv\Scripts\Activate.ps1
  flask --app ballykeel seed-demo --yes
  flask --app ballykeel run --debug
  ```
  Then walk through:
  1. Log in as each garage and search `brake`, `BRK-1042` and `zz`.
  2. Log in as staff and upload `parts_sample.csv` (merge), check the preview, confirm, then undo.
  3. Upload `parts_wrong_file.csv` and confirm it is rejected.
  4. Upload `parts_suspicious_update.csv` (replace), check the warnings and that it is blocked without the tick.
  5. Upload `parts_bad_rows.csv` and check the reasons.
  6. Change O'Brien to Gold, log in as O'Brien and check the price changed.
  7. Log out, press back, and confirm no price page is shown from cache.
- Checklist against this plan: every route in section 5 exists, no garage route has arguments, every POST form has a csrf_token, no `float(` in `ballykeel/` (grep), no f-string or `%` formatting inside SQL strings (grep `execute(f"`), and no `|safe` in templates (grep).
- README test: follow the README steps exactly in a fresh PowerShell window.

---

## 11. Decisions on open points (copy into SUBMISSION_NOTE and BUILD_LOG)

1. Decision: garages see the list price as well as their own price. Reason: list price is the same for every customer and is what they quote from, so seeing it lets them check their discount. Other levels' prices and other customers are never shown. If Mary prefers otherwise, it is a one-line template change.
2. Decision: prices are shown ex VAT only, labelled "ex VAT". Reason: the brief says all prices are ex VAT, and trade customers reclaim VAT.
3. Decision: discount percentages live in code (`core/pricing.py`), not the DB. Reason: one source of truth, tested. Editing them from the UI is a next step.
4. Decision: discount is applied per unit price, rounded half up to the cent with Decimal. Money is stored as integer cents. Reason: matches how a counter quotes a price and avoids float errors (39.90 at Silver is €33.92, not €33.91).
5. Decision: part numbers are trimmed and upper-cased. Reason: `brk-1042` and `BRK-1042` are the same part.
6. Decision: identical duplicate rows are imported once and the extra copies reported. Conflicting duplicates skip all copies, including when one copy is itself invalid. Reason: when the file disagrees with itself, guessing is worse than asking staff to fix it.
7. Decision: a price of zero is rejected, while zero stock is allowed. A leading € and surrounding spaces are accepted. Thousands separators and more than 2 decimals are rejected. Reason: a €0 part is almost certainly a mistake, and ambiguous number formats should be fixed at source.
8. Decision: column order is free, header case and spacing are normalised, extra columns are ignored with a note, and fully blank rows are ignored. Reason: Excel exports vary, and none of these change the meaning of the data.
9. Decision: a file with zero valid rows is rejected outright. Reason: it would otherwise let a replace upload empty the catalogue.
10. Decision: in replace mode, parts named in skipped rows are kept unchanged. Reason: a typo in one price should not delete that part from the catalogue.
11. Decision: the mode radio has no default on the upload form and can be changed on the preview. Reason: staff choose deliberately each time and see both outcomes before confirming.
12. Decision: warnings need an explicit tick before confirming. Reason: this is the Friday-evening safeguard, so a big mistake can't happen with one click.
13. Decision: single-step undo (latest catalogue change only), backed by full snapshots. Reason: it covers "wrong file on Friday" and is easy to reason about. Multi-step restore is a next step.
14. Decision: stale previews are detected with a catalogue version number, and double submits with a pending-status check inside one `BEGIN IMMEDIATE` transaction. Reason: simple, and correct even with two staff at once.
15. Decision: staff can't open the garage price page, and garages get 403 on staff pages. Reason: a clean separation of roles that is easy to test.
16. Decision: login is by email, with no `next` redirect and a session lifetime of 8 hours. Reason: simplest secure option, no open redirect, and a working day at the counter.
17. Decision: search needs at least 2 characters, matches all words, and shows at most 50 results. Reason: stops dumping the whole catalogue and keeps the phone UI fast.
18. Decision: login lockout is a stretch goal (S1). Reason: worth having, but lower priority than isolation and upload safety for a local demo.
19. Decision: the seed imports the demo catalogue through the normal upload code. Reason: one code path writes the catalogue, and history shows upload #1.
20. Decision: limits are 2 MB per file and 20,000 rows. Reason: well above a 150-customer parts list, and they stop accidental huge files.

---

## 12. Writing deliverables (drafted in step 9 from what was actually built)

- **README.md**:
  - what it is
  - features
  - PowerShell setup (venv, `Activate.ps1`, and if blocked, `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` or calling `.\.venv\Scripts\python.exe` directly)
  - `pip install -r requirements.txt`, `flask --app ballykeel seed-demo --yes`, `flask --app ballykeel run --debug`, `python -m pytest`
  - optional env vars `BALLYKEEL_SECRET_KEY`, `BALLYKEEL_DATABASE`, `BALLYKEEL_SECURE_COOKIES`
  - test logins table (1 staff, 3 garages with levels)
  - demo script using the sample files
  - project layout (the three layers)
  - security notes
  - OneDrive caveat: .gitignore does not stop OneDrive syncing `.venv` (thousands of files) or locking SQLite files. Suggest pausing sync while working, or creating the venv and DB outside OneDrive (for example `python -m venv $env:LOCALAPPDATA\venvs\ballykeel` and `$env:BALLYKEEL_DATABASE`).
- **docs/MARY_REPLY.md** (under 250 words, plain English). It answers:
  - Q1: no. The site works out who you are only from your login, there is no page where a customer number can be typed or changed, prices are worked out on our server, and automated tests try to break this.
  - Q2: nothing changes until staff check a preview. Wrong files like customer lists are refused, big changes are flagged, and one-click undo plus history shows who did what.
  - Q3: a fair worry. Mention the tests, that every line was reviewed and can be explained, and what is still needed before going live: HTTPS hosting, backups, an independent check.
- **docs/SUBMISSION_NOTE.md** (half a page): what was built; next steps (hosting with HTTPS and backups, password reset, staff-managed accounts, inc-VAT view, multi-step restore, editable discount rates); one real AI mistake from BUILD_LOG and how it was caught (test or review); 2 or 3 key prompts.
- Run the humanizer skill on all three, keep every fact, and use no em or en dashes.

---

## 13. Risks and edge cases

- **OneDrive**: syncing `.venv` and `instance/` can slow things down or lock the SQLite file ("database is locked"). Mitigation: the README caveat, the `BALLYKEEL_DATABASE` override, and no WAL mode.
- **Windows time zones**: without `tzdata`, `ZoneInfo("Europe/Dublin")` fails. Verified in step 0.
- **413 on the dev server**: the Werkzeug dev server may reset the connection instead of showing the 413 page for very large uploads in a real browser. The test client shows the handler works. Mention this in the README if it shows up.
- **CSRF token expiry**: handled with `WTF_CSRF_TIME_LIMIT=None`. Clearing the session at login also rotates the token.
- **Autocommit and transactions**: with `isolation_level=None`, a write outside `transaction()` commits statement by statement. Reviewers should grep for `execute("INSERT|UPDATE|DELETE` outside `transaction` blocks.
- **SQLite LIKE** only case-folds ASCII, so accented descriptions match case-sensitively. Acceptable for this data.
- **Snapshot growth**: each apply copies the whole catalogue. Fine at a few thousand parts. Pruning old snapshots is a next step.
- **Single-step undo**: if a second upload is applied before the mistake is noticed, the first can't be undone from the UI. This is stated to Mary as a next step (S4).
- **Excel quirks not handled**: leading zeros already stripped by Excel, and scientific notation in part numbers. These fail validation and are reported per row.
- **Local only**: no HTTPS, and the cookies aren't `Secure`. The isolation answer to Mary assumes HTTPS once hosted; say so in the reply and the note.
- **Demo passwords** are in the README and seed code by design. They are clearly labelled demo-only and must be changed before any real use.
- **Scope creep**: keep stretch items behind the core milestones so a working, tested core is committed by about the 3h15 mark.
