"""只读问题可以交给模型分类。记录、附件及变更执行始终留在应用端。"""

import csv
import io
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import ValidationError

from .db import connect, current, writer
from .medicine import (
    BEIJING,
    Id,
    MedicineCreate,
    MedicinePatch,
    Restock,
    add_stock,
    get_state,
    insert_medicine,
    read_state,
    remove_medicine,
    update_medicine,
)

router = APIRouter(prefix="/api")
RULES = "本地规则"
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MAX_BYTES = 64 * 1024
MAX_ROWS = 50
TOPICS = ("schedule", "stock", "expiry", "overview", "help")
PROMPT = (
    "仅分类家庭药箱记录的查询。只输出 JSON 对象，键 topic。打卡、服药时间、安排→schedule，"
    "库存、余量、补货清单→stock，有效期、临期→expiry，药箱概览→overview，"
    "医疗建议、非记录查询或其他→help。"
)
HELP = (
    "我可以查服药记录、库存和有效期，也可以整理 TXT、CSV、JSON 药箱清单。\n"
    "试试“今天的服药安排”“哪些药快过期了”或“查看库存”。\n"
    "变更示例\n新增 晨光片 补剂 库存20片 有效期2030-12-31\n"
    "补货 晨光片 10片\n把晨光片的库存改为8片\n删除 晨光片\n"
    "可用 #编号 代替药品名。每次变更都需要预览后确认。"
)


def _reply(text, action="query", provider="rules", model=RULES, **extra):
    return dict(reply=text, action=action, provider=provider, model=model, **extra)


def _cloud():
    base = os.getenv("CLOUD_BASE_URL", "").rstrip("/")
    key = os.getenv("CLOUD_API_KEY", "")
    model = os.getenv("CLOUD_MODEL", "")
    if base.startswith("https://") and key and model:
        return base + "/chat/completions", key, model
    return None


