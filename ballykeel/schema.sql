PRAGMA user_version = 2;
DROP TABLE IF EXISTS account_events;
DROP TABLE IF EXISTS rate_changes;
DROP TABLE IF EXISTS discount_rates;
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
  is_active             INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
  must_change_password  INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0,1)),
  failed_logins         INTEGER NOT NULL DEFAULT 0 CHECK (failed_logins >= 0),
  locked_until          TEXT,                   -- ISO UTC; login refused until then
  session_version       INTEGER NOT NULL DEFAULT 0,  -- bumped on every password change
  CHECK ((role = 'garage' AND garage_id IS NOT NULL) OR
         (role = 'staff'  AND garage_id IS NULL))
);
-- One login per garage. Staff rows have garage_id NULL and are not affected.
CREATE UNIQUE INDEX users_one_login_per_garage ON users(garage_id) WHERE garage_id IS NOT NULL;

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
  discarded_at    TEXT,
  snapshot_pruned INTEGER NOT NULL DEFAULT 0 CHECK (snapshot_pruned IN (0,1))  -- saved copy removed to save space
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

-- Percent off list for each trade level. Staff can edit these on the Rates page.
-- The seed values must equal DEFAULT_RATES in core/pricing.py.
CREATE TABLE discount_rates (
  level    TEXT PRIMARY KEY CHECK (level IN ('bronze','silver','gold')),
  percent  INTEGER NOT NULL CHECK (percent BETWEEN 0 AND 50)
);
INSERT INTO discount_rates (level, percent) VALUES ('bronze',10),('silver',15),('gold',20);

CREATE TABLE rate_changes (
  id           INTEGER PRIMARY KEY,
  level        TEXT NOT NULL,
  old_percent  INTEGER NOT NULL,
  new_percent  INTEGER NOT NULL,
  changed_by   INTEGER NOT NULL REFERENCES users(id),
  changed_at   TEXT NOT NULL
);

-- Staff actions on garage logins. Details never contain a password.
CREATE TABLE account_events (
  id       INTEGER PRIMARY KEY,
  user_id  INTEGER NOT NULL REFERENCES users(id),
  action   TEXT NOT NULL CHECK (action IN ('created','details_changed','disabled','enabled','unlocked','password_reset')),
  details  TEXT NOT NULL DEFAULT '',
  done_by  INTEGER NOT NULL REFERENCES users(id),
  done_at  TEXT NOT NULL
);
