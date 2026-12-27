"""药伴本机启动器。只有显式传入 --public 才建立临时转发。"""

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import webbrowser
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
HOST, PORT = "127.0.0.1", 8146
LOCAL = f"http://{HOST}:{PORT}"
OLLAMA = f"http://{HOST}:11434"
ADDRESS = ROOT / "data" / "public_url.txt"
HTTPS = re.compile(r"https://[a-zA-Z0-9-]+(?:\.app)?\.lhr\.life(?![a-zA-Z0-9_.@:-])")


def get_local(port, path):
    """直接访问回环地址，不跟随重定向或读取系统代理。"""
    conn = HTTPConnection(HOST, port, timeout=2)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status == 200:
            obj = json.loads(response.read(4096))
            if isinstance(obj, dict):
                return obj
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        conn.close()
    return {}


def ready():
    status = get_local(PORT, "/api/health")
    return (
        status.get("service") == "yaoban"
        and status.get("status") == "ok"
        and status.get("database") == "ok"
    )


@contextmanager
def process(*args, **options):
    child = subprocess.Popen(args, cwd=ROOT, **options)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def local_model(stack):
    if os.getenv("OLLAMA_URL", OLLAMA).rstrip("/") != OLLAMA:
        print("已配置其他模型地址，跳过默认 Ollama 启动。")
        return
    if get_local(11434, "/api/version").get("version"):
        print("复用已运行的 Ollama。")
        return
    # 直接管理可执行文件，避免批处理结束后遗留后台服务。
    portable = os.getenv("YAOBAN_OLLAMA_HOME")
    home = (
        Path(portable).resolve() if portable else ROOT.parent.parent / ".todo_run_1227"
    )
    binary = home / "ollama" / "ollama.exe"
    env = dict(os.environ, OLLAMA_HOST=f"{HOST}:11434", OLLAMA_NO_CLOUD="1")
    if binary.is_file() and (home / "models").is_dir():
        profile = binary.parent / "local-profile"
        profile.mkdir(exist_ok=True)
        env.update(
            OLLAMA_MODELS=str(home / "models"),
            OLLAMA_CONTEXT_LENGTH="4096",
            OLLAMA_NUM_PARALLEL="1",
            OLLAMA_MAX_LOADED_MODELS="1",
            HOME=str(profile),
            USERPROFILE=str(profile),
        )
    elif not (binary := shutil.which("ollama")):
        print("未找到 Ollama。仍可使用本地规则。")
        return
    server = stack.enter_context(process(str(binary), "serve", env=env))
    for _ in range(20):
        if server.poll() is not None:
            break
        if get_local(11434, "/api/version").get("version"):
            print("本地模型服务已启动。")
            return
        time.sleep(0.5)
    print("Ollama 尚未就绪。可先使用本地规则。")


def application(stack):
    if ready():
        print("复用现有药伴服务。")
        return None
    subprocess.run([sys.executable, "-m", "app.seed"], cwd=ROOT, check=True)
    web = stack.enter_context(
        process(
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            HOST,
            "--port",
            str(PORT),
            "--no-proxy-headers",
            "--no-access-log",
            "--limit-concurrency",
            "48",
        )
    )
    for _ in range(60):
        if web.poll() is not None:
            break
        if ready():
            return web
        time.sleep(0.25)
    raise SystemExit("药伴启动失败。请检查依赖、数据库及本机 8146 端口。")


@contextmanager
def public_state():
    """同一项目仅有一个地址发布者，避免重启时互相覆盖。"""
    ADDRESS.parent.mkdir(exist_ok=True)
    with ADDRESS.with_suffix(".lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit(
                "公网演示已在运行。请使用“打开最新公网地址.cmd”。"
            ) from None
        ADDRESS.unlink(missing_ok=True)
        try:
            yield
        finally:
            ADDRESS.unlink(missing_ok=True)


