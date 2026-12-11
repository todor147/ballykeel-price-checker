#!/usr/bin/env bash
# Set up the Ballykeel price checker on PythonAnywhere. Safe to run again.
# Usage: bash deploy/pythonanywhere_setup.sh [python3.11|python3.12|python3.13]
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
VENV="$HOME/.virtualenvs/ballykeel"
SECRET_FILE="$HOME/.ballykeel_secret"
DATA_DIR="$HOME/ballykeel-data"
DB_FILE="$DATA_DIR/ballykeel.sqlite"
WSGI_DIR="${BALLYKEEL_WSGI_DIR:-/var/www}"
WSGI_SRC="$PROJECT/deploy/pythonanywhere_wsgi.py"

# The WSGI file imports the app from ~/ballykeel-price-checker, so the code must live there.
if [ ! "$PROJECT" -ef "$HOME/ballykeel-price-checker" ]; then
    echo "This project is in $PROJECT, but the WSGI file expects it in $HOME/ballykeel-price-checker." >&2
    echo "Clone it there (git clone ... ~/ballykeel-price-checker) and run the script from that copy." >&2
    exit 1
fi

PY="${1:-}"
if [ -z "$PY" ]; then
    for candidate in python3.13 python3.12 python3.11; do
        if command -v "$candidate" >/dev/null 2>&1; then
            PY="$candidate"
            break
        fi
    done
fi
if [ -z "$PY" ] || ! command -v "$PY" >/dev/null 2>&1; then
    echo "No Python 3.11 or newer found. Pass one as the first argument, for example: bash $0 python3.11" >&2
    exit 1
fi
version_of() { "$1" -c 'import sys; print("%d.%d" % sys.version_info[:2])'; }
PY_VERSION="$(version_of "$PY")"
is_supported() {
    case "$1" in
        3.1[1-9] | 3.[2-9][0-9]) return 0 ;;
        *) return 1 ;;
    esac
}
if ! is_supported "$PY_VERSION"; then
    echo "$PY is Python $PY_VERSION, but the app needs Python 3.11 or newer." >&2
    exit 1
fi
echo "Using $PY (Python $PY_VERSION)"

if [ ! -x "$VENV/bin/python" ]; then
    mkdir -p "$HOME/.virtualenvs"
    "$PY" -m venv "$VENV"
fi
VENV_VERSION="$(version_of "$VENV/bin/python")"
if ! is_supported "$VENV_VERSION"; then
    echo "The virtualenv $VENV uses Python $VENV_VERSION, but the app needs 3.11 or newer." >&2
    echo "Delete it with: rm -rf '$VENV' and re-run this script." >&2
    exit 1
fi
"$VENV/bin/python" -m pip install --quiet --no-cache-dir --upgrade pip
"$VENV/bin/python" -m pip install --quiet --no-cache-dir -r "$PROJECT/requirements.txt"

mkdir -p "$DATA_DIR" "$HOME/ballykeel-backups"

# Write the secret to a temp file first, then move it into place, so an interrupted
# run never leaves a half-written key. The same rule as the WSGI file decides whether an
# existing file is usable (deploy/secret_rule.py). A missing or invalid file is replaced;
# one that cannot be read stops the script and is left alone.
if [ -d "$SECRET_FILE" ]; then
    echo "$SECRET_FILE is a folder, not a file. Remove it and re-run this script." >&2
    exit 1
fi
SECRET_TMP=""
trap 'rm -f "$SECRET_TMP"' EXIT
SECRET_MESSAGE="Created $SECRET_FILE"
if [ -e "$SECRET_FILE" ]; then
    CHECK_STATUS=0
    "$VENV/bin/python" "$PROJECT/deploy/secret_rule.py" "$SECRET_FILE" || CHECK_STATUS=$?
    case "$CHECK_STATUS" in
        0) SECRET_MESSAGE="" ;;
        3) SECRET_MESSAGE="Replaced an invalid $SECRET_FILE with a new key" ;;
        *)
            echo "Could not check $SECRET_FILE, so it was left alone. Fix its permissions or remove it, then re-run." >&2
            exit 1
            ;;
    esac
fi
if [ -n "$SECRET_MESSAGE" ]; then
    # mktemp under umask 077 makes the temp file private (mode 0600).
    SECRET_TMP="$(umask 077 && mktemp "$HOME/.ballykeel_secret.XXXXXX")"
    "$PY" -c 'import secrets; print(secrets.token_hex(32))' > "$SECRET_TMP"
    mv -f "$SECRET_TMP" "$SECRET_FILE"
    echo "$SECRET_MESSAGE"
fi
chmod 600 "$SECRET_FILE"

# seed-demo drops every table, so only seed when it is certain there is no data: the file
# is missing, has no users table, or the users table is empty. Any other problem (locked,
# corrupt, unreadable) stops the script instead of risking the existing data.
SEED_STATE="$("$VENV/bin/python" -c '
import os, pathlib, sqlite3, sys
path = sys.argv[1]
if not os.path.exists(path):
    print("seed")
    sys.exit(0)
try:
    con = sqlite3.connect(pathlib.Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    has_users = con.execute("SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?", ("table", "users")).fetchone()
    count = con.execute("SELECT COUNT(*) FROM users").fetchone()[0] if has_users else 0
    con.close()
except sqlite3.Error as exc:
    print(f"could not read the database {path}: {exc}; not seeding", file=sys.stderr)
    sys.exit(2)
print("seed" if count == 0 else "skip")
' "$DB_FILE")" || exit 1
if [ "$SEED_STATE" = "seed" ]; then
    # The key goes to this one command only, so the app does not warn about a random key. It is
    # the exact key the WSGI file will use (stripped, BOM dropped), taken from the same rule, and a
    # failing check here stops the script (set -e) instead of passing an empty key on.
    SEED_KEY="$("$VENV/bin/python" "$PROJECT/deploy/secret_rule.py" "$SECRET_FILE" --print-key)"
    (cd "$PROJECT" && BALLYKEEL_SECRET_KEY="$SEED_KEY" BALLYKEEL_DATABASE="$DB_FILE" \
        "$VENV/bin/flask" --app ballykeel seed-demo --yes)
else
    echo "Database $DB_FILE already has data, leaving it alone."
fi

shopt -s nullglob
WSGI_TARGETS=("$WSGI_DIR"/*_wsgi.py)
shopt -u nullglob
if [ "${#WSGI_TARGETS[@]}" -eq 1 ]; then
    cp "$WSGI_SRC" "${WSGI_TARGETS[0]}"
    echo "Installed the WSGI file over ${WSGI_TARGETS[0]}"
else
    echo "No single WSGI file found in $WSGI_DIR yet. After you create the web app in the Web tab, re-run:"
    echo "  bash '$PROJECT/deploy/pythonanywhere_setup.sh'"
fi

cat <<MSG

Values for the PythonAnywhere Web tab:
  Python version:  $VENV_VERSION
  Source code:     $PROJECT
  Virtualenv:      $VENV
  Static files:    URL /static/  ->  $PROJECT/ballykeel/static
  Then turn on "Force HTTPS" and click "Reload".
MSG