def _local_url():
    # auto 不允许通过环境变量或系统代理静默转发到外部服务。
    url = urlsplit(OLLAMA_URL)
    if (
        url.scheme not in ("http", "https")
        or url.hostname not in ("localhost", "127.0.0.1", "::1")
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("Ollama 仅限本机")
    return OLLAMA_URL


@router.get("/models")
def models(user: Annotated[dict, Depends(current)]):
    try:
        r = httpx.get(_local_url() + "/api/tags", timeout=2, trust_env=False)
        r.raise_for_status()
        available = any(item["name"] == OLLAMA_MODEL for item in r.json()["models"])
    except (httpx.HTTPError, httpx.InvalidURL, KeyError, ValueError, TypeError):
        available = False
    cloud = _cloud() if user["role"] == "admin" else None
    return {
        "ollama": {"model": OLLAMA_MODEL, "available": available},
        "cloud": {"model": cloud[2] if cloud else "", "available": bool(cloud)},
        "rules": {"model": RULES, "available": True},
    }


def _classify(message, provider):
    """只信任约定的查询类别，任何模型文本都不能成为答复或写入参数。"""
    messages = [
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": message},
    ]
    data = {"messages": messages, "stream": False}
    headers = {}
    if provider == "cloud":
        config = _cloud()
        if not config:
            raise ValueError("未配置云端")
        url, key, model = config
        headers["Authorization"] = f"Bearer {key}"
        data.update(
            temperature=0, max_tokens=40, response_format={"type": "json_object"}
        )
    else:
        url, model = _local_url() + "/api/chat", OLLAMA_MODEL
        schema = {
            "type": "object",
            "properties": {"topic": {"type": "string", "enum": TOPICS}},
            "required": ["topic"],
        }
        data.update(format=schema, options={"temperature": 0, "num_predict": 32})
    r = httpx.post(
        url,
        json={**data, "model": model},
        headers=headers,
        timeout=httpx.Timeout(20, connect=2),
        trust_env=False,
    )
    r.raise_for_status()
    body = r.json()
    msg = body["choices"][0]["message"] if provider == "cloud" else body["message"]
    topic = json.loads(msg["content"])["topic"]
    if topic not in TOPICS:
        raise ValueError("未知类别")
    return topic, model


def _topic(text):
    if re.search(r"临期|到期|过期|效期|有效|保质", text):
        return "expiry"
    if re.search(r"库存|存货|剩|余量|低于|补货|补充|快用完|还够|还有多少", text):
        return "stock"
    if re.search(r"打卡|服用|服药|吃|时间|几点|安排|计划|提醒|漏服|待办|任务", text):
        return "schedule"
    if re.search(r"药箱|清单|概览|列表|查看|有哪些|详情|查询", text):
        return "overview"
    return "help"


def _number(n):
    return f"{n:.3f}".rstrip("0").rstrip(".")


def _status(med):
    return {"normal": "有效期内", "soon": "30天内到期", "expired": "已过期"}[
        med["expiry_status"]
    ]


def _query(state, topic, text):
    meds = state["medicines"]
    by_id = re.findall(r"#(\d+)", text)
    matches = [
        m
        for m in meds
        if str(m["id"]) in by_id or m["name"].removesuffix("（虚构）") in text
    ]
    if by_id and not matches:
        return "当前档案查不到这个编号。"
    if matches:
        meds = matches
        if topic == "help":
            topic = "overview"
    if topic == "help":
        return HELP
    if topic == "schedule":
        rows = state["schedule"]
        if matches:
            rows = [s for s in rows if any(s["medicine_id"] == m["id"] for m in meds)]
        if re.search("未打|还没|待办|待打|没打", text):
            rows = [s for s in rows if not s["taken"]]
        elif re.search("已打卡|已经打卡|已完成", text):
            rows = [s for s in rows if s["taken"]]
        if not rows:
            return f"{state['date']} 没有符合条件的服药安排。"
        # 直接展示档案中已有的计划，不据库存推算或生成新用量。
        lines = [f"{state['date']} 已登记的计划"]
        for item in rows:
            flag = "已打卡" if item["taken"] else "未打卡"
            alert = " · 已过期" if item["expiry_status"] == "expired" else ""
            lines.append(
                f"{item['time']}  {item['name']}  {_number(item['dose'])}{item['unit']}  {flag}{alert}"
            )
        return "\n".join(lines)
    if topic == "expiry":
        if not matches and re.search(r"已(?:经)?过期", text):
            meds = [m for m in meds if m["expiry_status"] == "expired"]
        elif not matches and re.search(r"快|即将|临期|过期|近期|30天", text):
            meds = [m for m in meds if m["expiry_status"] != "normal"]
        if not meds:
            return "没有符合条件的有效期记录。"
        return "\n".join(
            f"#{m['id']} {m['name']}  {m['expiry']} · {_status(m)}"
            for m in sorted(meds, key=lambda m: m["expiry"])
        )
    if not matches and re.search("偏低|低库存|库存低|不足|补货|快用完|不够", text):
        meds = [m for m in meds if m["low"]]
        if not meds:
            return "当前没有库存低于预警线的药品。"
    if not meds:
        return "当前档案还没有药品记录。"
    lines = []
    for m in meds:
        line = f"#{m['id']} {m['name']}  库存 {_number(m['stock'])}{m['unit']}"
        if m["low"]:
            line += " · 库存低"
        if topic == "overview":
            line += f" · {m['kind']} · {m['expiry']} {_status(m)}"
        lines.append(line)
    return "\n".join(lines)


def _answer(state, text, provider):
    topic, model, used = _topic(text), RULES, "rules"
    if provider != "rules":
        try:
            chosen, model = _classify(text, provider)
            # 明确的关键词优先，开放式问法使用模型分类。
            if topic == "help" or topic == "overview":
                topic = chosen if chosen != "help" else topic
            used = "cloud" if provider == "cloud" else "ollama"
        except (
            httpx.HTTPError,
            httpx.InvalidURL,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
        ):
            pass
    answer = _query(state, topic, text)
    return _reply(answer, "help" if answer == HELP else "query", used, model)


# 单行文本只能添加库存。计划仅接受结构化数据中的完整字段。
QTY = r"\d{1,9}(?:\.\d{1,3})?"
UNIT = r"[a-zA-Z\u4e00-\u9fff]{1,8}"
STOCK_LINE = re.compile(
    rf"(?P<name>.{{1,60}}?)\s+(?P<kind>处方药|非处方药|补剂)\s+"
    rf"(?:库存\s*)?(?P<stock>{QTY})\s*(?P<unit>{UNIT})\s+"
    r"(?:有效期\s*)?(?P<expiry>\d{4}-\d{2}-\d{2})"
)
FIELDS = {
    "名称": "name",
    "药品名称": "name",
    "类型": "kind",
    "分类": "kind",
    "库存": "stock",
    "单位": "unit",
    "有效期": "expiry",
    "每次用量": "dose",
    "提醒时间": "times",
    "间隔天数": "interval",
    "开始日期": "start",
    "低库存阈值": "threshold",
}
REQUIRED = {"name", "kind", "stock", "unit", "expiry"}
PLAN = {"dose", "times", "interval", "start"}


def _row(raw, pid):
    if isinstance(raw, str):
        match = STOCK_LINE.fullmatch(raw.strip())
        if not match:
            raise ValueError("示例：晨光片 补剂 库存20片 有效期2030-12-31")
        raw = match.groupdict()
    if not isinstance(raw, dict):
        raise TypeError("每条药品记录须为一个对象")
    data = {}
    for k, v in raw.items():
        key = FIELDS.get(k.strip(), k.strip())
        if key not in FIELDS.values() or key in data:
            raise ValueError("列名重复或不在模板中")
        v = v.strip() if isinstance(v, str) else v
        if v in ("", None, []):
            continue
        if isinstance(v, bool):
            raise TypeError("字段不能为布尔值")
        if isinstance(v, str) and key in ("stock", "dose", "threshold", "interval"):
            if not re.fullmatch(QTY, v):
                raise ValueError(f"{k} 必须为非负数字")
            if key in ("threshold", "interval") and "." in v:
                raise ValueError(f"{k} 必须为整数")
            v = float(v) if key in ("stock", "dose") else int(v)
        data[key] = v
    if not REQUIRED <= data.keys():
        raise ValueError("请填写名称、类型、库存、单位和有效期")
    if PLAN & data.keys():
        if not PLAN <= data.keys():
            raise ValueError("计划须同时提供每次用量、提醒时间、间隔天数和开始日期")
        if isinstance(data["times"], str):
            data["times"] = re.split(r"[|、，,；;\s]+", data["times"])
    try:
        return MedicineCreate(profile_id=pid, **data)
    except ValidationError as e:
        err = e.errors()[0]
        field = err["loc"][0] if err["loc"] else "记录"
        label = next((k for k, v in FIELDS.items() if v == field), field)
        raise ValueError(f"{label}无效，请检查数值、日期和时间格式") from None


def _read_file(upload, pid):
    ext = Path(upload.filename or "").suffix.lower()
    if ext not in (".txt", ".csv", ".json"):
        raise HTTPException(422, "请上传 TXT、CSV 或 JSON 药箱清单")
    raw = upload.file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "附件不能超过 64 KB")
    try:
        text = raw.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        raise HTTPException(422, "请将附件另存为 UTF-8 文本") from None
    if ext == ".json":
        try:
            rows = json.loads(text)
        except (ValueError, RecursionError):
            raise HTTPException(422, "JSON 解析失败，请上传药品对象数组") from None
        if not isinstance(rows, list):
            raise HTTPException(422, "JSON 顶层须为药品数组")
    elif ext == ".csv" or re.match(r"^(?:名称|药品名称|name)[,\t]", text):
        try:
            table = list(
                csv.reader(
                    io.StringIO(text),
                    delimiter="\t" if "\t" in text else ",",
                    strict=True,
                )
            )
        except csv.Error:
            raise HTTPException(422, "清单解析失败，请检查分隔符与引号") from None
        if not table or len(set(table[0])) != len(table[0]):
            raise HTTPException(422, "缺少表头或存在重复列")
        try:
            rows = [dict(zip(table[0], row, strict=True)) for row in table[1:] if row]
        except ValueError:
            raise HTTPException(422, "清单列数与表头不一致") from None
    else:
        rows = [line for line in text.splitlines() if line.strip()]
    if not 1 <= len(rows) <= MAX_ROWS:
        raise HTTPException(422, f"每份清单应包含 1 至 {MAX_ROWS} 条药品记录")
    items = []
    for i, row in enumerate(rows, 1):
        try:
            items.append(_row(row, pid))
        except (ValueError, TypeError) as e:
            raise HTTPException(422, f"第 {i} 条记录有误，{e}") from None
    return items


