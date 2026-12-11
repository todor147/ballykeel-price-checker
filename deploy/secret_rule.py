"""The one rule for what counts as a usable secret key file.

The WSGI file imports check_secret_file and the setup script runs this file, so both
accept and reject exactly the same files.

Rule: read the bytes, decode as UTF-8 (a leading byte-order mark is dropped), strip whitespace
at both ends, then require at least 32 characters and no whitespace or control characters
(NUL included) inside.
"""
import sys
import unicodedata

MIN_LENGTH = 32


def check_secret_file(path):
    """Return (status, detail): status is "ok", "invalid" or "unreadable"."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        return "unreadable", str(exc)
    try:
        key = data.decode("utf-8-sig").strip()  # utf-8-sig drops a leading BOM (Notepad adds one)
    except UnicodeDecodeError:
        return "invalid", "it is not valid UTF-8 text"
    if len(key) < MIN_LENGTH:
        return "invalid", f"it has fewer than {MIN_LENGTH} characters"
    if any(char.isspace() or unicodedata.category(char).startswith("C") for char in key):
        return "invalid", "it contains whitespace or control characters"
    return "ok", key


if __name__ == "__main__":
    # Usage: secret_rule.py FILE [--print-key]
    # Exit 0 if fine, 3 if invalid (replace it), 2 if it could not be read (stop).
    # The key is printed to stdout only for a good file and only with --print-key.
    outcome, message = check_secret_file(sys.argv[1])
    if outcome != "ok":
        print(f"{sys.argv[1]}: {message}", file=sys.stderr)
    elif "--print-key" in sys.argv[2:]:
        sys.stdout.buffer.write(message.encode("utf-8") + b"\n")
        sys.stdout.flush()
    sys.exit({"ok": 0, "invalid": 3, "unreadable": 2}[outcome])
