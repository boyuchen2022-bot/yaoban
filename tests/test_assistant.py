"""Test the assistant against an isolated database, with no external API calls."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import assistant, db, medicine


def auth(user):
    return {"Authorization": "Bearer " + db.issue(user)["token"]}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("YAOBAN_DB", str(tmp_path / "chat.sqlite3"))
    monkeypatch.setattr(assistant, "_pending", {})
    db.initialize()
    medicine.initialize()
    user = db.create_user("member", "A-user-for-tests")
    medicine.seed(user["id"])
    app = FastAPI()
    app.include_router(assistant.router)
    app.include_router(medicine.router)
    with TestClient(app, headers=auth(user)) as c:
        yield c


def send(client, message="", *, file=None, provider="rules", headers=None, **data):
    return client.post(
        "/api/chat",
        headers=headers,
        files={"file": file} if file else None,
        data={"message": message, "provider": provider, **data},
    )


def preview(client, message, **kwargs):
    r = send(client, message, **kwargs)
    assert r.status_code == 200, r.text
    assert r.json()["action"] == "preview"
    return r.json()["confirm_token"]


def meds(client):
    return client.get("/api/state").json()["medicines"]


def test_explicit_crud_and_single_use(client):
    token = preview(client, "新增 晨光片 补剂 库存20片 有效期2030-12-31", profile_id=1)
    assert len(meds(client)) == 5
    assert (
        send(client, confirm_token=token, profile_id=1).json()["action"] == "confirmed"
    )
    assert send(client, confirm_token=token).status_code == 409
    item = meds(client)[-1]
    assert (item["stock"], item["times"], item["dose"]) == (20, [], 0)
    assert "20片" in send(client, "查看晨光片库存").json()["reply"]
    for message, expected in (("补货 晨光片 10片", 30), ("把晨光片的库存改为8片", 8)):
        token = preview(client, message)
        assert send(client, confirm_token=token).is_success
        assert meds(client)[-1]["stock"] == expected
    token = preview(client, "删除 晨光片")
    assert len(meds(client)) == 6
    assert send(client, confirm_token=token).is_success
    assert len(meds(client)) == 5


def test_stale_bound_expiring_token(client):
    token = preview(client, "给晨禾片补货2片", profile_id=1)
    other = auth(db.create_user("other", "other-for-test"))
    assert send(client, confirm_token=token, headers=other).status_code == 409
    assert send(client, "库存", profile_id=1, headers=other).status_code == 404
    assert send(client, confirm_token=token, profile_id=2).status_code == 409
    newer = preview(client, "把晨禾片库存改为0")
    assert send(client, confirm_token=newer).is_success
    assert send(client, confirm_token=token).status_code == 409
    token = preview(client, "删除 #1")
    assistant._pending[token].until = 0
    assert send(client, confirm_token=token).status_code == 409
    assert meds(client)[0]["stock"] == 0


def test_read_only_and_ambiguous_name(client):
    viewer = auth(db.create_user("viewer", "viewer-for-test", role="viewer"))
    assert send(client, "查询库存", headers=viewer).is_success
    assert (
        send(client, "新增 晨光片 补剂 8片 2032-10-07", headers=viewer).status_code
        == 403
    )
    add = preview(client, "新增 晨禾片 补剂 20粒 2031-10-31")
    assert send(client, confirm_token=add).is_success
    assert send(client, "删除 晨禾片").status_code == 422
    assert send(client, "补货 #1 2粒").status_code == 422
    assert preview(client, "补货 #1 2片")


def test_schedule_expiry_and_refusal(client):
    todo = send(client, "今天还没打卡的有哪些").json()["reply"]
    assert "20:00" in todo and "08:00" not in todo
    assert "晴岚片" in send(client, "明天的安排", profile_id=2).json()["reply"]
    expiry = send(client, "哪些药快过期了").json()["reply"]
    assert "已过期" in expiry and "30天内到期" in expiry and "晨禾片" not in expiry
    assert send(client, "我头痛推荐吃什么药？").json()["action"] == "refused"
    assert send(client, "帮我推断晨禾片该吃多少").json()["action"] == "refused"
    assert send(client, "新增 晨光片 20片").status_code == 422


def test_txt_preview_does_not_auto_import(client):
    sample = Path(__file__).resolve().parents[1] / "examples" / "药箱清单.txt"
    file = ("药箱清单.txt", sample.read_bytes(), "text/plain")
    r = send(client, "分析附件", file=file).json()
    assert (
        r["action"] == "analysis" and "3 条" in r["reply"] and "confirm_token" not in r
    )
    token = preview(client, "批量入库", file=file)
    assert len(meds(client)) == 5
    assert send(client, confirm_token=token).is_success
    assert len(meds(client)) == 8


def test_structured_import_complete_plan_only(client):
    row = {
        "name": "测试片",
        "kind": "补剂",
        "stock": 0,
        "unit": "片",
        "expiry": "2032-09-30",
        "dose": 0.5,
        "times": ["17:15", "09:00"],
        "interval": 2,
        "start": "2026-12-01",
    }
    file = ("data.json", json.dumps([row]), "application/json")
    token = preview(client, "导入清单", file=file)
    assert send(client, confirm_token=token).is_success
    item = meds(client)[-1]
    assert (
        item["times"] == ["09:00", "17:15"]
        and item["dose"] == 0.5
        and item["interval"] == 2
    )
    del row["interval"]
    file = ("data.json", json.dumps([row]), "application/json")
    assert send(client, "批量入库", file=file).status_code == 422
    csv = "名称,类型,库存,单位,有效期\n新月片,补剂,4,片,2031-03-09\n"
    assert preview(client, "批量入库", file=("药品.csv", csv, "text/csv"))
    assert (
        send(client, "导入", file=("bad.csv", csv + "不全,1", "text/csv")).status_code
        == 422
    )
    assert send(client, "导入", file=("bad.txt", b"x" * 65537)).status_code == 413
    assert send(client, "导入", file=("bad.exe", b"abc")).status_code == 422


def test_batch_failure_rolls_back(client, monkeypatch):
    file = ("data.txt", "测试甲 补剂 1片 2030-01-01\n测试乙 补剂 2片 2031-01-01")
    token = preview(client, "批量入库", file=file)

    def reject_second(conn, uid, item):
        if item.name == "测试乙":
            raise HTTPException(409, "模拟第二条写入失败")
        medicine.insert_medicine(conn, uid, item)

    monkeypatch.setattr(assistant, "insert_medicine", reject_second)
    assert send(client, confirm_token=token).status_code == 409
    assert len(meds(client)) == 5


def test_offline_or_unsafe_output_falls_back(client, monkeypatch):
    def unavailable(url, **kwargs):
        assert url.startswith("http://127.0.0.1:")
        assert kwargs["trust_env"] is False
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(assistant, "OLLAMA_URL", "http://127.0.0.1:11434")
    monkeypatch.setattr(httpx, "post", unavailable)
    monkeypatch.setattr(httpx, "get", unavailable)
    assert not client.get("/api/models").json()["ollama"]["available"]
    assert send(client, "库存", provider="auto").json()["provider"] == "rules"

    def invalid_output(url, **kwargs):
        return httpx.Response(
            200,
            json={"message": {"content": '{"topic":"delete"}'}},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx, "post", invalid_output)
    answer = send(client, "库存", provider="ollama").json()
    assert answer["provider"] == "rules" and "confirm_token" not in answer
    assert len(meds(client)) == 5


def test_admin_cloud_is_explicit_and_sends_no_records(client, monkeypatch):
    admin = auth(db.create_user("manager", "manager-for-test", role="admin"))
    monkeypatch.setenv("CLOUD_BASE_URL", "https://model.example/v1")
    monkeypatch.setenv("CLOUD_API_KEY", "fixture-token")
    monkeypatch.setenv("CLOUD_MODEL", "fixture-chat")
    requests = []

    def fake_cloud(url, **kwargs):
        assert url == "https://model.example/v1/chat/completions"
        assert kwargs["headers"]["Authorization"] == "Bearer fixture-token"
        requests.append(kwargs["json"])
        body = {"choices": [{"message": {"content": '{"topic":"stock"}'}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_cloud)
    assert send(client, "库存", provider="cloud").status_code == 403
    assert send(client, "库存", provider="rules", headers=admin).is_success
    assert not requests
    file = ("data.txt", "私密片 补剂 2片 2031-01-01")
    token = preview(client, "入库", provider="cloud", file=file, headers=admin)
    assert send(client, headers=admin, confirm_token=token).is_success and not requests
    answer = send(client, "盘点存量", provider="cloud", headers=admin).json()
    assert answer["provider"] == "cloud" and "私密片" in answer["reply"]
    assert len(requests) == 1 and "私密片" not in str(requests)
