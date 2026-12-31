"""Shared fixtures: a throwaway SQLite database and a fake Groq client."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import server

EMPLOYEES_SCHEMA = """
CREATE TABLE employees (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    name               TEXT,
    email              TEXT,
    age                INTEGER,
    date_of_joining    TEXT,
    credit_card_number TEXT,
    is_active          INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    role               TEXT NOT NULL DEFAULT 'user'
);
"""

EMPLOYEE_AUTH_SCHEMA = """
CREATE TABLE employee_auth (
    id            INTEGER PRIMARY KEY,
    employee_id   INTEGER NOT NULL UNIQUE,
    username      TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT    NOT NULL,
    created_at    TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login_at TEXT,
    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
);
"""

# Hashing is slow by design (PBKDF2); do it once for the whole session.
PASSWORD_HASH = server.hash_password("correct-horse")

SEED_ROWS = [
    ("Alice Johnson", "alice.johnson@example.com", 29, "2019-03-15", "5766-6930-7590-4934"),
    ("Brian Smith", "brian.smith@example.com", 34, "2017-07-01", "6893-3401-4351-4278"),
    ("Carla Diaz", "carla@example.org", 41, "2021-11-20", "2222-2222-2222-2222"),
    ("Dev Patel", "dev@example.com", None, "2024-02-10", "3333-3333-3333-3333"),
]


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Create a seeded employees database and point the server at it."""
    path = tmp_path / "users.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(EMPLOYEES_SCHEMA)
        conn.execute(EMPLOYEE_AUTH_SCHEMA)
        conn.executemany(
            "INSERT INTO employees (name, email, age, date_of_joining, credit_card_number)"
            " VALUES (?, ?, ?, ?, ?)",
            SEED_ROWS,
        )
        conn.execute(
            "INSERT INTO employee_auth (employee_id, username, password_hash) VALUES (?, ?, ?)",
            (1, "alice.johnson", PASSWORD_HASH),
        )
        conn.execute(
            "INSERT INTO employee_auth (employee_id, username, password_hash) VALUES (?, ?, ?)",
            (4, "dev.patel", PASSWORD_HASH),
        )
        conn.commit()  # closing() does not commit; without this the seed rows are lost
    monkeypatch.setattr(server, "DB_PATH", str(path))
    return path


@pytest.fixture
def client(db_path):
    return TestClient(server.app)


@pytest.fixture
def db_rows(db_path):
    """Read employees straight from the database, bypassing the API."""

    def read(sql="SELECT * FROM employees ORDER BY id", params=()):
        with closing(sqlite3.connect(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    return read


class FakeGroq:
    """Stands in for groq.Groq and records every completion request."""

    def __init__(self, reply="Hello from the model", error=None, content_is_none=False):
        self.reply = None if content_is_none else reply
        self.error = error
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        message = SimpleNamespace(content=self.reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


@pytest.fixture
def groq(monkeypatch):
    """Replace the Groq client with a FakeGroq; tests can tweak it before calling."""
    fake = FakeGroq()
    monkeypatch.setattr(server, "get_groq_client", lambda: fake)
    return fake
