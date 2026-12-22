"""Routes for the `users` table: /users and everything under it."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from db import get_connection, hash_password
from schemas import UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])

USER_COLUMNS = "id, first_name, last_name, email, age, is_active, role, created_at"
DbConn = sqlite3.Connection


def row_to_user(row: sqlite3.Row) -> UserOut:
    data = dict(row)
    data["is_active"] = bool(data["is_active"])
    return UserOut(**data)


EMAIL_TAKEN_DETAIL = "A user with this email already exists"


def ensure_email_available(
    conn: DbConn, email: str, exclude_id: int | None = None
) -> None:
    """Reject the email if another user already has it (case-insensitive).

    Names are not checked: first and last names may repeat.
    """
    row = conn.execute(
        "SELECT id FROM users WHERE email = ? COLLATE NOCASE AND id IS NOT ? LIMIT 1",
        (email, exclude_id),
    ).fetchone()
    if row is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN_DETAIL)


def fetch_user_or_404(conn: DbConn, user_id: int) -> sqlite3.Row:
    row = conn.execute(
        f"SELECT {USER_COLUMNS} FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"User {user_id} not found")
    return row


# 1. Get user by name
@router.get("/by-name/{name}", response_model=UserOut)
def get_user_by_name(name: str, conn: Annotated[DbConn, Depends(get_connection)]):
    """Match first name, last name, or "first last" (case-insensitive).

    The users table has no username column, so the name is matched against
    the name fields. Returns the first match by id.
    """
    row = conn.execute(
        f"""
        SELECT {USER_COLUMNS} FROM users
        WHERE first_name = ? COLLATE NOCASE
           OR last_name  = ? COLLATE NOCASE
           OR (first_name || ' ' || last_name) = ? COLLATE NOCASE
        ORDER BY id
        LIMIT 1
        """,
        (name, name, name),
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No user named '{name}'")
    return row_to_user(row)


# 2. Get all users
@router.get("", response_model=list[UserOut])
def get_all_users(conn: Annotated[DbConn, Depends(get_connection)]):
    rows = conn.execute(f"SELECT {USER_COLUMNS} FROM users ORDER BY id").fetchall()
    return [row_to_user(r) for r in rows]


# 3. Add user
@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def add_user(payload: UserCreate, conn: Annotated[DbConn, Depends(get_connection)]):
    ensure_email_available(conn, payload.email)
    try:
        cur = conn.execute(
            """
            INSERT INTO users (first_name, last_name, email, password, age, is_active, role)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.first_name,
                payload.last_name,
                payload.email,
                hash_password(payload.password),
                payload.age,
                int(payload.is_active),
                payload.role,
            ),
        )
    except sqlite3.IntegrityError:
        # Only reachable if a concurrent insert won the race after the check.
        raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN_DETAIL)
    return row_to_user(fetch_user_or_404(conn, cur.lastrowid))


# 4. Delete user
@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: int, conn: Annotated[DbConn, Depends(get_connection)]):
    fetch_user_or_404(conn, user_id)
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


# 5. Update user details (partial)
@router.patch("/{user_id}", response_model=UserOut)
def update_user_details(
    user_id: int, payload: UserUpdate, conn: Annotated[DbConn, Depends(get_connection)]
):
    fetch_user_or_404(conn, user_id)

    # Only fields the client actually sent. Field names come from the
    # UserUpdate model, not raw input, so building the SET clause is safe.
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No fields to update")

    if changes.get("email") is not None:
        ensure_email_available(conn, changes["email"], exclude_id=user_id)

    assignments, values = [], []
    for field, value in changes.items():
        if field == "password":
            value = hash_password(value)
        elif field == "is_active":
            value = int(value)
        assignments.append(f"{field} = ?")
        values.append(value)

    try:
        conn.execute(
            f"UPDATE users SET {', '.join(assignments)} WHERE id = ?",
            (*values, user_id),
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN_DETAIL)

    return row_to_user(fetch_user_or_404(conn, user_id))
