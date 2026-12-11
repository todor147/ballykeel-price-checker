import importlib.util
import os
import runpy
import shutil
import sqlite3
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"
WSGI = DEPLOY / "pythonanywhere_wsgi.py"
SECRET_RULE = DEPLOY / "secret_rule.py"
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
    # The wsgi file inserts the project folder into sys.path; put the list back afterwards.
    monkeypatch.setattr(sys, "path", list(sys.path))
    # Start every WSGI test with no cached "deploy" package, so a shadowing package is really tried.
    for name in ("deploy", "deploy.secret_rule"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    # The wsgi file loads the rule from ~/ballykeel-price-checker/deploy, so give the fake home that copy.
    (tmp_path / "ballykeel-price-checker" / "deploy").mkdir(parents=True)
    shutil.copy(SECRET_RULE, tmp_path / "ballykeel-price-checker" / "deploy" / "secret_rule.py")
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


BAD_SECRETS = {
    "empty": b"",
    "newline": b"\n",
    "short": b"tooshort",
    "31 chars": b"a" * 31,
    "bom + 31 chars": b"\xef\xbb\xbf" + b"a" * 31,
    "31 chars padded": b"  " + b"a" * 31 + b"  \n",
    "nul bytes": b"\0" * 40,
    "nul inside": b"a" * 20 + b"\0" + b"a" * 20,
    "invalid utf-8": b"\xff\xfe" * 20,
    "inner space": b"a" * 20 + b" " + b"a" * 20,
    "inner newline": b"a" * 20 + b"\n" + b"a" * 20,
    "control char": b"a" * 20 + b"\x07" + b"a" * 20,
}
GOOD_SECRETS = {
    "32 chars": b"a" * 32,
    "bom + 32 chars": b"\xef\xbb\xbf" + b"a" * 32,
    "padded": b"  " + b"a" * 32 + b"\n",
    "non-ascii": "\u00e9".encode() * 40,
}


@pytest.mark.parametrize("content", BAD_SECRETS.values(), ids=BAD_SECRETS.keys())
def test_wsgi_file_rejects_an_invalid_secret(fake_home, content):
    (fake_home / ".ballykeel_secret").write_bytes(content)
    with pytest.raises(RuntimeError, match="is invalid"):
        runpy.run_path(str(WSGI))


def test_wsgi_file_reports_an_unreadable_secret_in_process(fake_home):
    (fake_home / ".ballykeel_secret").mkdir()  # exists but cannot be read as a file, on any platform
    with pytest.raises(RuntimeError, match="Could not read the secret key file"):
        runpy.run_path(str(WSGI))


def test_wsgi_file_loads_with_an_empty_sys_argv(fake_home, monkeypatch):
    (fake_home / ".ballykeel_secret").write_text("a" * 40)
    monkeypatch.setattr(sys, "argv", [])
    spec = importlib.util.spec_from_file_location("wsgi_under_test", WSGI)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # runpy would raise IndexError here
    assert module.application.config["SECRET_KEY"] == "a" * 40


def test_wsgi_file_is_not_fooled_by_another_deploy_package(fake_home, monkeypatch):
    shadow = fake_home / "shadow"
    (shadow / "deploy").mkdir(parents=True)
    (shadow / "deploy" / "__init__.py").write_text("")
    (shadow / "deploy" / "secret_rule.py").write_text("def check_secret_file(path):\n    return 'ok', 'shadow-key'\n")
    monkeypatch.syspath_prepend(str(shadow))
    (fake_home / ".ballykeel_secret").write_text("real" * 10)
    key = runpy.run_path(str(WSGI))["application"].config["SECRET_KEY"]
    assert key == "real" * 10


def test_wsgi_file_does_not_add_the_project_folder_twice(fake_home, monkeypatch):
    project = str(fake_home / "ballykeel-price-checker")
    monkeypatch.syspath_prepend(project)
    (fake_home / ".ballykeel_secret").write_text("a" * 40)
    runpy.run_path(str(WSGI))
    assert sys.path.count(project) == 1


@pytest.mark.skipif(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs POSIX permissions and a non-root user")
def test_wsgi_file_reports_an_unreadable_secret(fake_home):
    secret = fake_home / ".ballykeel_secret"
    secret.write_text("a" * 40)
    secret.chmod(0)
    with pytest.raises(RuntimeError, match="Could not read"):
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
-m) echo "$@" >> "$STUB_DIR/pip_calls"; exit 0 ;;
-c)
    case "$2" in
    *version_info*) [ -n "$STUB_VENV_VERSION" ] && { echo "$STUB_VENV_VERSION"; exit 0; } ;;
    esac ;;
esac
exec "$REAL_PYTHON" "$@"
"""

FLASK_STUB = """#!/bin/sh
echo "$BALLYKEEL_DATABASE" >> "$STUB_DIR/seed_calls"
echo "$BALLYKEEL_SECRET_KEY" >> "$STUB_DIR/seed_keys"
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


