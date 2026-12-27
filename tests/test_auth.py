import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("YAOBAN_DB", str(tmp_path / "account.db"))
    db.initialize()
    app = FastAPI()
    app.include_router(db.router)
    db.create_user("manager", "test-password-1", "admin")
    with TestClient(app) as c:
        yield c


def signup(c, username="family"):
    data = {"username": username, "password": "local-password-123"}
    return c.post("/api/auth/register", json=data)


def header(response):
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_guard(client):
    assert client.get("/api/auth/me").status_code == 401
    h = header(signup(client))
    assert client.get("/api/auth/me", headers=h).json()["role"] == "member"
    assert client.get("/api/admin/users", headers=h).status_code == 403
    assert signup(client).status_code == 409
    assert client.post("/api/auth/logout", headers=h).is_success
    assert client.get("/api/auth/me", headers=h).status_code == 401


def test_roles(client):
    credentials = {"username": "manager", "password": "test-password-1"}
    login = client.post("/api/auth/login", json=credentials)
    h = header(login)
    reg = signup(client)
    uid = reg.json()["user"]["id"]
    assert len(client.get("/api/admin/users", headers=h).json()) == 2
    assert (
        client.patch(
            "/api/admin/users/1", headers=h, json={"role": "viewer"}
        ).status_code
        == 409
    )
    assert client.patch(
        f"/api/admin/users/{uid}", headers=h, json={"role": "viewer"}
    ).is_success
    assert client.get("/api/auth/me", headers=header(reg)).status_code == 401
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "family", "password": "local-password-123"},
        ).json()["user"]["role"]
        == "viewer"
    )


def test_registration_does_not_grant_admin(client):
    assert (
        client.post(
            "/api/auth/register",
            json={"username": "other", "password": "training", "role": "admin"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "manager", "password": "wrong-password"},
        ).status_code
        == 401
    )
