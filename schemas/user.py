"""Pydantic models for request and response bodies."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

# Roles already used in the existing database. Keep in sync with ROLE_OPTIONS in ui/src/components/CreateUserForm.jsx.
UserRole = Literal["Admin", "Manager", "Developer", "Guest", "User"]


class UserCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=50)
    last_name: str = Field(min_length=1, max_length=50)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    age: int | None = Field(default=None, ge=0, le=150)
    is_active: bool = True
    role: UserRole = "User"


class UserUpdate(BaseModel):
    """Partial update: only the fields that are sent get changed."""

    first_name: str | None = Field(default=None, min_length=1, max_length=50)
    last_name: str | None = Field(default=None, min_length=1, max_length=50)
    email: EmailStr | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    age: int | None = Field(default=None, ge=0, le=150)
    is_active: bool | None = None
    role: UserRole | None = None


class UserOut(BaseModel):
    """Public view of a user. The password is never returned."""

    id: int
    first_name: str
    last_name: str
    email: str
    age: int | None
    is_active: bool
    role: UserRole
    created_at: datetime | None
