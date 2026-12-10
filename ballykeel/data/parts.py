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


# Part numbers are matched with these characters removed, so "brk1042" finds "BRK-1042".
SQUASH_CHARS = ("-", " ", ".", "/")
# Constant SQL text (never built from user input) that strips the same characters from the column.
_SQUASHED_PN = "REPLACE(REPLACE(REPLACE(REPLACE(part_number,'-',''),' ',''),'.',''),'/','')"


def squash(text: str) -> str:
    """Remove the separator characters from text."""
    for ch in SQUASH_CHARS:
        text = text.replace(ch, "")
    return text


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
        clauses = ["part_number LIKE ? ESCAPE '\\'", "description LIKE ? ESCAPE '\\'"]
        params += [pattern, pattern]
        squashed = squash(term)
        # Squash first, then escape. One character is too little: "b-" would match every B.
        if len(squashed) >= MIN_QUERY_LENGTH:
            clauses.append(_SQUASHED_PN + " LIKE ? ESCAPE '\\'")
            params.append(f"%{_like_escape(squashed)}%")
        where.append("(" + " OR ".join(clauses) + ")")

    # Exact part number first, then part numbers starting with the query, then the rest.
    sql = (
        "SELECT part_number, description, list_price_cents, stock FROM parts WHERE "
        + " AND ".join(where)
        + " ORDER BY CASE WHEN " + _SQUASHED_PN + " = ? THEN 0"
        " WHEN " + _SQUASHED_PN + " LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END, part_number"
        " LIMIT ?"
    )
    squashed_query = squash(query).upper()
    params += [squashed_query, _like_escape(squashed_query) + "%", limit + 1]
    rows = db.execute(sql, params).fetchall()
    return rows[:limit], len(rows) > limit

