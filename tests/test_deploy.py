import os
import runpy
import shutil
import sqlite3
import subprocess
import sys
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
    (fake_home / ".ballykeel_secret").write_text("abc123secret0123456789abcdef0123456789xyz\n", encoding="utf-8")
    application = runpy.run_path(str(WSGI))["application"]
    assert isinstance(application, Flask)
    assert application.config["SESSION_COOKIE_SECURE"] is True
    assert Path(application.config["DATABASE"]).is_relative_to(fake_home)
    assert application.config["SECRET_KEY"] == "abc123secret0123456789abcdef0123456789xyz"
    assert Path(application.config["BACKUP_DIR"]) == fake_home / "ballykeel-backups"
    assert isinstance(application.wsgi_app, ProxyFix)


def test_wsgi_file_without_secret_names_the_file(fake_home):
    with pytest.raises(RuntimeError, match=r"\.ballykeel_secret"):
        runpy.run_path(str(WSGI))


@pytest.mark.parametrize("content", ["", "\n", "tooshort"])
def test_wsgi_file_rejects_an_empty_or_short_secret(fake_home, content):
    (fake_home / ".ballykeel_secret").write_text(content, encoding="utf-8")
    with pytest.raises(RuntimeError, match="empty or too short"):
        runpy.run_path(str(WSGI))


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_has_valid_bash_syntax():
    result = subprocess.run(["bash", "-n", SETUP.as_posix()], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


PYTHON_STUB = """#!/bin/sh
case "$1" in
-m)
    if [ "$2" = venv ]; then
        mkdir -p "$3/bin"
        cp "$STUB_DIR/venv_python" "$3/bin/python"
        cp "$STUB_DIR/flask" "$3/bin/flask"
        chmod +x "$3/bin/python" "$3/bin/flask"
    fi
    exit 0 ;;
-c)
    case "$2" in
    *version_info*) echo "${STUB_VERSION:-3.13}" ;;
    *secrets*)
        [ -n "$STUB_SECRET_FAIL" ] && exit 1
        n=$(cat "$STUB_DIR/counter" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$STUB_DIR/counter"
        printf '%064d\\n' "$n" ;;
    esac ;;
esac
"""

# The venv python is real except for pip and, when asked, the version it reports, so the
# script's database probe runs against real sqlite files.
VENV_PYTHON_STUB = """#!/bin/sh
case "$1" in
-m) exit 0 ;;
-c)
    case "$2" in
    *version_info*) [ -n "$STUB_VENV_VERSION" ] && { echo "$STUB_VENV_VERSION"; exit 0; } ;;
    esac ;;
esac
exec "$REAL_PYTHON" "$@"
"""

FLASK_STUB = """#!/bin/sh
echo "$BALLYKEEL_DATABASE" >> "$STUB_DIR/seed_calls"
if [ -n "$STUB_SEED_FAIL" ]; then
    : > "$BALLYKEEL_DATABASE"
    exit 1
fi
exec "$REAL_PYTHON" -c "
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute('DROP TABLE IF EXISTS users')
con.execute('CREATE TABLE users (id INTEGER PRIMARY KEY)')
con.execute('INSERT INTO users DEFAULT VALUES')
con.commit()
" "$BALLYKEEL_DATABASE"
"""


def _bash_path(path):
    """A folder as bash sees it: C:/x becomes /c/x under Git Bash, unchanged on Linux."""
    text = path.as_posix()
    if sys.platform == "win32":
        text = "/" + text[0].lower() + text[2:]
    return text


@pytest.fixture
def setup_env(tmp_path):
    home = tmp_path / "home"
    stubs = tmp_path / "stubs"
    wsgi_dir = tmp_path / "www"
    for folder in (home, stubs, wsgi_dir):
        folder.mkdir()
    for name, text in (("python3.13", PYTHON_STUB), ("venv_python", VENV_PYTHON_STUB), ("flask", FLASK_STUB)):
        (stubs / name).write_text(text, encoding="utf-8", newline="\n")
        (stubs / name).chmod(0o755)
    env = {
        "PATH": f"{_bash_path(stubs)}:/usr/bin:/bin",
        "HOME": home.as_posix(),
        "STUB_DIR": stubs.as_posix(),
        "REAL_PYTHON": Path(sys.executable).as_posix(),
        "BALLYKEEL_WSGI_DIR": wsgi_dir.as_posix(),
    }

    # Windows needs these, or its Python makes a folder called %SystemDrive% in the working directory.
    for name in ("SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP"):
        if name in os.environ:
            env[name] = os.environ[name]

    def run(*args, **extra):
        return subprocess.run(
            ["bash", SETUP.as_posix(), *args], capture_output=True, text=True, env={**env, **extra}
        )

    run.home, run.stubs, run.wsgi_dir = home, stubs, wsgi_dir
    return run


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_is_safe_to_rerun(setup_env):
    run, home = setup_env, setup_env.home
    first = run()
    assert first.returncode == 0, first.stderr
    secret = (home / ".ballykeel_secret").read_text().strip()
    assert len(secret) == 64
    assert secret not in first.stdout + first.stderr
    if sys.platform != "win32":  # Windows files have no POSIX permission bits
        assert (home / ".ballykeel_secret").stat().st_mode & 0o777 == 0o600
    assert len((run.stubs / "seed_calls").read_text().split()) == 1
    assert "No single WSGI file" in first.stdout
    assert "<username>" not in first.stdout

    second = run()
    assert second.returncode == 0, second.stderr
    assert (home / ".ballykeel_secret").read_text().strip() == secret
    assert len((run.stubs / "seed_calls").read_text().split()) == 1
    assert "already has data" in second.stdout

    (home / ".ballykeel_secret").write_text("")
    third = run()
    new_secret = (home / ".ballykeel_secret").read_text().strip()
    assert len(new_secret) == 64 and new_secret != secret
    assert new_secret not in third.stdout + third.stderr
    assert not list(home.glob(".ballykeel_secret.*"))

    (home / ".ballykeel_secret").write_text("short\n")
    fourth = run()
    assert fourth.returncode == 0, fourth.stderr
    assert len((home / ".ballykeel_secret").read_text().strip()) == 64


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_cleans_up_when_the_secret_cannot_be_made(setup_env):
    result = setup_env(STUB_SECRET_FAIL="1")
    assert result.returncode != 0
    assert not (setup_env.home / ".ballykeel_secret").exists()
    assert not list(setup_env.home.glob(".ballykeel_secret.*"))


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_rejects_an_old_virtualenv(setup_env):
    assert setup_env().returncode == 0
    result = setup_env(STUB_VENV_VERSION="3.9")
    assert result.returncode != 0
    assert "rm -rf" in result.stderr and "3.11 or newer" in result.stderr


def _make_db(setup_env, with_users_table=True, user_rows=1):
    folder = setup_env.home / "ballykeel-data"
    folder.mkdir(exist_ok=True)
    path = folder / "ballykeel.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE marker (value TEXT)")
    con.execute("INSERT INTO marker VALUES ('keep me')")
    if with_users_table:
        con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        for _ in range(user_rows):
            con.execute("INSERT INTO users DEFAULT VALUES")
    con.commit()
    con.close()
    return path


