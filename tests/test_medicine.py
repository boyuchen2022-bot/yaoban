"""药箱集成测试。使用真实鉴权与独立 SQLite 文件，固定北京时间。"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db, medicine

NOW = datetime(2024, 2, 2, 12, 0, tzinfo=medicine.BEIJING)
TODAY = NOW.date().isoformat()


def login(name, role="member"):
    user = db.create_user(name, "sample-password", role)
    return {"Authorization": "Bearer " + db.issue(user)["token"]}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("YAOBAN_DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(medicine, "_now", lambda: NOW)
    db.initialize()
    medicine.initialize()
    app = FastAPI()
    app.include_router(medicine.router)
    with TestClient(app, headers=login("family")) as c:
        yield c


def state(c, **params):
    response = c.get("/api/state", params=params)
    assert response.is_success, response.text
    return response.json()


def add(c, **overrides):
    payload = {
        "profile_id": state(c)["profile_id"],
        "name": "样例片（虚构）",
        "kind": "补剂",
        "unit": "片",
        "times": ["20:00", "08:00"],
        "dose": 2,
        "stock": 10,
        "threshold": 3,
        "interval": 1,
        "start": "2024-01-31",
        "expiry": "2024-09-18",
    }
    response = c.post("/api/medicines", json={**payload, **overrides})
    assert response.is_success, response.text
    return response.json()


def mark(c, mid, taken=True, day=TODAY, time="08:00"):
    return c.post(
        "/api/checkins",
        json={
            "medicine_id": mid,
            "date": day,
            "time": time,
            "taken": taken,
        },
    )


def test_first_visit_and_concurrent_confirmations(client):
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(lambda _: state(client), range(8)))
        assert all(r == results[0] for r in results)
        assert [p["name"] for p in results[0]["profiles"]] == ["本人"]
        mid = add(client)["id"]
        for taken, balance in ((True, 8), (False, 10)):
            confirmations = list(
                workers.map(
                    lambda _, value=taken: mark(client, mid, value).json(), range(8)
                )
            )
            assert sum(r["changed"] for r in confirmations) == 1
            assert all(r["stock"] == balance for r in confirmations)
            assert state(client)["medicines"][0]["stock"] == balance


def test_interval_across_month_and_due_only_rate(client):
    item = add(client, interval=2)
    assert item["days_left"] == 5 and not item["low"]
    assert state(client, date="2024-01-30")["schedule"] == []
    assert state(client, date="2024-02-01")["schedule"] == []
    assert [s["time"] for s in state(client, date="2024-01-31")["schedule"]] == [
        "08:00",
        "20:00",
    ]
    assert mark(client, item["id"], day="2024-01-31").is_success
    assert mark(client, item["id"]).is_success
    assert mark(client, item["id"], day="2024-02-01").status_code == 422
    assert mark(client, item["id"], day="2024-02-04").status_code == 409
    assert mark(client, item["id"], time="09:00").status_code == 422
    view = state(client, date="2024-01-31")
    assert view["date"] == "2024-01-31" and view["today"] == TODAY
    for key, size in (("week", 7), ("month", 30)):
        stats = view[key]
        assert len(stats["days"]) == size and stats["days"][-1]["date"] == TODAY
        assert (stats["total"], stats["taken"], stats["missed"], stats["rate"]) == (
            3,
            2,
            1,
            66.7,
        )


def test_leap_day_and_interval_anchor(client):
    add(client, interval=2, start="2024-02-27")
    assert state(client, date="2024-02-28")["schedule"] == []
    assert len(state(client, date="2024-02-29")["schedule"]) == 2
    assert state(client, date="2024-03-01")["schedule"] == []
    assert client.get("/api/state?date=2023-02-29").status_code == 422
    assert state(client)["week"]["total"] == state(client)["week"]["rate"] == 0


def test_dose_changes_keep_history_and_undo_original_stock(client):
    item = add(client)
    mid = item["id"]
    assert item["days_left"] == 2.5 and item["low"]
    assert mark(client, mid, day="2024-02-01").json()["stock"] == 8
    assert mark(client, mid).json()["stock"] == 6
    path = f"/api/medicines/{mid}"
    assert client.patch(path, json={"unit": "袋"}).status_code == 409
    assert client.patch(path, json={"dose": 0.5, "times": ["09:00"]}).is_success
    assert state(client, date="2024-02-01")["schedule"][0]["dose"] == 2
    assert [(s["dose"], s["taken"]) for s in state(client)["schedule"]] == [
        (2, True),
        (0.5, False),
    ]
    assert mark(client, mid, False).json()["stock"] == 8
    assert mark(client, mid, time="09:00").json()["stock"] == 7.5
    assert client.delete(path).is_success
    view = state(client)
    assert not view["medicines"] and view["week"]["taken"] == 2
    assert all(r["taken"] and r["archived"] for r in view["schedule"])
    assert mark(client, mid, False, time="09:00").json()["stock"] == 8
    assert mark(client, mid, time="09:00").status_code == 409
    assert client.patch(path, json={"stock": 20}).status_code == 404


def test_expiry_boundaries_and_midnight(client, monkeypatch):
    dates = [NOW.date() + timedelta(days=n) for n in (-1, 0, 30, 31)]
    items = [add(client, expiry=d.isoformat()) for d in dates]
    assert [m["expiry_status"] for m in items] == ["expired", "soon", "soon", "normal"]
    assert mark(client, items[0]["id"]).status_code == 409
    assert mark(client, items[0]["id"], day="2024-02-01").status_code == 409
    assert mark(client, items[1]["id"]).is_success
    monkeypatch.setattr(medicine, "_now", lambda: NOW + timedelta(hours=12))
    assert state(client)["medicines"][1]["expiry_status"] == "expired"
    assert mark(client, items[1]["id"], time="20:00").status_code == 409
    assert mark(client, items[1]["id"], False).json()["stock"] == 10


def test_inventory_only_fractional_stock_and_restock(client):
    item = add(client, dose=0, times=[], stock=0.1)
    assert item["days_left"] is None and not item["low"]
    assert not state(client)["schedule"]
    path = f"/api/medicines/{item['id']}"
    assert client.patch(path, json={"times": ["08:00"]}).status_code == 422
    assert client.patch(path, json={"times": ["08:00"], "dose": 0.3}).is_success
    assert mark(client, item["id"]).status_code == 409
    assert not state(client)["schedule"][0]["taken"]
    assert client.post(path + "/restock", json={"amount": 0.2}).json()["stock"] == 0.3
    assert mark(client, item["id"]).json()["stock"] == 0
    assert mark(client, item["id"], False).json()["stock"] == 0.3
    for amount in (0, -1, 0.0001, True, "0.01"):
        assert (
            client.post(path + "/restock", json={"amount": amount}).status_code == 422
        )


def test_fractional_dose_exact_restock_threshold(client):
    item = add(client, dose=0.7, times=["08:00"], stock=2.1, threshold=3)
    assert item["low"] and item["days_left"] == 3
    result = client.post(f"/api/medicines/{item['id']}/restock", json={"amount": 0.1})
    assert not result.json()["low"]


def test_profiles_with_same_name_and_account_isolation(client):
    first = state(client)["profile_id"]
    assert client.delete(f"/api/profiles/{first}").status_code == 409
    second = client.post("/api/profiles", json={"name": "本人"}).json()["id"]
    item = add(client)
    mid = item["id"]
    add(client, profile_id=second)
    assert mark(client, mid).is_success
    sibling = state(client, profile_id=second)
    assert sibling["week"]["taken"] == 0 and sibling["medicines"][0]["stock"] == 10
    path = f"/api/medicines/{mid}"
    assert client.patch(path, json={"profile_id": second}).status_code == 409
    assert client.patch(f"/api/profiles/{second}", json={"name": "爸爸"}).is_success
    other = login("other")
    for method, url, body in (
        ("GET", f"/api/state?profile_id={first}", None),
        ("PATCH", f"/api/profiles/{first}", {"name": "冒名"}),
        ("DELETE", f"/api/profiles/{first}", None),
        ("PATCH", path, {"stock": 100}),
        ("DELETE", path, None),
        ("POST", path + "/restock", {"amount": 10}),
        (
            "POST",
            "/api/checkins",
            {"medicine_id": mid, "date": TODAY, "time": "08:00", "taken": False},
        ),
        (
            "POST",
            "/api/medicines",
            {
                "profile_id": first,
                "name": "虚构",
                "kind": "补剂",
                "unit": "片",
                "expiry": TODAY,
            },
        ),
    ):
        assert client.request(method, url, headers=other, json=body).status_code == 404
    assert not client.get("/api/backup", headers=other).json()["medicines"]
    viewer = login("guest", "viewer")
    assert (
        client.post("/api/profiles", headers=viewer, json={"name": "本人"}).status_code
        == 403
    )
    assert (
        client.post(
            "/api/restore", headers=viewer, json=client.get("/api/backup").json()
        ).status_code
        == 403
    )
    assert client.delete(f"/api/profiles/{second}").is_success
    assert (
        len(state(client)["profiles"]) == 1
        and state(client)["medicines"][0]["stock"] == 8
    )


def test_invalid_input(client):
    path = "/api/medicines/" + str(add(client)["id"])
    for data in (
        {},
        {"stock": -1},
        {"stock": None},
        {"unknown": True},
        {"name": "     "},
        {"name": "<script>"},
        {"times": ["23:60"]},
        {"times": ["08:00", "08:00"]},
        {"start": "2024-02-30"},
        {"interval": False},
        {"interval": 0},
        {"dose": 0},
        {"threshold": -1},
        {"kind": "其他"},
        {"profile_id": 2**63},
    ):
        assert client.patch(path, json=data).status_code == 422
    assert client.delete(f"/api/medicines/{2**64}").status_code == 422


def test_backup_roundtrip_repeated_restore_and_foreign_id_safety(client):
    other = login("other")
    original = client.get("/api/backup", headers=other).json()
    with db.connect() as conn:
        uid = conn.execute("SELECT id FROM users WHERE username='family'").fetchone()[0]
    medicine.seed(uid)
    medicine.seed(uid)
    view = state(client)
    assert [p["name"] for p in view["profiles"]] == ["本人", "妈妈", "爸爸"]
    assert all("虚构" in m["name"] for m in view["medicines"])
    assert {m["expiry_status"] for m in view["medicines"]} == {
        "normal",
        "soon",
        "expired",
    }
    assert any(m["low"] for m in view["medicines"])
    assert {s["taken"] for s in view["schedule"]} == {True, False}
    mid = view["medicines"][0]["id"]
    assert client.patch(f"/api/medicines/{mid}", json={"dose": 2}).is_success
    assert client.delete(f"/api/medicines/{mid}").is_success
    exported = client.get("/api/backup").json()
    previous = state(client)
    for _ in range(2):
        assert client.post("/api/restore", json=exported).is_success
        assert client.get("/api/backup").json() == exported
        assert state(client)["month"] == previous["month"]
        assert client.get("/api/backup", headers=other).json() == original
    assert client.delete(f"/api/medicines/{mid}").status_code == 404


def test_malformed_backup_never_replaces_valid_data(client):
    mid = add(client)["id"]
    add(client)
    assert mark(client, mid).is_success
    clean = client.get("/api/backup").json()
    for section, changes in (
        ("profiles", {"user_id": 999}),
        ("profiles", {"name": "<script>"}),
        ("medicines", {"profile_id": 99}),
        ("medicines", {"stock": -1}),
        ("plans", {"id": 2}),
        ("plans", {"effective": TODAY}),
        ("plans", {"medicine_id": 999}),
        ("plans", {"times": ["99:01"]}),
        ("checkins", {"plan_id": 2}),
        ("checkins", {"date": "2024-02-03"}),
        ("checkins", {"time": "11:00"}),
        ("checkins", {"taken": True}),
    ):
        modified = deepcopy(clean)
        modified[section][0].update(changes)
        assert client.post("/api/restore", json=modified).status_code == 422
    for changes in (
        {"format": "unknown"},
        {"profiles": []},
        {"plans": []},
        {"checkins": clean["checkins"] * 2},
        {"users": [{"role": "admin"}]},
    ):
        assert client.post("/api/restore", json={**clean, **changes}).status_code == 422
    assert client.get("/api/backup").json() == clean


def test_database_failure_rolls_back_each_write(client):
    mid = add(client)["id"]
    snapshot = client.get("/api/backup").json()
    with db.connect(write=True) as conn:
        conn.execute("""CREATE TRIGGER stop_checkin BEFORE INSERT ON checkins
                        BEGIN SELECT RAISE(ABORT,'test'); END""")
        conn.execute("""CREATE TRIGGER stop_plan BEFORE INSERT ON plans
                        BEGIN SELECT RAISE(ABORT,'test'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        mark(client, mid)
    assert client.get("/api/backup").json() == snapshot
    with pytest.raises(sqlite3.IntegrityError):
        client.post("/api/restore", json=snapshot)
    assert client.get("/api/backup").json() == snapshot
    assert state(client)["medicines"][0]["id"] == mid
