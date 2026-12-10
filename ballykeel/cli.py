"""Command line helpers: flask --app ballykeel init-db / seed-demo."""
from pathlib import Path

import click

from ballykeel.core.csv_import import parse_parts_csv
from ballykeel.data import garages, uploads, users
from ballykeel.db import backup_database, get_db, init_db, restore_database, transaction

# Demo-only logins (the README says so). Change before any real use.
STAFF = ("counter@ballykeel.test", "Counter-Demo-2026!", "Ballykeel Counter")
CATALOGUE_CSV = Path(__file__).parents[1] / "sample_data" / "parts_catalogue.csv"
GARAGES = [
    ("BK-1001", "Murphy's Garage", "Mallow", "bronze", "murphys@garage.test", "Bronze-Demo-2026!"),
    ("BK-1002", "O'Brien Motors", "Killarney", "silver", "obrien@garage.test", "Silver-Demo-2026!"),
    ("BK-1003", "Shannonside Autos", "Nenagh", "gold", "shannonside@garage.test", "Gold-Demo-2026!"),
]


def seed_users_and_garages(db, hash_method=None) -> int:
    """Create the staff user and 3 demo garages with one login each. Returns the staff id."""
    # One transaction: if any insert fails, none of the demo data is kept.
    with transaction(db):
        staff_id = users.create_user(
            db, email=STAFF[0], password=STAFF[1], role="staff",
            display_name=STAFF[2], hash_method=hash_method)
        for code, name, town, level, email, password in GARAGES:
            garage_id = garages.create_garage(db, account_code=code, name=name, town=town, price_level=level)
            users.create_user(
                db, email=email, password=password, role="garage",
                display_name=name, garage_id=garage_id, hash_method=hash_method)
    return staff_id


def import_demo_catalogue(db, staff_id: int) -> int:
    """Load the demo catalogue the same way staff do: parse, stage a pending upload, apply it."""
    parsed = parse_parts_csv(CATALOGUE_CSV.read_bytes())
    upload_id = uploads.create_pending_upload(
        db, user_id=staff_id, filename=CATALOGUE_CSV.name, mode="merge", parsed=parsed)
    uploads.apply_upload(db, upload_id, mode="merge",
                         seen_version=uploads.current_version(db), user_id=staff_id)
    return upload_id


def _open_db_or_fail():
    """get_db(), with a missing database folder shown as a plain command line error."""
    try:
        return get_db()
    except RuntimeError as exc:
        raise click.ClickException(str(exc)) from exc


def register(app) -> None:
    @app.cli.command("init-db")
    @click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
    def init_db_command(yes):
        """Drop and recreate all tables."""
        if not yes:
            click.confirm("This deletes all data. Continue?", abort=True)
        _open_db_or_fail()
        init_db()
        click.echo("Database initialised.")

    @app.cli.command("seed-demo")
    @click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
    def seed_demo_command(yes):
        """Reset the database and add the demo staff user and garages."""
        if not yes:
            click.confirm("This deletes all data and loads demo data. Continue?", abort=True)
        db = _open_db_or_fail()
        init_db()
        staff_id = seed_users_and_garages(db, app.config["PASSWORD_HASH_METHOD"])
        upload_id = import_demo_catalogue(db, staff_id)
        click.echo(f"Imported {CATALOGUE_CSV.name} as upload {upload_id}.")
        click.echo("Demo data loaded. Demo-only logins:")
        click.echo(f"  staff     {STAFF[0]}  {STAFF[1]}")
        for _code, name, _town, level, email, password in GARAGES:
            click.echo(f"  {level:<9} {email}  {password}  ({name})")

    @app.cli.command("backup-db")
    @click.option("--dir", "dest_dir", type=click.Path(file_okay=False), default=None,
                  help="Folder for the backup (default: the BACKUP_DIR setting).")
    def backup_db_command(dest_dir):
        """Write a timestamped copy of the database."""
        _open_db_or_fail()
        try:
            path = backup_database(dest_dir or app.config["BACKUP_DIR"])
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(f"Backup written to {path}")

    @app.cli.command("restore-db")
    @click.argument("file", type=click.Path(exists=True, dir_okay=False))
    @click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
    def restore_db_command(file, yes):
        """Replace all data with a backup file. Stop the app first."""
        if not yes:
            click.confirm("This replaces all data with the backup. Continue?", abort=True)
        _open_db_or_fail()
        try:
            safety = restore_database(file, app.config["BACKUP_DIR"])
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(f"Restored from {file}. The previous data was saved to {safety}.")

    @app.cli.command("prune-snapshots")
    @click.option("--keep", type=click.IntRange(min=1), default=None,
                  help="How many of the latest applied uploads keep a saved copy.")
    def prune_snapshots_command(keep):
        """Remove saved catalogue copies for older uploads."""
        keep = keep or app.config["SNAPSHOT_KEEP"]
        removed = uploads.prune_snapshots(_open_db_or_fail(), keep)
        click.echo(f"Saved copies kept for the latest {keep} applied uploads. Removed {removed}.")