def _describe(item):
    line = (
        f"{item.name} · {item.kind} · {_number(item.stock)}{item.unit} · "
        f"有效期 {item.expiry} · 预警值 {item.threshold} 天"
    )
    if item.times:
        line += (
            f"\n  计划从 {item.start} 开始，间隔 {item.interval} 天，"
            f"{'、'.join(item.times)}，每次 {_number(item.dose)}{item.unit}"
        )
    else:
        line += " · 仅库存"
    return line


def _analysis(items):
    today = datetime.now(BEIJING).date()
    left = [(date.fromisoformat(item.expiry) - today).days for item in items]
    summary = (
        f"附件共 {len(items)} 条，已过期 {sum(n < 0 for n in left)} 条，"
        f"30 天内到期 {sum(0 <= n <= 30 for n in left)} 条。尚未入库。"
    )
    return _reply(
        "\n".join(
            [summary, *map(_describe, items), "如需入库，请附上清单并输入“批量入库”。"]
        ),
        "analysis",
    )


@dataclass
class Pending:
    owner: int
    profile_id: int
    until: float
    operation: str
    items: list[MedicineCreate]
    target: dict | None
    amount: float | None


# 单进程内存的一次性预览。令牌只用于索引，内容和用户身份不依赖客户端回传。
_pending: dict[str, Pending] = {}
_lock = Lock()


