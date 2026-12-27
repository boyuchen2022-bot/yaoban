# 药伴部署与演示

本项目以 Python 3.11、FastAPI 和 SQLite 运行。课堂验收请使用虚构记录。公网入口经第三方转发，能访问应用页面及接口，请勿录入真实姓名、病历、处方或其他敏感信息。

## 首次准备

在含 `requirements.txt` 的仓库根目录打开 PowerShell，创建虚拟环境并安装运行依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Windows 启动脚本优先使用本目录的 `.venv`，找不到时调用系统的 `python`。如需测试，把安装命令中的文件换成 `requirements-dev.txt`，然后执行 `.\.venv\Scripts\python.exe -m pytest -q`。

## 选择入口

| Windows 操作 | 等效命令（使用已安装依赖的 Python） | 效果 |
| --- | --- | --- |
| 双击“启动本地版.cmd” | `python tools/run.py --open` | 启动应用并打开[本机主页](http://127.0.0.1:8146/) |
| 双击“启动公网演示.cmd” | `python tools/run.py --public` | 按需启动本机应用，经 SSH 申请临时 HTTPS 地址 |
| 双击“打开最新公网地址.cmd” | `python tools/run.py --open-public` | 读取 `data/public_url.txt`，在默认浏览器打开当前地址 |

保留启动窗口。按 **Ctrl+C** 停止该窗口管理的进程。启动前已在运行的药伴或 Ollama 会继续运行。如分别开了本地、公网窗口，先停止公网窗口，再停止本地窗口。

## 启动顺序与数据

启动器先访问[健康检查](http://127.0.0.1:8146/api/health)，确认服务名为 `yaoban`，状态和数据库均为 `ok`。已有健康实例时直接复用。否则依次执行以下命令，手动运行时也可使用。

```powershell
python -m app.seed
python -m uvicorn app.main:app --host 127.0.0.1 --port 8146 --no-proxy-headers --no-access-log --limit-concurrency 48
```

首次初始化会写入虚构样例，生成成员、管理员和只读验收账号。随机密码保存在数据库同目录的 `accounts.txt`。再次启动保留已有数据和密码。默认数据库为 `data/yaoban.sqlite3`。请单独保管验收凭据，不要将 `data/`、`.env`、密码或数据库文件放入公开仓库。

如需全新的演示数据，可在启动前设置 `$env:YAOBAN_DB = "data/session2/yaoban.sqlite3"`，每套数据库使用独立目录。先停止已运行的药伴，避免复用旧实例。备份时先停服，再复制数据库文件。

## 模型与配置

默认设置可直接运行。需要调整时，复制 `.env.example` 为 `.env` 并编辑，已有系统环境变量优先。

| 配置项 | 默认值与用途 |
| --- | --- |
| `YAOBAN_DB` | `data/yaoban.sqlite3`，相对路径从仓库根目录计算 |
| `OLLAMA_URL` | `http://127.0.0.1:11434`，仅支持本机地址 |
| `OLLAMA_MODEL` | `qwen2.5:1.5b`，与本机已安装模型名称一致 |
| `YAOBAN_OLLAMA_HOME` | 可选，便携版根目录，含 `ollama/ollama.exe` 及 `models/` |
| `CLOUD_BASE_URL`、`CLOUD_API_KEY`、`CLOUD_MODEL` | 默认留空。管理员可配置兼容服务的 HTTPS 基址、密钥和模型名。选择云端分类会发送查询文本 |

默认地址已有 Ollama 时直接复用。否则启动器尝试启动便携版或系统的 `ollama serve`，仅监听回环地址。启动器不会自动下载模型。使用系统 Ollama 时可执行 `ollama list` 检查已有模型，需要时执行 `ollama pull qwen2.5:1.5b`。模型不可用时可继续使用本地规则。命令行加 `--no-ollama` 可跳过自动启动模型。

## 公网演示与排查

1. 确认已安装 OpenSSH 客户端，可执行 `ssh -V` 检查。演示网络需要允许到 `localhost.run` 的 SSH 出站连接。
2. 启动公网演示，等待终端显示临时 HTTPS 地址。转发目标只有 `127.0.0.1:8146`。数据库、验收凭据和 Ollama 端口均不作为转发目标。
3. 在另一台设备打开终端显示的地址，检查首页和 `/api/health`。地址会随连接变化，请以当前窗口或 `data/public_url.txt` 为准。
4. 隧道断开后，启动器清除旧地址，间隔 5 秒重试。正常退出后清除地址。电脑休眠、关机或网络中断都会影响访问，连接恢复后请重新查看地址。

提示端口冲突时，用 `Get-NetTCPConnection -LocalPort 8146` 查看占用情况。提示公网演示已在运行时，直接使用“打开最新公网地址.cmd”。如无法连接第三方转发服务，仍可在本机完成演示。
