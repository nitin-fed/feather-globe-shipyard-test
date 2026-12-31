"""Tests for server.py: the Employee REST API and the AI chat endpoint."""

import sqlite3
from contextlib import closing
from datetime import date

import pytest
from conftest import FakeGroq
from fastapi import HTTPException
from groq import Groq

import server

# ---------- helpers ----------

def first_employee(client, **overrides):
    body = {
        "name": "Ada Lovelace",
        "email": "ada@example.com",
        "age": 36,
        "credit_card_number": "4111-1111-1111-1111",
    }
    body.update(overrides)
    return client.post("/employees", json=body)


# ---------- database helper ----------

def test_get_conn_rolls_back_when_block_raises(db_path):
    with pytest.raises(RuntimeError), server.get_conn() as conn:
        conn.execute("INSERT INTO employees (name, email) VALUES ('x', 'x@example.com')")
        raise RuntimeError("boom")

    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0] == 4


def test_get_conn_commits_on_success(db_path):
    with server.get_conn() as conn:
        conn.execute("INSERT INTO employees (name, email) VALUES ('x', 'x@example.com')")

    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0] == 5


# ---------- CORS ----------

@pytest.mark.parametrize("origin", ["http://localhost:3000", "http://localhost:4173"])
def test_cors_allows_the_ui_origins(client, origin):
    response = client.options(
        "/employees",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert response.headers["access-control-allow-origin"] == origin


def test_cors_rejects_other_origins(client):
    response = client.options(
        "/employees",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in response.headers


# ---------- GET /employees ----------

def test_list_returns_all_employees_in_id_order(client):
    response = client.get("/employees")

    assert response.status_code == 200
    body = response.json()
    assert [e["id"] for e in body] == [1, 2, 3, 4]
    assert body[0] == {
        "id": 1,
        "name": "Alice Johnson",
        "email": "alice.johnson@example.com",
        "age": 29,
        "date_of_joining": "2019-03-15",
        "credit_card_number": "5766-6930-7590-4934",
        "is_active": True,
    }


def test_list_supports_limit_and_offset(client):
    body = client.get("/employees", params={"limit": 2, "offset": 1}).json()
    assert [e["id"] for e in body] == [2, 3]


def test_list_returns_empty_list_past_the_end(client):
    assert client.get("/employees", params={"offset": 99}).json() == []


# ---------- GET /employees/{id} ----------

def test_get_one_employee(client):
    response = client.get("/employees/3")
    assert response.status_code == 200
    assert response.json()["name"] == "Carla Diaz"


def test_get_employee_with_null_card_number(client, db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("UPDATE employees SET credit_card_number = NULL WHERE id = 4")
        conn.commit()

    response = client.get("/employees/4")
    assert response.status_code == 200
    assert response.json()["credit_card_number"] is None


def test_get_missing_employee_returns_404(client):
    response = client.get("/employees/999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Employee 999 not found"}


# ---------- GET /employees/search ----------

@pytest.mark.parametrize(
    "params, expected_ids",
    [
        ({"name": "ALICE"}, [1]),  # case-insensitive part of the name
        ({"name": "smith"}, [2]),
        ({"email": "EXAMPLE.ORG"}, [3]),
        ({"min_age": 30}, [2, 3]),
        ({"max_age": 30}, [1]),
        ({"min_age": 30, "max_age": 40}, [2]),
        ({"joined_after": "2019-03-15"}, [3, 4]),  # strictly after
        ({"joined_before": "2019-03-15"}, [2]),  # strictly before
        ({"joined_after": "2017-01-01", "joined_before": "2021-01-01"}, [1, 2]),
        ({"name": "a", "limit": 2}, [1, 2]),
        ({"name": "a", "limit": 1, "offset": 1}, [2]),
    ],
)
def test_search_filters(client, params, expected_ids):
    response = client.get("/employees/search", params=params)

    assert response.status_code == 200
    assert [e["id"] for e in response.json()] == expected_ids


def test_search_without_filters_returns_everyone(client):
    body = client.get("/employees/search").json()
    assert [e["id"] for e in body] == [1, 2, 3, 4]


def test_search_ignores_empty_name_and_email(client):
    body = client.get("/employees/search", params={"name": "", "email": ""}).json()
    assert len(body) == 4


def test_search_is_not_captured_by_the_id_route(client):
    # /employees/search must hit the search handler, not get_employee("search").
    assert client.get("/employees/search").status_code == 200


@pytest.mark.parametrize(
    "params",
    [
        {"min_age": -1},
        {"max_age": 151},
        {"limit": 0},
        {"limit": 1001},
        {"offset": -1},
        {"joined_after": "not-a-date"},
    ],
)
def test_search_rejects_invalid_parameters(client, params):
    assert client.get("/employees/search", params=params).status_code == 422


# ---------- POST /employees ----------

def test_create_employee_with_explicit_joining_date(client, db_rows):
    response = first_employee(
        client,
        date_of_joining="2023-05-06",
        credit_card_number="4111-1111-1111-1111",
    )

    assert response.status_code == 201
    body = response.json()
    assert body == {
        "id": 5,
        "name": "Ada Lovelace",
        "email": "ada@example.com",
        "age": 36,
        "date_of_joining": "2023-05-06",
        "credit_card_number": "4111-1111-1111-1111",
        "is_active": True,
    }
    assert db_rows("SELECT name FROM employees WHERE id = 5") == [{"name": "Ada Lovelace"}]


def test_create_employee_defaults_joining_date_to_today(client, monkeypatch):
    class FrozenDate(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 20)

    monkeypatch.setattr(server, "date", FrozenDate)

    response = first_employee(client)

    assert response.status_code == 201
    assert response.json()["date_of_joining"] == "2026-12-20"


def test_create_employee_with_only_required_fields(client):
    response = client.post("/employees", json={"name": "Min", "email": "min@example.com"})

    assert response.status_code == 201
    body = response.json()
    assert body["age"] is None
    assert body["credit_card_number"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "x" * 101},
        {"email": "not-an-email"},
        {"email": "a@b.c" + "d" * 100},
        {"age": 151},
        {"age": -1},
        {"date_of_joining": "2023/05/06"},
        {"credit_card_number": "1" * 33},
    ],
)
def test_create_employee_rejects_invalid_input(client, overrides):
    assert first_employee(client, **overrides).status_code == 422


def test_create_employee_requires_name_and_email(client):
    assert client.post("/employees", json={"age": 20}).status_code == 422


# ---------- PATCH /employees/{id} ----------

def test_patch_changes_only_sent_fields(client, db_rows):
    response = client.patch("/employees/1", json={"age": 30})

    assert response.status_code == 200
    assert response.json()["age"] == 30
    assert response.json()["name"] == "Alice Johnson"
    assert db_rows("SELECT age FROM employees WHERE id = 1") == [{"age": 30}]


def test_patch_can_change_every_field(client):
    response = client.patch(
        "/employees/2",
        json={
            "name": "Brian B. Smith",
            "email": "bbs@example.com",
            "age": 35,
            "date_of_joining": "2018-01-01",
            "credit_card_number": "1234",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": 2,
        "name": "Brian B. Smith",
        "email": "bbs@example.com",
        "age": 35,
        "date_of_joining": "2018-01-01",
        "credit_card_number": "1234",
        "is_active": True,
    }


def test_patch_can_set_a_field_to_null(client):
    response = client.patch("/employees/1", json={"age": None})
    assert response.status_code == 200
    assert response.json()["age"] is None


def test_patch_with_no_fields_is_rejected(client):
    response = client.patch("/employees/1", json={})
    assert response.status_code == 400
    assert response.json() == {"detail": "No fields to update"}


def test_patch_missing_employee_returns_404(client):
    assert client.patch("/employees/999", json={"age": 20}).status_code == 404


def test_patch_rejects_invalid_values(client):
    assert client.patch("/employees/1", json={"email": "bad"}).status_code == 422


# ---------- DELETE /employees/{id} ----------

def test_delete_removes_the_employee(client):
    assert client.delete("/employees/4").status_code == 204
    assert client.get("/employees/4").status_code == 404


def test_delete_missing_employee_returns_404(client):
    response = client.delete("/employees/999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Employee 999 not found"}


# ---------- Groq client ----------

def test_get_groq_client_requires_an_api_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    server.get_groq_client.cache_clear()

    with pytest.raises(HTTPException) as excinfo:
        server.get_groq_client()

    assert excinfo.value.status_code == 500
    assert excinfo.value.detail == "GROQ_API_KEY is not configured"


def test_get_groq_client_builds_a_client_when_key_is_set(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    server.get_groq_client.cache_clear()

    client = server.get_groq_client()

    assert isinstance(client, Groq)
    server.get_groq_client.cache_clear()


# ---------- POST /chat ----------

def test_chat_without_user_uses_the_generic_prompt(client, groq):
    response = client.post(
        "/chat", json={"messages": [{"role": "user", "content": "hi"}]}
    )

    assert response.status_code == 200
    assert response.json() == {"reply": "Hello from the model"}
    system = groq.calls[0]["messages"][0]
    assert system["role"] == "system"
    assert "discussing this employee" not in system["content"]
    assert groq.calls[0]["messages"][1] == {"role": "user", "content": "hi"}


def test_chat_with_user_puts_the_employee_in_the_prompt(client, groq):
    response = client.post(
        "/chat",
        json={"messages": [{"role": "user", "content": "who?"}], "user_id": 1},
    )

    assert response.status_code == 200
    system = groq.calls[0]["messages"][0]["content"]
    assert "discussing this employee" in system
    assert "name=Alice Johnson" in system
    assert "email=alice.johnson@example.com" in system
    assert "age=29" in system
    assert "joined=2019-03-15" in system


def test_chat_with_unknown_user_returns_404(client, groq):
    response = client.post(
        "/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "user_id": 999},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Employee 999 not found"}
    assert groq.calls == []


def test_chat_keeps_the_whole_conversation_in_order(client, groq):
    history = [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "two"},
        {"role": "user", "content": "three"},
    ]
    client.post("/chat", json={"messages": history})

    assert groq.calls[0]["messages"][1:] == history


def test_chat_uses_default_model_when_env_is_unset(client, groq, monkeypatch):
    monkeypatch.delenv("GROQ_MODEL", raising=False)

    client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    assert groq.calls[0]["model"] == "llama-3.3-70b-versatile"


def test_chat_uses_model_from_env(client, groq, monkeypatch):
    monkeypatch.setenv("GROQ_MODEL", "my-model")

    client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    assert groq.calls[0]["model"] == "my-model"


def test_chat_returns_empty_reply_when_model_sends_no_content(client, monkeypatch):
    fake = FakeGroq(content_is_none=True)
    monkeypatch.setattr(server, "get_groq_client", lambda: fake)

    response = client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    assert response.json() == {"reply": ""}


def test_chat_turns_provider_errors_into_502(client, monkeypatch):
    fake = FakeGroq(error=RuntimeError("rate limited"))
    monkeypatch.setattr(server, "get_groq_client", lambda: fake)

    response = client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    assert response.status_code == 502
    assert response.json() == {"detail": "AI provider error: rate limited"}


def test_chat_without_api_key_reports_a_502_with_the_reason(client, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    server.get_groq_client.cache_clear()

    response = client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    assert response.status_code == 502
    assert "GROQ_API_KEY is not configured" in response.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"messages": []},
        {"messages": [{"role": "system", "content": "hi"}]},
        {"messages": [{"role": "user", "content": ""}]},
        {"messages": [{"role": "user", "content": "x" * 4001}]},
        {"messages": [{"role": "user", "content": "hi"}] * 51},
    ],
)
def test_chat_rejects_invalid_requests(client, groq, body):
    assert client.post("/chat", json=body).status_code == 422
    assert groq.calls == []