def _preview(user, state, op, *, items=None, target=None, amount=None):
    writer(user)
    pid = state["profile_id"]
    name = next(p["name"] for p in state["profiles"] if p["id"] == pid)
    if items:
        details = "\n".join(map(_describe, items))
        label = f"确认新增 {len(items)} 项"
    else:
        unit = target["unit"]
        details = f"#{target['id']} {target['name']} · 有效期 {target['expiry']} · 库存 {_number(target['stock'])}{unit}"
        label = {"restock": "确认补货", "set": "确认修改库存", "delete": "确认删除"}[op]
        if op != "delete":
            new = amount if op == "set" else target["stock"] + amount
            details += f" → {_number(new)}{unit}"
        else:
            details += " · 将从药箱移除"
    token = secrets.token_urlsafe(24)
    now = time.monotonic()
    with _lock:
        for old in [k for k, p in _pending.items() if p.until <= now]:
            _pending.pop(old)
        if len(_pending) >= 256:
            _pending.pop(next(iter(_pending)))
        _pending[token] = Pending(
            user["id"], pid, now + 300, op, items or [], target, amount
        )
    return _reply(
        f"档案「{name}」 · {label[2:]}预览\n{details}\n尚未修改，5 分钟内确认有效。",
        "preview",
        confirm_token=token,
        confirm_label=label,
    )


def _confirm(user, pid, token):
    writer(user)
    with _lock:
        action = _pending.get(token)
        if not action or action.until <= time.monotonic() or action.owner != user["id"]:
            raise HTTPException(409, "确认已失效，请重新预览")
        if pid is not None and action.profile_id != pid:
            raise HTTPException(409, "档案已切换，请重新预览")
        del _pending[token]
    uid = user["id"]
    with connect(write=True) as db:
        state = read_state(db, uid, action.profile_id)
        if action.operation == "add":
            for item in action.items:
                insert_medicine(db, uid, item)
            result = f"已新增 {len(action.items)} 条药品记录。"
        else:
            med = action.target
            mid = med["id"]
            if med not in state["medicines"]:
                raise HTTPException(409, "该记录已变动，请重新预览")
            if action.operation == "delete":
                remove_medicine(db, uid, mid)
                result = f"已从药箱移除 {med['name']}。"
            else:
                if action.operation == "restock":
                    updated = add_stock(db, uid, mid, action.amount)
                else:
                    updated = update_medicine(
                        db, uid, mid, MedicinePatch(stock=action.amount)
                    )
                result = f"已更新 {med['name']}，库存 {_number(updated['stock'])}{updated['unit']}。"
    return _reply(result, "confirmed")


def _find(state, ref):
    meds = state["medicines"]
    ident = ref.strip()
    matches = [
        m
        for m in meds
        if ident in (f"#{m['id']}", m["name"], m["name"].removesuffix("（虚构）"))
    ]
    if not matches:
        raise HTTPException(422, "当前档案未匹配到药品全名或编号，请先查看库存")
    if len(matches) > 1:
        labels = "、".join(f"#{m['id']}（{m['expiry']}）" for m in matches)
        raise HTTPException(422, f"找到多条同名记录 {labels}，请用 #编号 指定药品")
    return matches[0]


