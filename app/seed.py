"""Seed isolated, fictional data for local acceptance tests."""

import os
import secrets

from . import db, medicine
from .main import initialize


def run():
    initialize()
    password_file = db.path().parent / "accounts.txt"
    if password_file.exists():
        print("已有验收账号，未修改。")
        return
    rows = [("leaf", "member"), ("care", "admin"), ("guest", "viewer")]
    with db.connect() as conn:
        if conn.execute(
            "SELECT 1 FROM users WHERE username IN ('leaf','care','guest') OR role='admin'"
        ).fetchone():
            raise SystemExit("已有管理员或同名账号，未创建测试账号。")
    with open(
        password_file,
        "x",
        encoding="utf-8-sig",
        opener=lambda p, f: os.open(p, f, 0o600),
    ) as file:
        file.write("药伴 · 仅供课程验收，请单独保管。\n用户名    角色    随机密码\n")
        for name, role in rows:
            key = secrets.token_urlsafe(14)
            user = db.create_user(name, key, role)
            file.write(f"{name}    {role}    {key}\n")
            file.flush()
            medicine.seed(user["id"])
    print("请在数据库同目录的 accounts.txt 查看验收账号。")


if __name__ == "__main__":
    run()
