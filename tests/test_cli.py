"""Command line helpers and settings read from the environment."""
import logging

import pytest

from ballykeel import create_app
from ballykeel.db import get_db
from conftest import BRONZE_LOGIN, GOLD_LOGIN, SILVER_LOGIN, STAFF_LOGIN


def count(app, table):
    with app.app_context():
        return get_db().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # table names are constants here


def test_init_db_asks_first_and_n_keeps_the_data(app):
    result = app.test_cli_runner().invoke(args=["init-db"], input="n\n")
    assert result.exit_code != 0  # click.confirm(abort=True) exits with an Aborted message
    assert "This deletes all data. Continue?" in result.output
    assert count(app, "parts") == 5 and count(app, "users") == 4


def test_init_db_y_wipes_everything(app):
    result = app.test_cli_runner().invoke(args=["init-db"], input="y\n")
    assert result.exit_code == 0, result.output
    assert "Database initialised." in result.output
    assert count(app, "parts") == 0 and count(app, "users") == 0


def test_init_db_yes_flag_skips_the_question(app):
    result = app.test_cli_runner().invoke(args=["init-db", "--yes"])
    assert result.exit_code == 0 and "Continue?" not in result.output


def test_seed_demo_lists_the_four_logins_and_loads_35_parts(app):
    result = app.test_cli_runner().invoke(args=["seed-demo", "--yes"])
    assert result.exit_code == 0, result.output
    for email, password in (STAFF_LOGIN, BRONZE_LOGIN, SILVER_LOGIN, GOLD_LOGIN):
        assert email in result.output and password in result.output
    assert "Imported parts_catalogue.csv as upload 1." in result.output
    assert count(app, "parts") == 35 and count(app, "users") == 4 and count(app, "garages") == 3


def test_seed_demo_asks_first_and_n_keeps_the_data(app):
    result = app.test_cli_runner().invoke(args=["seed-demo"], input="n\n")
    assert result.exit_code != 0
    assert "loads demo data. Continue?" in result.output
    assert count(app, "parts") == 5


# ---- settings from the environment ----

def test_missing_secret_key_logs_a_warning_and_still_starts(monkeypatch, tmp_path, caplog):
    monkeypatch.delenv("BALLYKEEL_SECRET_KEY", raising=False)
    monkeypatch.setenv("BALLYKEEL_DATABASE", str(tmp_path / "x.sqlite"))
    with caplog.at_level(logging.WARNING):
        app = create_app()  # no test_config: the production path
    assert "BALLYKEEL_SECRET_KEY not set" in caplog.text
    assert len(app.config["SECRET_KEY"]) == 64  # a random 32-byte hex key


def test_a_secret_key_from_the_environment_is_used_without_a_warning(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("BALLYKEEL_SECRET_KEY", "from-the-environment")
    monkeypatch.setenv("BALLYKEEL_DATABASE", str(tmp_path / "x.sqlite"))
    with caplog.at_level(logging.WARNING):
        app = create_app()
    assert app.config["SECRET_KEY"] == "from-the-environment"
    assert "BALLYKEEL_SECRET_KEY not set" not in caplog.text


def test_secure_cookies_setting_comes_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("BALLYKEEL_DATABASE", str(tmp_path / "x.sqlite"))
    monkeypatch.delenv("BALLYKEEL_SECURE_COOKIES", raising=False)
    assert create_app({"TESTING": True}).config["SESSION_COOKIE_SECURE"] is False
    monkeypatch.setenv("BALLYKEEL_SECURE_COOKIES", "1")
    assert create_app({"TESTING": True}).config["SESSION_COOKIE_SECURE"] is True


def test_database_path_comes_from_the_environment(monkeypatch, tmp_path):
    path = str(tmp_path / "chosen.sqlite")
    monkeypatch.setenv("BALLYKEEL_DATABASE", path)
    assert create_app({"TESTING": True}).config["DATABASE"] == path


# ---- G-D2: a database folder that does not exist ----

def test_gd2_create_app_fails_fast_and_names_the_missing_folder(tmp_path):
    config = {"TESTING": True, "SECRET_KEY": "x",
              "DATABASE": str(tmp_path / "missing-folder" / "ballykeel.sqlite")}
    with pytest.raises(RuntimeError) as info:
        create_app(config)
    message = str(info.value)
    assert message.startswith("Database folder does not exist: ")
    assert str(tmp_path / "missing-folder") in message
    assert message.endswith("Create it or change BALLYKEEL_DATABASE.")
    assert not (tmp_path / "missing-folder").exists()  # looking must not create it


def test_gd2_the_environment_variable_is_checked_too(monkeypatch, tmp_path):
    monkeypatch.setenv("BALLYKEEL_DATABASE", str(tmp_path / "nope" / "x.sqlite"))
    with pytest.raises(RuntimeError, match="Database folder does not exist"):
        create_app({"TESTING": True, "SECRET_KEY": "x"})
