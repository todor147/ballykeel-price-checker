"""Command line helpers: flask --app ballykeel init-db / seed-demo."""
import click

from ballykeel.data import garages, users
from ballykeel.db import get_db, init_db

# Demo-only logins (the README says so). Change before any real use.
STAFF = ("counter@ballykeel.test", "Counter-Demo-2026!", "Ballykeel Counter")
GARAGES = [
    ("BK-1001", "Murphy's Garage", "Mallow", "bronze", "murphys@garage.test", "Bronze-Demo-2026!"),
    ("BK-1002", "O'Brien Motors", "Killarney", "silver", "obrien@garage.test", "Silver-Demo-2026!"),
    ("BK-1003", "Shannonside Autos", "Nenagh", "gold", "shannonside@garage.test", "Gold-Demo-2026!"),
]


def seed_users_and_garages(db, hash_method=None) -> int:
    """Create the staff user and 3 demo garages with one login each. Returns the staff id."""
    staff_id = users.create_user(
        db, email=STAFF[0], password=STAFF[1], role="staff",
        display_name=STAFF[2], hash_method=hash_method)
    for code, name, town, level, email, password in GARAGES:
        garage_id = garages.create_garage(db, account_code=code, name=name, town=town, price_level=level)
        users.create_user(
            db, email=email, password=password, role="garage",
            display_name=name, garage_id=garage_id, hash_method=hash_method)
    return staff_id


def register(app) -> None:
    @app.cli.command("init-db")
    @click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
    def init_db_command(yes):
        """Drop and recreate all tables."""
        if not yes:
            click.confirm("This deletes all data. Continue?", abort=True)
        init_db()
        click.echo("Database initialised.")

    @app.cli.command("seed-demo")
    @click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
    def seed_demo_command(yes):
        """Reset the database and add the demo staff user and garages."""
        if not yes:
            click.confirm("This deletes all data and loads demo data. Continue?", abort=True)
        init_db()
        db = get_db()
        seed_users_and_garages(db, app.config["PASSWORD_HASH_METHOD"])
        # TODO (step 6): import sample_data/parts_catalogue.csv through the normal upload
        # path (parse_parts_csv, create_pending_upload, apply_upload) as the staff user.
        click.echo("Demo data loaded. Demo-only logins:")
        click.echo(f"  staff     {STAFF[0]}  {STAFF[1]}")
        for _code, name, _town, level, email, password in GARAGES:
            click.echo(f"  {level:<9} {email}  {password}  ({name})")
