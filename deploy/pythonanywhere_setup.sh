#!/usr/bin/env bash
# Set up the Ballykeel price checker on PythonAnywhere. Safe to run again.
# Usage: bash deploy/pythonanywhere_setup.sh [python3.11|python3.12|python3.13]
set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$HOME/.virtualenvs/ballykeel"
SECRET_FILE="$HOME/.ballykeel_secret"
DATA_DIR="$HOME/ballykeel-data"
DB_FILE="$DATA_DIR/ballykeel.sqlite"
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
PY_VERSION="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
echo "Using $PY (Python $PY_VERSION)"

if [ ! -x "$VENV/bin/python" ]; then
    mkdir -p "$HOME/.virtualenvs"
    "$PY" -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -r "$PROJECT/requirements.txt"

mkdir -p "$DATA_DIR" "$HOME/ballykeel-backups"

if [ ! -f "$SECRET_FILE" ]; then
    (umask 077 && "$PY" -c 'import secrets; print(secrets.token_hex(32))' > "$SECRET_FILE")
    echo "Created $SECRET_FILE"
fi
chmod 600 "$SECRET_FILE"

if [ ! -f "$DB_FILE" ]; then
    (cd "$PROJECT" && BALLYKEEL_DATABASE="$DB_FILE" "$VENV/bin/flask" --app ballykeel seed-demo --yes)
else
    echo "Database $DB_FILE already exists, leaving it alone."
fi

WSGI_COPY="cp $WSGI_SRC /var/www/<username>_pythonanywhere_com_wsgi.py"
shopt -s nullglob
WSGI_TARGETS=(/var/www/*_wsgi.py)
shopt -u nullglob
if [ "${#WSGI_TARGETS[@]}" -eq 1 ]; then
    cp "$WSGI_SRC" "${WSGI_TARGETS[0]}"
    echo "Installed the WSGI file over ${WSGI_TARGETS[0]}"
else
    echo "No single WSGI file found in /var/www yet. After you create the web app, run:"
    echo "  $WSGI_COPY"
fi

cat <<MSG

Values for the PythonAnywhere Web tab:
  Python version:  $PY_VERSION
  Source code:     $PROJECT
  Virtualenv:      $VENV
  Static files:    URL /static/  ->  $PROJECT/ballykeel/static
  Then turn on "Force HTTPS" and click "Reload".
MSG
