"""SQLite connection handling and password hashing helpers."""

import hashlib
import os
import secrets
import sqlite3
from collections.abc import Iterator
from pathlib import Path

# Default: <project>/db/profile-db.db (server/ and db/ are siblings).
# Override with the PROFILE_DB_PATH environment variable if needed.
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "db" / "profile-db.db"
DB_PATH = Path(os.getenv("PROFILE_DB_PATH", DEFAULT_DB_PATH))

PBKDF2_ITERATIONS = 600_000

# Idempotent schema: safe to run on every startup. Matches the columns that
# routers/users.py reads and writes. Existing tables are left untouched.
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    first_name  TEXT    NOT NULL,
    last_name   TEXT    NOT NULL,
    email       TEXT    NOT NULL UNIQUE,
    password    TEXT    NOT NULL,
    age         INTEGER,
    is_active   INTEGER NOT NULL DEFAULT 1,
    role        TEXT    NOT NULL DEFAULT 'User',
    created_at  TEXT    DEFAULT CURRENT_TIMESTAMP
);
"""

# Columns added after the first release. CREATE TABLE IF NOT EXISTS does not
# alter an existing table, so these are added with ALTER TABLE when missing.
MIGRATION_COLUMNS = {
    "role": "TEXT NOT NULL DEFAULT 'User'",
}


def init_db() -> None:
    """Create the database folder, file and tables if they don't exist yet."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(SCHEMA_SQL)
        existing = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        for column, definition in MIGRATION_COLUMNS.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")


def get_connection() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: one connection per request, committed on success."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def hash_password(password: str) -> str:
    """Hash a password with PBKDF2-SHA256 and a random salt (stdlib only)."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${salt}${digest.hex()}"
