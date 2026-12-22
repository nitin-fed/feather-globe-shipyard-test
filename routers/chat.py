"""AI chat endpoint. Uses Groq (GROQ_API_KEY / GROQ_MODEL from .env).

POST /chat  -> send the conversation so far, optionally with a user_id so the
               assistant knows which profile the chat is about.
"""

import os
import sqlite3
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from groq import Groq
from pydantic import BaseModel, Field

from db import get_connection

router = APIRouter(prefix="/chat", tags=["chat"])


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=50)
    user_id: int | None = None


class ChatResponse(BaseModel):
    reply: str


@lru_cache
def get_groq_client() -> Groq:
    if not os.getenv("GROQ_API_KEY"):
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "GROQ_API_KEY is not configured"
        )
    return Groq()


def build_system_prompt(conn: sqlite3.Connection, user_id: int | None) -> str:
    prompt = "You are a helpful AI assistant inside a user-profile application. Be concise."
    if user_id is None:
        return prompt
    row = conn.execute(
        "SELECT first_name, last_name, email, age, is_active, role FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"User {user_id} not found")
    return (
        f"{prompt}\nThe user is currently discussing this profile: "
        f"name={row['first_name']} {row['last_name']}, email={row['email']}, "
        f"age={row['age']}, active={bool(row['is_active'])}, role={row['role']}."
    )


@router.post("", response_model=ChatResponse)
def chat(body: ChatRequest, conn: Annotated[sqlite3.Connection, Depends(get_connection)]):
    system_prompt = build_system_prompt(conn, body.user_id)
    messages = [{"role": "system", "content": system_prompt}]
    messages += [m.model_dump() for m in body.messages]

    try:
        completion = get_groq_client().chat.completions.create(
            model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            messages=messages,
        )
    except Exception as exc:  # surface provider errors as 502 instead of a raw 500
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"AI provider error: {exc}") from exc

    reply = completion.choices[0].message.content or ""
    return ChatResponse(reply=reply)
