"""Parts queries: reading the catalogue and searching it. All parts SQL for reads lives here."""
from ballykeel.core.catalogue_diff import Part

SEARCH_LIMIT = 50
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100
MAX_TERMS = 5


def load_catalogue(db) -> dict[str, Part]:
    rows = db.execute(
        "SELECT part_number, description, list_price_cents, stock FROM parts"
    ).fetchall()
    return {
        r["part_number"]: Part(r["part_number"], r["description"], r["list_price_cents"], r["stock"])
        for r in rows
    }


def count_parts(db) -> int:
    return db.execute("SELECT COUNT(*) FROM parts").fetchone()[0]


def normalise_query(query: str) -> str:
    """Trim, collapse runs of spaces and cap the length."""
    return " ".join((query or "").split())[:MAX_QUERY_LENGTH]


def words_ignored(query: str) -> bool:
    """True when the query has more words than search_parts will use."""
    return len(normalise_query(query).split(" ")) > MAX_TERMS


def _like_escape(text: str) -> str:
    # In LIKE, % and _ are wildcards. Put a backslash in front of them (and of the
    # backslash itself) so a customer typing "50%" searches for a literal percent sign.
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_parts(db, query: str, limit: int = SEARCH_LIMIT):
    """Return (rows, more_exist). Every word must match the part number or description."""
    query = normalise_query(query)
    if len(query) < MIN_QUERY_LENGTH:
        return [], False

    terms = query.split(" ")[:MAX_TERMS]
    where = []
    params = []
    for term in terms:
        pattern = f"%{_like_escape(term)}%"
        # The SQL text only ever holds "?" placeholders; the user's words go in params.
        where.append("(part_number LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
        params += [pattern, pattern]

    # Exact part number first, then part numbers starting with the query, then the rest.
    sql = (
        "SELECT part_number, description, list_price_cents, stock FROM parts WHERE "
        + " AND ".join(where)
        + " ORDER BY CASE WHEN part_number = ? THEN 0"
        " WHEN part_number LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END, part_number"
        " LIMIT ?"
    )
    params += [query.upper(), _like_escape(query.upper()) + "%", limit + 1]
    rows = db.execute(sql, params).fetchall()
    return rows[:limit], len(rows) > limit


def last_catalogue_update(db) -> str | None:
    """Time of the latest apply or undo, or None if the catalogue was never changed by an upload."""
    row = db.execute(
        """SELECT MAX(ts) FROM (
               SELECT applied_at AS ts FROM uploads WHERE applied_at IS NOT NULL
               UNION ALL
               SELECT rolled_back_at FROM uploads WHERE rolled_back_at IS NOT NULL
           )"""
    ).fetchone()
    return row[0]
