"""
Employee REST API backed by the `employees` table in the `users` SQLite database.

Run:
    uv run uvicorn server:app --reload

The database location comes only from DB_PATH in .env.
"""

import hashlib
import hmac
import os
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from functools import lru_cache
from typing import Annotated, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from groq import Groq
from pydantic import BaseModel, Field

load_dotenv()  # read GROQ_API_KEY / GROQ_MODEL from server/.env

print("----> How to break PR <----- Webhook text triggered ------->  AB <-----")

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"

# Set DB_PATH in .env (e.g. DB_PATH=/path/to/users.db). No default: the app never guesses a file.
DB_PATH = os.getenv("DB_PATH")

app = FastAPI(title="Employee API")

# Allow the Vite dev server (and its preview build) to call the API from the browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:4173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- database helpers ----------

@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    if not DB_PATH:
        raise RuntimeError("DB_PATH is not set; add it to .env")
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def row_to_employee(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "age": row["age"],
        "date_of_joining": row["date_of_joining"],
        "credit_card_number": row["credit_card_number"],
        "is_active": bool(row["is_active"]),
    }


def fetch_employee_or_404(conn: sqlite3.Connection, employee_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Employee {employee_id} not found")
    return row


# ---------- request / response models ----------

class EmployeeCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    email: str = Field(..., max_length=100, pattern=EMAIL_PATTERN)
    age: int | None = Field(None, ge=0, le=150)
    date_of_joining: str | None = Field(
        None, description="YYYY-MM-DD; defaults to today", pattern=r"^\d{4}-\d{2}-\d{2}$"
    )
    credit_card_number: str | None = Field(None, max_length=32)


class EmployeeUpdate(BaseModel):
    # Every field is optional; only the fields you send are changed.
    name: str | None = Field(None, min_length=1, max_length=100)
    email: str | None = Field(None, max_length=100, pattern=EMAIL_PATTERN)
    age: int | None = Field(None, ge=0, le=150)
    date_of_joining: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    credit_card_number: str | None = Field(None, max_length=32)


class Employee(BaseModel):
    id: int
    name: str
    email: str | None
    age: int | None
    date_of_joining: str | None
    credit_card_number: str | None
    # is_active: bool

# ---------- endpoints ----------

@app.get("/employees", response_model=list[Employee])
def get_employees(limit: int = 100, offset: int = 0):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM employees ORDER BY id LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
    return [row_to_employee(r) for r in rows]


# Declared before /employees/{employee_id} so "search" is not parsed as an id.
@app.get("/employees/search", response_model=list[Employee])
def search_employees(
    name: Annotated[str | None, Query(description="Case-insensitive part of the name")] = None,
    email: Annotated[str | None, Query(description="Case-insensitive part of the email")] = None,
    min_age: Annotated[int | None, Query(ge=0, le=150)] = None,
    max_age: Annotated[int | None, Query(ge=0, le=150)] = None,
    joined_after: Annotated[
        date | None, Query(description="Joined strictly after this date (YYYY-MM-DD)")
    ] = None,
    joined_before: Annotated[
        date | None, Query(description="Joined strictly before this date (YYYY-MM-DD)")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    # Each clause is a fixed string; user values only ever go in as bound parameters.
    clauses: list[str] = []
    params: list = []
    if name:
        clauses.append("instr(lower(name), ?) > 0")
        params.append(name.lower())
    if email:
        clauses.append("instr(lower(email), ?) > 0")
        params.append(email.lower())
    if min_age is not None:
        clauses.append("age >= ?")
        params.append(min_age)
    if max_age is not None:
        clauses.append("age <= ?")
        params.append(max_age)
    if joined_after is not None:
        clauses.append("date_of_joining > ?")
        params.append(joined_after.isoformat())
    if joined_before is not None:
        clauses.append("date_of_joining < ?")
        params.append(joined_before.isoformat())

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM employees {where} ORDER BY id LIMIT ? OFFSET ?"
    params += [limit, offset]

    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_employee(r) for r in rows]


@app.get("/employees/{employee_id}", response_model=Employee)
def get_employee(employee_id: int):
    with get_conn() as conn:
        row = fetch_employee_or_404(conn, employee_id)
    return row_to_employee(row)


@app.post("/employees", response_model=Employee, status_code=status.HTTP_201_CREATED)
def add_employee(body: EmployeeCreate):
    joined = body.date_of_joining or date.today().isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO employees (name, email, age, date_of_joining, credit_card_number)
            VALUES (?, ?, ?, ?, ?)
            """,
            (body.name, body.email, body.age, joined, body.credit_card_number),
        )
        row = fetch_employee_or_404(conn, cur.lastrowid)
    return row_to_employee(row)


@app.patch("/employees/{employee_id}", response_model=Employee)
def update_employee(employee_id: int, body: EmployeeUpdate):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="No fields to update")

    # Column names come only from the fixed model fields above, never from user input.
    assignments = ", ".join(f"{column} = ?" for column in changes)
    values = list(changes.values()) + [employee_id]

    with get_conn() as conn:
        fetch_employee_or_404(conn, employee_id)
        conn.execute(f"UPDATE employees SET {assignments} WHERE id = ?", values)
        row = fetch_employee_or_404(conn, employee_id)
    return row_to_employee(row)


@app.delete("/employees/{employee_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_employee(employee_id: int):
    with get_conn() as conn:
        fetch_employee_or_404(conn, employee_id)
        conn.execute("DELETE FROM employees WHERE id = ?", (employee_id,))


# ---------- AI chat (Groq) ----------

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(..., min_length=1, max_length=50)
    user_id: int | None = Field(None, description="Employee id the chat is about")


class ChatResponse(BaseModel):
    reply: str


@lru_cache
def get_groq_client() -> Groq:
    if not os.getenv("GROQ_API_KEY"):
        raise HTTPException(
            status_code=500, detail="GROQ_API_KEY is not configured"
        )
    return Groq()


def build_system_prompt(conn: sqlite3.Connection, employee_id: int | None) -> str:
    prompt = "You are a helpful AI assistant inside an employee directory application. Be concise."
    if employee_id is None:
        return prompt
    row = conn.execute(
        "SELECT name, email, age, date_of_joining FROM employees WHERE id = ?",
        (employee_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Employee {employee_id} not found")
    return (
        f"{prompt}\nThe user is currently discussing this employee: "
        f"name={row['name']}, email={row['email']}, age={row['age']}, "
        f"joined={row['date_of_joining']}."
    )


@app.post("/chat", response_model=ChatResponse, tags=["chat"])
def chat(body: ChatRequest):
    with get_conn() as conn:
        system_prompt = build_system_prompt(conn, body.user_id)

    messages = [{"role": "system", "content": system_prompt}]
    messages += [m.model_dump() for m in body.messages]

    try:
        completion = get_groq_client().chat.completions.create(
            model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            messages=messages,
        )
    except Exception as exc:  # surface provider errors as 502 instead of a raw 500
        raise HTTPException(
            status_code=502, detail=f"AI provider error: {exc}"
        ) from exc

    reply = completion.choices[0].message.content or ""
    return ChatResponse(reply=reply)


# ---------- authentication (employee_auth table) ----------

PBKDF2_ITERATIONS = 600_000


def hash_password(password: str) -> str:
    """Format used for employee_auth.password_hash: pbkdf2_sha256$<salt>$<hex digest>."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, expected = stored.split("$")
    except ValueError:
        return False
    if scheme != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS
    )
    return hmac.compare_digest(digest.hex(), expected)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=128)


class LoginResponse(BaseModel):
    employee_id: int
    username: str


@app.post("/auth/login", response_model=LoginResponse, tags=["auth"])
def login(body: LoginRequest):
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT a.employee_id, a.username, a.password_hash, e.is_active
            FROM employee_auth AS a
            JOIN employees AS e ON e.id = a.employee_id
            WHERE a.username = ?
            """,
            (body.username,),
        ).fetchone()

        # Same error for unknown user, wrong password and inactive employee.
        if (
            row is None
            or not bool(row["is_active"])
            or not verify_password(body.password, row["password_hash"])
        ):
            raise HTTPException(status_code=401, detail="Invalid username or password")

        conn.execute(
            "UPDATE employee_auth SET last_login_at = CURRENT_TIMESTAMP WHERE employee_id = ?",
            (row["employee_id"],),
        )
    return LoginResponse(employee_id=row["employee_id"], username=row["username"])