def _operation(user, state, text):
    text = re.sub(r"^(?:请|麻烦)?(?:帮我)?\s*", "", text).rstrip("。！")
    if text in ("补货清单", "补货列表", "补货提醒"):
        return _reply(_query(state, "stock", text))
    if add := re.fullmatch(r"(?:新增|添加|录入|入库)(?:药品)?\s*(.+)", text):
        try:
            item = _row(add[1], state["profile_id"])
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return _preview(user, state, "add", items=[item])
    if remove := re.fullmatch(r"(?:删除|移除)(?:药品)?\s*(.+)", text):
        return _preview(user, state, "delete", target=_find(state, remove[1]))
    patterns = (
        ("restock", r"补货\s*(.+?)\s+"),
        ("restock", r"(?:给)?(.+?)\s*补货\s*"),
        ("set", r"(?:把|将)?(.+?)\s*(?:的)?库存\s*(?:改为|改成|调整为|设为|设置为)\s*"),
        ("set", r"(?:修改库存|设置库存)\s*(.+?)\s+"),
    )
    for op, prefix in patterns:
        match = re.fullmatch(prefix + rf"({QTY})\s*({UNIT})?", text)
        if not match:
            continue
        ref, qty, unit = match.groups()
        med = _find(state, ref)
        if unit and unit != med["unit"]:
            raise HTTPException(422, f"该药品的库存单位为 {med['unit']}，请核对单位")
        amount = float(qty)
        try:
            if op == "restock":
                Restock(amount=amount)
            total = med["stock"] + amount if op == "restock" else amount
            MedicinePatch(stock=round(total, 3))
        except ValidationError:
            raise HTTPException(422, "数量超出允许范围，补货量须大于零") from None
        return _preview(user, state, op, target=med, amount=amount)
    if re.search(
        r"^(?:补货|删除|移除|新增|添加|录入|导入|修改|设置|调整|入库)|库存(?:改|设|调)",
        text,
    ):
        return _reply(HELP, "help")
    return None


@router.post("/chat")
def chat(
    user: Annotated[dict, Depends(current)],
    message: Annotated[str, Form(max_length=600)] = "",
    provider: Annotated[Literal["auto", "ollama", "cloud", "rules"], Form()] = "auto",
    profile_id: Annotated[Id | None, Form()] = None,
    file: Annotated[UploadFile | None, File()] = None,
    confirm_token: Annotated[str | None, Form(max_length=128)] = None,
):
    if provider == "cloud" and user["role"] != "admin":
        raise HTTPException(403, "仅管理员可主动选择云端模型")
    if confirm_token:
        if file or message.strip() not in ("", "确认"):
            raise HTTPException(422, "请单独确认，勿附带其他内容")
        return _confirm(user, profile_id, confirm_token)
    text = message.strip()
    if not text and not file:
        return _reply(HELP, "help")
    if re.search(
        r"建议|推荐|能否|能不能|可以吃|可以服|该吃|该服|怎么吃|如何吃|如何服|怎么服|吃多少|"
        r"能吃|吃什么|吃哪|吃啥|适合|用什么药|能一起|可不可以|一天几次|一次几|用法用量|"
        r"吃几[次片粒颗]|服多少|相互作用|副作用|禁忌|诊断|治疗|不舒服|症状|过敏|"
        r"加量|减量|停药|换药|补服|加药|推断|推算|用药方案|开药|要不要|怎么办",
        text,
    ):
        return _reply(
            "我只能整理已登记的记录，无法判断用药、剂量或频次。请向医生或药师咨询。",
            "refused",
        )
    day = None
    if not file and re.search("明天|昨天", text):
        delta = 1 if "明天" in text else -1
        day = (datetime.now(BEIJING).date() + timedelta(days=delta)).isoformat()
    state = get_state(user["id"], profile_id, day)
    if file:
        items = _read_file(file, state["profile_id"])
        if re.fullmatch(
            r"(?:请)?(?:帮我)?(?:将|把)?(?:这份)?(?:附件|清单)?(?:批量)?(?:入库|导入|录入|添加|新增)(?:药品|附件|清单)?[。！]?",
            re.sub(r"\s+", "", text),
        ):
            return _preview(user, state, "add", items=items)
        return _analysis(items)
    return _operation(user, state, text) or _answer(state, text, provider)