# ---------- database configuration ----------

def test_get_conn_requires_db_path(monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", None)

    with pytest.raises(RuntimeError, match="DB_PATH is not set"), server.get_conn():
        pass


# ---------- POST /auth/login ----------

def login(client, username, password):
    return client.post("/auth/login", json={"username": username, "password": password})


def test_login_with_valid_credentials(client, db_rows):
    response = login(client, "alice.johnson", "correct-horse")

    assert response.status_code == 200
    assert response.json() == {"employee_id": 1, "username": "alice.johnson"}
    assert db_rows("SELECT last_login_at IS NOT NULL AS seen FROM employee_auth WHERE employee_id = 1") == [{"seen": 1}]


def test_login_username_is_case_insensitive(client):
    assert login(client, "ALICE.JOHNSON", "correct-horse").status_code == 200


def test_login_wrong_password(client):
    response = login(client, "alice.johnson", "wrong")

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid username or password"}


def test_login_unknown_user_gets_the_same_error(client):
    response = login(client, "nobody", "correct-horse")

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid username or password"}


def test_login_inactive_employee_is_rejected(client, db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("UPDATE employees SET is_active = 0 WHERE id = 1")
        conn.commit()

    assert login(client, "alice.johnson", "correct-horse").status_code == 401


def test_login_missing_fields_return_422(client):
    assert client.post("/auth/login", json={"username": "alice.johnson"}).status_code == 422


def test_verify_password_rejects_malformed_hashes():
    assert server.verify_password("x", "not-a-hash") is False
    assert server.verify_password("x", "md5$abc$def") is False
