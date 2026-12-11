"""WSGI entry point for PythonAnywhere.

Copy this file over /var/www/<username>_pythonanywhere_com_wsgi.py (the setup script does it).
It reads the secret key from ~/.ballykeel_secret and sets the production defaults.
"""
import importlib.util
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
# Load the rule by file path, so no other package called "deploy" on sys.path can shadow it.
_spec = importlib.util.spec_from_file_location(
    "ballykeel_secret_rule", os.path.join(PROJECT, "deploy", "secret_rule.py")
)
_rule = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rule)
check_secret_file = _rule.check_secret_file

outcome, detail = check_secret_file(SECRET_FILE)  # detail is the key only when outcome is "ok"
if outcome == "unreadable":
    raise RuntimeError(f"Could not read the secret key file {SECRET_FILE}: {detail}")
if outcome == "invalid":
    raise RuntimeError(
        f"Secret key file {SECRET_FILE} is invalid: {detail}. "
        "Delete it and re-run deploy/pythonanywhere_setup.sh to create a new one."
    )
secret = detail
os.environ["BALLYKEEL_SECRET_KEY"] = secret

os.environ.setdefault("BALLYKEEL_DATABASE", os.path.join(HOME, "ballykeel-data", "ballykeel.sqlite"))
os.environ.setdefault("BALLYKEEL_BACKUP_DIR", os.path.join(HOME, "ballykeel-backups"))
os.environ.setdefault("BALLYKEEL_SECURE_COOKIES", "1")
# PythonAnywhere serves web apps through its own front-end proxy, and ProxyFix trusts one hop of
# X-Forwarded-For, -Proto and -Host. Checked live on 11 Dec 2026: Flask-WTF only checks the
# Referer when request.is_secure, and a POST with a missing or cross-site Referer got 400,
# so the proxy does set X-Forwarded-Proto. X-Forwarded-Host was not checked on its own,
# and the app never builds external URLs.
os.environ.setdefault("BALLYKEEL_PROXY_FIX", "1")

from ballykeel import create_app  # noqa: E402

application = create_app()