def read_addresses(output, updates):
    with output:
        for line in output:
            match = HTTPS.search(line)
            if match:
                updates.put(match.group())
            elif any(
                w in line.lower() for w in ("failed", "denied", "error", "timed out")
            ):
                print(line.strip(), flush=True)


def check_app(web):
    if (web is not None and web.poll() is not None) or not ready():
        raise SystemExit("药伴服务或数据库未就绪，已停止本次演示。")


def forward(ssh, web):
    # 忽略用户的 SSH 配置、密钥和代理，仅转发已通过检查的应用端口。
    cmd = [
        ssh,
        "-F",
        "none",
        "-T",
        "-a",
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentityAgent=none",
        "-o",
        "IdentityFile=none",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "UserKnownHostsFile=data/ssh_known_hosts",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=25",
        "-o",
        "ServerAliveCountMax=2",
        "-o",
        "ConnectTimeout=15",
        "-R",
        f"80:{HOST}:{PORT}",
        "nokey@localhost.run",
    ]
    while True:
        check_app(web)
        print("正在建立药伴临时 HTTPS 入口……", flush=True)
        with process(
            *cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        ) as tunnel:
            changes = SimpleQueue()
            Thread(
                target=read_addresses, args=(tunnel.stdout, changes), daemon=True
            ).start()
            last = None
            deadline = time.monotonic() + 45
            while tunnel.poll() is None:
                check_app(web)
                try:
                    fresh = changes.get(timeout=3)
                except Empty:
                    if not last and time.monotonic() > deadline:
                        break
                    continue
                if fresh != last:
                    temp = ADDRESS.with_suffix(".tmp")
                    temp.write_text(fresh + "\n", encoding="utf-8")
                    temp.replace(ADDRESS)
                    last = fresh
                    print("药伴临时公网地址", fresh, flush=True)
        ADDRESS.unlink(missing_ok=True)
        print("临时连接不可用，5 秒后重连。按 Ctrl+C 停止。", flush=True)
        time.sleep(5)


def open_public():
    try:
        url = ADDRESS.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        url = ""
    if not HTTPS.fullmatch(url) or not ready():
        raise SystemExit(
            "没有可用的公网入口。请先运行“启动公网演示.cmd”并等待地址出现。"
        )
    print(url)
    webbrowser.open(url)


def main():
    parser = argparse.ArgumentParser(description="药伴 · 家庭用药记录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--public", action="store_true", help="建立临时 HTTPS 入口")
    mode.add_argument("--open-public", action="store_true", help="打开已生成的公网地址")
    parser.add_argument("--open", action="store_true", help="打开本机主页")
    parser.add_argument("--no-ollama", action="store_true", help="跳过本地模型启动")
    args = parser.parse_args()
    if args.open_public:
        return open_public()

    try:
        from dotenv import load_dotenv
    except ImportError:
        raise SystemExit("请先执行 python -m pip install -r requirements.txt") from None
    load_dotenv(ROOT / ".env")
    ssh = shutil.which("ssh") if args.public else None
    if args.public and not ssh:
        raise SystemExit("公网演示需要 OpenSSH 客户端。请安装后再试。")

    with ExitStack() as stack:
        if ssh:
            stack.enter_context(public_state())
        web = application(stack)
        print("药伴本机入口", LOCAL, flush=True)
        print("保留本窗口，按 Ctrl+C 结束本次启动的服务。", flush=True)
        if args.open:
            webbrowser.open(LOCAL)
        if not args.no_ollama:
            try:
                local_model(stack)
            except OSError as exc:
                print("Ollama 启动失败，可使用本地规则。", exc)
        if ssh:
            forward(ssh, web)
        while True:
            time.sleep(4)
            check_app(web)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        main()
    except KeyboardInterrupt:
        print("\n本次启动的服务已停止。")
    except subprocess.CalledProcessError as exc:
        raise SystemExit("演示数据初始化失败。请检查上方提示。") from exc
    except OSError as exc:
        raise SystemExit(f"启动器运行失败，{exc}") from exc