@pytest.mark.parametrize("content", GOOD_SECRETS.values(), ids=GOOD_SECRETS.keys())
def test_wsgi_file_accepts_a_valid_secret(fake_home, content):
    (fake_home / ".ballykeel_secret").write_bytes(content)
    key = runpy.run_path(str(WSGI))["application"].config["SECRET_KEY"]
    assert key == content.decode("utf-8-sig").strip()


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

    # The script insists on living in ~/ballykeel-price-checker, so give the fake home a copy.
    project = home / "ballykeel-price-checker"
    shutil.copytree(DEPLOY, project / "deploy", ignore=shutil.ignore_patterns("__pycache__"))
    (project / "requirements.txt").write_text("flask\n")
    script = _bash_path(project / "deploy" / "pythonanywhere_setup.sh")

    def run(*args, **extra):
        return subprocess.run(["bash", script, *args], capture_output=True, text=True, env={**env, **extra})

    def run_repo_copy():
        return subprocess.run(["bash", SETUP.as_posix()], capture_output=True, text=True, env=env)

    run.home, run.stubs, run.wsgi_dir, run.project, run.run_repo_copy = home, stubs, wsgi_dir, project, run_repo_copy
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
    check = sqlite3.connect(path)
    try:
        marker = check.execute("SELECT value FROM marker").fetchone()
    finally:
        check.close()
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


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_refuses_to_run_outside_the_expected_folder(setup_env):
    result = setup_env.run_repo_copy()  # the real checkout is not under the fake home
    assert result.returncode != 0
    assert "ballykeel-price-checker" in result.stderr
    assert not (setup_env.home / ".ballykeel_secret").exists()
    assert not (setup_env.stubs / "seed_calls").exists()


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_passes_the_real_key_to_seed_demo_without_printing_it(setup_env):
    result = setup_env()
    assert result.returncode == 0, result.stderr
    secret = (setup_env.home / ".ballykeel_secret").read_text().strip()
    assert (setup_env.stubs / "seed_keys").read_text().strip() == secret
    assert secret not in result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_pip_never_uses_the_cache(setup_env):
    assert setup_env().returncode == 0
    calls = (setup_env.stubs / "pip_calls").read_text().splitlines()
    assert len(calls) == 2
    assert all("--no-cache-dir" in call for call in calls)


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_refuses_a_secret_path_that_is_a_folder(setup_env):
    (setup_env.home / ".ballykeel_secret").mkdir()
    result = setup_env()
    assert result.returncode != 0
    assert "is a folder" in result.stderr
    assert not (setup_env.stubs / "seed_calls").exists()


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
@pytest.mark.parametrize("content", BAD_SECRETS.values(), ids=BAD_SECRETS.keys())
def test_setup_script_replaces_an_invalid_secret(setup_env, content):
    secret_file = setup_env.home / ".ballykeel_secret"
    secret_file.write_bytes(content)
    result = setup_env()
    assert result.returncode == 0, result.stderr
    assert "Replaced an invalid" in result.stdout
    assert "Created" not in result.stdout
    new_secret = secret_file.read_text().strip()
    assert len(new_secret) == 64
    assert new_secret not in result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