def _seed_calls(setup_env):
    calls = setup_env.stubs / "seed_calls"
    return calls.read_text().split() if calls.exists() else []


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_never_seeds_a_locked_database(setup_env):
    path = _make_db(setup_env)
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        result = setup_env()
    finally:
        holder.rollback()
        holder.close()
    assert result.returncode != 0
    assert "not seeding" in result.stderr
    assert _seed_calls(setup_env) == []
    marker = sqlite3.connect(path).execute("SELECT value FROM marker").fetchone()
    assert marker == ("keep me",)


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_never_seeds_over_a_garbage_file(setup_env):
    folder = setup_env.home / "ballykeel-data"
    folder.mkdir()
    (folder / "ballykeel.sqlite").write_bytes(b"this is not a database" * 100)
    result = setup_env()
    assert result.returncode != 0
    assert "not seeding" in result.stderr
    assert _seed_calls(setup_env) == []


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_seeds_when_there_is_no_users_table(setup_env):
    _make_db(setup_env, with_users_table=False)
    assert setup_env().returncode == 0
    assert len(_seed_calls(setup_env)) == 1


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_seeds_when_the_users_table_is_empty(setup_env):
    _make_db(setup_env, user_rows=0)
    assert setup_env().returncode == 0
    assert len(_seed_calls(setup_env)) == 1


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_leaves_a_database_with_users_alone(setup_env):
    _make_db(setup_env)
    result = setup_env()
    assert result.returncode == 0, result.stderr
    assert _seed_calls(setup_env) == []


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_retries_a_failed_seed(setup_env):
    run = setup_env
    failed = run(STUB_SEED_FAIL="1")
    assert failed.returncode != 0
    assert (run.home / "ballykeel-data" / "ballykeel.sqlite").exists()
    retry = run()
    assert retry.returncode == 0, retry.stderr
    assert len((run.stubs / "seed_calls").read_text().split()) == 2


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_installs_the_wsgi_file_and_checks_the_version(setup_env):
    run = setup_env
    (run.wsgi_dir / "someone_pythonanywhere_com_wsgi.py").write_text("old")
    result = run()
    assert result.returncode == 0, result.stderr
    assert (run.wsgi_dir / "someone_pythonanywhere_com_wsgi.py").read_text() == WSGI.read_text()
    assert "Installed the WSGI file" in result.stdout

    old = run("python3.13", STUB_VERSION="3.10")
    assert old.returncode != 0
    assert "3.11 or newer" in old.stderr
