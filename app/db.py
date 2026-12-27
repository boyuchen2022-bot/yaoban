"""Transactional SQLite connections and per-request authorization."""

import hashlib
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
router = APIRouter(prefix="/api")
bearer = HTTPBearer(auto_error=False)
hasher = PasswordHasher(time_cost=2, memory_cost=32768, parallelism=2)
DUMMY = hasher.hash(secrets.token_urlsafe(20))


def path():
    return ROOT / os.getenv("YAOBAN_DB", "data/yaoban.sqlite3")


@contextmanager
def connect(write=False):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=8, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize():
    with connect(write=True) as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE COLLATE NOCASE,
          password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('viewer','member','admin')));
        CREATE TABLE IF NOT EXISTS sessions(
          digest TEXT PRIMARY KEY, uid INTEGER REFERENCES users(id) ON DELETE CASCADE,
          expiry INTEGER NOT NULL);
        """)


def create_user(username, password, role="member"):
    username = username.strip()
    if not re.fullmatch(r"[\w.-]{3,32}", username) or not 8 <= len(password) <= 128:
        raise HTTPException(
            422, "用户名需 3–32 个字母、数字、汉字或 _.-，密码需 8–128 位"
        )
    hashed = hasher.hash(password)
    try:
        with connect(write=True) as conn:
            uid = conn.execute(
                "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                (username, hashed, role),
            ).lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(409, "用户名已被使用") from None
    return {"id": uid, "username": username, "role": role}


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue(user):
    token = secrets.token_urlsafe(32)
    with connect(write=True) as db:
        db.execute("DELETE FROM sessions WHERE expiry<=?", (int(time.time()),))
        db.execute(
            "INSERT INTO sessions VALUES(?,?,?)",
            (digest(token), user["id"], int(time.time()) + 43200),
        )
    return {"user": user, "token": token}


@router.post("/auth/register", status_code=201)
def register(payload: Credentials):
    return issue(create_user(payload.username, payload.password))


@router.post("/auth/login")
def login(payload: Credentials):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username=?", (payload.username.strip(),)
        ).fetchone()
    try:
        hasher.verify(row["password_hash"] if row else DUMMY, payload.password)
    except VerificationError:
        raise HTTPException(401, "用户名或密码不正确") from None
    if not row:
        raise HTTPException(401, "用户名或密码不正确")
    return issue({k: row[k] for k in ("id", "username", "role")})


def current(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if not auth:
        raise HTTPException(401, "请先登录")
    with connect() as db:
        row = db.execute(
            """SELECT u.id,u.username,u.role FROM users u
            JOIN sessions s ON u.id=s.uid WHERE digest=? AND expiry>?""",
            (digest(auth.credentials), int(time.time())),
        ).fetchone()
    if not row:
        raise HTTPException(401, "登录已失效，请重新登录")
    return dict(row)


def writer(user: Annotated[dict, Depends(current)]):
    if user["role"] == "viewer":
        raise HTTPException(403, "只读账号无法修改记录")
    return user


def admin(user: Annotated[dict, Depends(current)]):
    if user["role"] != "admin":
        raise HTTPException(403, "仅管理员可操作")
    return user


@router.get("/auth/me")
def me(user: Annotated[dict, Depends(current)]):
    return user


@router.post("/auth/logout")
def logout(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if auth:
        with connect(write=True) as db:
            db.execute(
                "DELETE FROM sessions WHERE digest=?", (digest(auth.credentials),)
            )
    return {"ok": True}


@router.get("/admin/users")
def members(user: Annotated[dict, Depends(admin)]):
    with connect() as db:
        return [
            dict(r)
            for r in db.execute(
                "SELECT id,username,role FROM users WHERE username <> '[样例]' ORDER BY id"
            )
        ]


class Access(BaseModel):
    role: Literal["admin", "member", "viewer"]


@router.patch("/admin/users/{uid}")
def update_role(uid: int, payload: Access, user: Annotated[dict, Depends(admin)]):
    if uid == user["id"]:
        raise HTTPException(409, "不能更改自己的角色")
    with connect(write=True) as db:
        if (
            db.execute(
                "UPDATE users SET role=? WHERE id=? AND username <> '[样例]'",
                (payload.role, uid),
            ).rowcount
            != 1
        ):
            raise HTTPException(404, "账号不存在")
        db.execute("DELETE FROM sessions WHERE uid=?", (uid,))
    return {"ok": True}
