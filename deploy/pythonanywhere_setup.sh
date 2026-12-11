#!/usr/bin/env bash
# Set up the Ballykeel price checker on PythonAnywhere. Safe to run again.
# Usage: bash deploy/pythonanywhere_setup.sh [python3.11|python3.12|python3.13]
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$HOME/.virtualenvs/ballykeel"
SECRET_FILE="$HOME/.ballykeel_secret"
DATA_DIR="$HOME/ballykeel-data"
DB_FILE="$DATA_DIR/ballykeel.sqlite"
WSGI_DIR="${BALLYKEEL_WSGI_DIR:-/var/www}"
WSGI_SRC="$PROJECT/deploy/pythonanywhere_wsgi.py"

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
case "$PY_VERSION" in
    3.1[1-9] | 3.[2-9][0-9]) ;;
    *)
        echo "$PY is Python $PY_VERSION, but the app needs Python 3.11 or newer." >&2
        exit 1
        ;;
esac
echo "Using $PY (Python $PY_VERSION)"

if [ ! -x "$VENV/bin/python" ]; then
    mkdir -p "$HOME/.virtualenvs"
    "$PY" -m venv "$VENV"
fi
VENV_VERSION="$(version_of "$VENV/bin/python")"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -r "$PROJECT/requirements.txt"

mkdir -p "$DATA_DIR" "$HOME/ballykeel-backups"

# Write the secret to a temp file first, then move it into place, so an interrupted
# run never leaves a half-written key. An empty file counts as missing.
if [ ! -s "$SECRET_FILE" ]; then
    SECRET_TMP="$(umask 077 && mktemp "$HOME/.ballykeel_secret.XXXXXX")"
    "$PY" -c 'import secrets; print(secrets.token_hex(32))' > "$SECRET_TMP"
    if [ ! -s "$SECRET_TMP" ]; then
        rm -f "$SECRET_TMP"
        echo "Could not generate a secret key." >&2
        exit 1
    fi
    chmod 600 "$SECRET_TMP"
    mv -f "$SECRET_TMP" "$SECRET_FILE"
    echo "Created $SECRET_FILE"
fi
chmod 600 "$SECRET_FILE"

# seed-demo creates the database file before it fills it, so ask the database itself
# whether it has users. A missing file, a missing table or zero users all mean "seed".
USER_COUNT="$("$VENV/bin/python" -c '
import sqlite3, sys
try:
    print(sqlite3.connect(sys.argv[1]).execute("SELECT COUNT(*) FROM users").fetchone()[0])
except sqlite3.Error:
    print(0)
' "$DB_FILE")"
if [ "$USER_COUNT" -eq 0 ]; then
    (cd "$PROJECT" && BALLYKEEL_DATABASE="$DB_FILE" "$VENV/bin/flask" --app ballykeel seed-demo --yes)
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
