import runpy
import shutil
import subprocess
from pathlib import Path

import pytest
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"
WSGI = DEPLOY / "pythonanywhere_wsgi.py"
SETUP = DEPLOY / "pythonanywhere_setup.sh"
ENV_NAMES = (
    "BALLYKEEL_SECRET_KEY",
    "BALLYKEEL_DATABASE",
    "BALLYKEEL_BACKUP_DIR",
    "BALLYKEEL_SECURE_COOKIES",
    "BALLYKEEL_PROXY_FIX",
)


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    # The wsgi file writes os.environ directly. Setting then deleting makes monkeypatch
    # record each variable, so whatever the file sets is removed again after the test.
    for name in ENV_NAMES:
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)
    (tmp_path / "ballykeel-data").mkdir()
    return tmp_path


def test_wsgi_file_builds_a_production_app(fake_home):
    (fake_home / ".ballykeel_secret").write_text("abc123secret\n", encoding="utf-8")
    application = runpy.run_path(str(WSGI))["application"]
    assert isinstance(application, Flask)
    assert application.config["SESSION_COOKIE_SECURE"] is True
    assert Path(application.config["DATABASE"]).is_relative_to(fake_home)
    assert application.config["SECRET_KEY"] == "abc123secret"
    assert Path(application.config["BACKUP_DIR"]) == fake_home / "ballykeel-backups"
    assert isinstance(application.wsgi_app, ProxyFix)


def test_wsgi_file_without_secret_names_the_file(fake_home):
    with pytest.raises(RuntimeError, match=r"\.ballykeel_secret"):
        runpy.run_path(str(WSGI))


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_has_valid_bash_syntax():
    result = subprocess.run(["bash", "-n", SETUP.as_posix()], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