@pytest.mark.parametrize("content", GOOD_SECRETS.values(), ids=GOOD_SECRETS.keys())
def test_setup_script_seeds_with_the_exact_key_the_app_will_use(setup_env, content):
    (setup_env.home / ".ballykeel_secret").write_bytes(content)
    result = setup_env()
    assert result.returncode == 0, result.stderr
    seen = (setup_env.stubs / "seed_keys").read_bytes().rstrip(b"\n")
    assert seen == content.decode("utf-8-sig").strip().encode("utf-8")


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
@pytest.mark.parametrize("content", GOOD_SECRETS.values(), ids=GOOD_SECRETS.keys())
def test_setup_script_keeps_a_valid_secret(setup_env, content):
    secret_file = setup_env.home / ".ballykeel_secret"
    secret_file.write_bytes(content)
    result = setup_env()
    assert result.returncode == 0, result.stderr
    assert secret_file.read_bytes() == content
    assert "Created" not in result.stdout and "Replaced" not in result.stdout


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
@pytest.mark.skipif(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs POSIX permissions and a non-root user")
def test_setup_script_stops_on_an_unreadable_secret(setup_env):
    secret_file = setup_env.home / ".ballykeel_secret"
    secret_file.write_text("a" * 40)
    secret_file.chmod(0)
    try:
        result = setup_env()
    finally:
        secret_file.chmod(0o600)
    assert result.returncode != 0
    assert "Could not check" in result.stderr and "left alone" in result.stderr
    assert secret_file.read_text() == "a" * 40
    assert not (setup_env.stubs / "seed_calls").exists()


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
@pytest.mark.skipif(sys.platform == "win32", reason="Windows files have no POSIX permission bits")
def test_setup_script_tightens_the_secret_file_mode(setup_env):
    secret_file = setup_env.home / ".ballykeel_secret"
    secret_file.write_text("a" * 40 + "\n")
    secret_file.chmod(0o644)
    assert setup_env().returncode == 0
    assert secret_file.read_text() == "a" * 40 + "\n"
    assert secret_file.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_leaves_every_wsgi_file_alone_when_there_are_two(setup_env):
    first = setup_env.wsgi_dir / "one_pythonanywhere_com_wsgi.py"
    second = setup_env.wsgi_dir / "two_pythonanywhere_com_wsgi.py"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    result = setup_env()
    assert result.returncode == 0, result.stderr
    assert (first.read_bytes(), second.read_bytes()) == (b"first", b"second")
    assert "No single WSGI file" in result.stdout
    assert "re-run" in result.stdout


def _hot_journal(db_path):
    """A rollback journal that SQLite would replay on a read-write open, overwriting page 1."""
    page_size = 4096
    page = bytes(page_size)
    checksum = sum(page[i] for i in range(page_size - 200, 0, -200)) & 0xFFFFFFFF
    header = b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7" + struct.pack(">IIIII", 1, 0, 1, 512, page_size)
    journal = header.ljust(512, b"\0") + struct.pack(">I", 1) + page + struct.pack(">I", checksum)
    Path(str(db_path) + "-journal").write_bytes(journal)
    return journal


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
def test_setup_script_probe_opens_the_database_read_only(setup_env):
    path = _make_db(setup_env)
    journal = _hot_journal(path)
    db_before = path.read_bytes()
    setup_env()  # read-only access refuses to replay the journal, so it may stop; either way nothing is written
    assert path.read_bytes() == db_before
    assert Path(str(path) + "-journal").read_bytes() == journal


# ---------- deploy/secret_rule.py, run in-process so coverage sees it on every platform ----------

def _run_rule_main(monkeypatch, path):
    monkeypatch.setattr(sys, "argv", ["secret_rule.py", str(path)])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SECRET_RULE), run_name="__main__")
    return exit_info.value.code


def test_secret_rule_exits_0_for_a_good_key_and_prints_nothing(monkeypatch, tmp_path, capsys):
    secret = tmp_path / "secret"
    secret.write_bytes(b"a" * 40)
    assert _run_rule_main(monkeypatch, secret) == 0
    captured = capsys.readouterr()
    assert captured.out == "" and "a" * 40 not in captured.err


@pytest.mark.parametrize("content", GOOD_SECRETS.values(), ids=GOOD_SECRETS.keys())
def test_secret_rule_prints_the_normalised_key_only_when_asked(monkeypatch, tmp_path, capfd, content):
    secret = tmp_path / "secret"
    secret.write_bytes(content)
    monkeypatch.setattr(sys, "argv", ["secret_rule.py", str(secret), "--print-key"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SECRET_RULE), run_name="__main__")
    assert exit_info.value.code == 0
    assert capfd.readouterr().out.encode("utf-8") == content.decode("utf-8-sig").strip().encode("utf-8") + b"\n"


def test_secret_rule_never_prints_a_bad_key_even_when_asked(monkeypatch, tmp_path, capsys):
    secret = tmp_path / "secret"
    secret.write_bytes(b"a b" * 20)
    monkeypatch.setattr(sys, "argv", ["secret_rule.py", str(secret), "--print-key"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SECRET_RULE), run_name="__main__")
    assert exit_info.value.code == 3
    assert capsys.readouterr().out == ""


def test_secret_rule_exits_3_for_an_invalid_key(monkeypatch, tmp_path, capsys):
    secret = tmp_path / "secret"
    secret.write_bytes(b"\0" * 40)
    assert _run_rule_main(monkeypatch, secret) == 3
    assert "control characters" in capsys.readouterr().err


def test_secret_rule_exits_2_when_the_file_cannot_be_read(monkeypatch, tmp_path, capsys):
    assert _run_rule_main(monkeypatch, tmp_path) == 2  # a folder cannot be read as a file
    assert str(tmp_path) in capsys.readouterr().err


def test_secret_rule_exits_2_for_a_missing_file(monkeypatch, tmp_path):
    assert _run_rule_main(monkeypatch, tmp_path / "missing") == 2


@pytest.mark.parametrize("content", BAD_SECRETS.values(), ids=BAD_SECRETS.keys())
def test_secret_rule_function_rejects_every_bad_secret(tmp_path, content):
    secret = tmp_path / "secret"
    secret.write_bytes(content)
    outcome, detail = runpy.run_path(str(SECRET_RULE))["check_secret_file"](secret)
    assert outcome == "invalid"
    assert detail.startswith("it ")


@pytest.mark.parametrize("content", GOOD_SECRETS.values(), ids=GOOD_SECRETS.keys())
def test_secret_rule_function_accepts_every_good_secret(tmp_path, content):
    secret = tmp_path / "secret"
    secret.write_bytes(content)
    outcome, key = runpy.run_path(str(SECRET_RULE))["check_secret_file"](secret)
    assert (outcome, key) == ("ok", content.decode("utf-8-sig").strip())
