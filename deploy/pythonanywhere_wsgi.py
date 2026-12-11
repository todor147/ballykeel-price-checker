"""WSGI entry point for PythonAnywhere.

Copy this file over /var/www/<username>_pythonanywhere_com_wsgi.py (the setup script does it).
It reads the secret key from ~/.ballykeel_secret and sets the production defaults.
"""
import os
import sys

HOME = os.path.expanduser("~")
PROJECT = os.path.join(HOME, "ballykeel-price-checker")
SECRET_FILE = os.path.join(HOME, ".ballykeel_secret")

if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

if not os.path.exists(SECRET_FILE):
    raise RuntimeError(
        f"Secret key file {SECRET_FILE} is missing. Create it with: "
        f"python3 -c \"import secrets; print(secrets.token_hex(32))\" > {SECRET_FILE} && chmod 600 {SECRET_FILE}"
    )
with open(SECRET_FILE, encoding="utf-8") as handle:
    secret = handle.read().strip()
if len(secret) < 32:
    raise RuntimeError(
        f"Secret key file {SECRET_FILE} is empty or too short (need 32 characters or more). "
        "Delete it and re-run deploy/pythonanywhere_setup.sh to create a new one."
    )
os.environ["BALLYKEEL_SECRET_KEY"] = secret

os.environ.setdefault("BALLYKEEL_DATABASE", os.path.join(HOME, "ballykeel-data", "ballykeel.sqlite"))
os.environ.setdefault("BALLYKEEL_BACKUP_DIR", os.path.join(HOME, "ballykeel-backups"))
os.environ.setdefault("BALLYKEEL_SECURE_COOKIES", "1")
# PythonAnywhere always serves apps through its own front-end proxy, which sets the
# X-Forwarded-* headers, so trusting them is safe here.
os.environ.setdefault("BALLYKEEL_PROXY_FIX", "1")

from ballykeel import create_app  # noqa: E402

application = create_app()
