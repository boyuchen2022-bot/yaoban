# 药伴 · 家庭用药记录

家庭成员分档，管理个人药箱、服用计划、打卡、补货及有效期。课程演示使用虚构记录。

## 本机运行

需要 Python 3.11。在仓库根目录运行下列命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8146
```

[服务检查](http://127.0.0.1:8146/api/health) · [接口文档](http://127.0.0.1:8146/docs)

应用入口位于 `app/main.py`，FastAPI 提供 JSON 接口，Uvicorn 运行应用。测试使用独立的 SQLite 数据库。

## 账号与数据库

首次运行自动建表，数据默认保存在 data/yaoban.sqlite3。密码使用 Argon2 存储。普通成员只能管理自己的家庭记录，只读用户禁止写入。管理员在账号列表修改角色后，目标账号须重新登录。

## 家庭药箱和记录助手

python -m app.seed 为开发环境生成虚构样例和三种测试账号。可按档案管理药品和服用计划，用 JSON 备份或恢复。助手通过 /api/chat 在本机整理记录，可选本地 Ollama，附件样例在 examples/ 目录。
