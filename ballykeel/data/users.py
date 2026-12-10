"""User queries. All SQL for the users table lives here."""
from werkzeug.security import generate_password_hash


def get_by_email(db, email: str):
    return db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()


def get_session_user(db, user_id: int):
    """User plus their garage (if any). Reloaded every request, so a level change is live at once."""
    return db.execute(
        """SELECT u.id, u.email, u.role, u.display_name, u.garage_id,
                  g.name AS garage_name, g.account_code, g.price_level
           FROM users u LEFT JOIN garages g ON g.id = u.garage_id
           WHERE u.id = ?""",
        (user_id,),
    ).fetchone()


def create_user(db, *, email, password, role, display_name, garage_id=None, hash_method=None) -> int:
    # hash_method None means the werkzeug default (scrypt). Tests pass a fast one.
    if hash_method:
        password_hash = generate_password_hash(password, method=hash_method)
    else:
        password_hash = generate_password_hash(password)
    cur = db.execute(
        """INSERT INTO users (email, password_hash, role, display_name, garage_id)
           VALUES (?, ?, ?, ?, ?)""",
        (email.strip().lower(), password_hash, role, display_name, garage_id),
    )
    return cur.lastrowid


# Reserved for the login lockout stretch goal (S1), not built yet.
def record_failed_login(db, user_id: int) -> None:
    db.execute("UPDATE users SET failed_logins = failed_logins + 1 WHERE id = ?", (user_id,))


# Reserved for the login lockout stretch goal (S1), not built yet.
def reset_failed_logins(db, user_id: int) -> None:
    db.execute("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = ?", (user_id,))
