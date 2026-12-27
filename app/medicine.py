"""家庭药箱。接口与助手共用业务函数，写入由外层事务统一提交。"""

import json
from datetime import date as Date
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from .db import connect, current, writer

router = APIRouter(prefix="/api", tags=["家庭药箱"])
BEIJING = timezone(timedelta(hours=8))
MAX_STOCK = 1_000_000
Writer = Annotated[dict, Depends(writer)]
Viewer = Annotated[dict, Depends(current)]


def _now():
    return datetime.now(BEIJING)


def _today():
    return _now().date().isoformat()


def _valid_date(value):
    Date.fromisoformat(value)
    return value


def _quantity(value):
    if value != round(value, 3):
        raise ValueError("数量最多保留三位小数")
    return value


def _unique_times(values):
    if len(values) != len(set(values)):
        raise ValueError("同一计划的时间不能重复")
    return sorted(values)


Id = Annotated[int, Field(gt=0, le=2**63 - 1)]
Day = Annotated[
    str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"), AfterValidator(_valid_date)
]
Clock = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
Times = Annotated[list[Clock], Field(max_length=24), AfterValidator(_unique_times)]
Quantity = Annotated[float, Field(ge=0, le=MAX_STOCK), AfterValidator(_quantity)]
Kind = Literal["处方药", "非处方药", "补剂"]
Name = Annotated[str, Field(min_length=1, max_length=60, pattern=r"^[^<>\p{C}]+$")]
Unit = Annotated[str, Field(min_length=1, max_length=12, pattern=r"^[^<>\p{C}]+$")]
Interval = Annotated[int, Field(ge=1, le=365)]
Threshold = Annotated[int, Field(ge=0, le=3650)]


class Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False
    )


class Profile(Input):
    name: Name = Field(max_length=24)


class Plan(Input):
    name: Name
    kind: Kind
    unit: Unit
    dose: Quantity = 0
    times: Times = Field(default_factory=list)
    interval: Interval = 1
    start: Day = Field(default_factory=_today)
    expiry: Day

    @model_validator(mode="after")
    def validate_dose(self):
        if self.times and self.dose <= 0:
            raise ValueError("设定服用时间后，每次用量必须大于零")
        return self


class MedicineCreate(Plan):
    profile_id: Id
    stock: Quantity = 0
    threshold: Threshold = 7


class MedicinePatch(Input):
    profile_id: Id | None = None
    name: Name | None = None
    kind: Kind | None = None
    unit: Unit | None = None
    dose: Quantity | None = None
    times: Times | None = None
    interval: Interval | None = None
    start: Day | None = None
    expiry: Day | None = None
    stock: Quantity | None = None
    threshold: Threshold | None = None

    @model_validator(mode="after")
    def has_values(self):
        if (
            not self.model_fields_set
            or None in self.model_dump(exclude_unset=True).values()
        ):
            raise ValueError("请填写要修改的字段，字段值不能为 null")
        return self


class Restock(Input):
    amount: Quantity = Field(gt=0)


class Checkin(Input):
    medicine_id: Id
    date: Day
    time: Clock
    taken: bool


def initialize():
    # 每次修改新增计划版本。服用记录引用当时的版本，用于撤销时返还原剂量。
    statements = (
        """CREATE TABLE IF NOT EXISTS profiles(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS profiles_user ON profiles(user_id)",
        """CREATE TABLE IF NOT EXISTS medicines(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
            stock REAL NOT NULL CHECK(stock >= 0),
            threshold INTEGER NOT NULL CHECK(threshold >= 0),
            archived_on TEXT)""",
        "CREATE INDEX IF NOT EXISTS medicines_profile ON medicines(profile_id)",
        """CREATE TABLE IF NOT EXISTS plans(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            medicine_id INTEGER NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
            effective TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
            dose REAL NOT NULL, unit TEXT NOT NULL, times TEXT NOT NULL,
            interval INTEGER NOT NULL, start TEXT NOT NULL, expiry TEXT NOT NULL,
            UNIQUE(id,medicine_id))""",
        "CREATE INDEX IF NOT EXISTS plans_lookup ON plans(medicine_id, effective, id)",
        """CREATE TABLE IF NOT EXISTS checkins(
            medicine_id INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL,
            plan_id INTEGER NOT NULL, PRIMARY KEY(medicine_id,date,time),
            FOREIGN KEY(plan_id,medicine_id) REFERENCES plans(id,medicine_id) ON DELETE CASCADE)""",
    )
    with connect(write=True) as db:
        for statement in statements:
            db.execute(statement)


def _profiles(db, user_id):
    rows = db.execute(
        "SELECT id,name FROM profiles WHERE user_id=? ORDER BY id", (user_id,)
    )
    profiles = [dict(row) for row in rows]
    if not profiles:
        profiles.append(_add_profile(db, user_id, "本人"))
    return profiles


def _add_profile(db, user_id, name):
    cur = db.execute("INSERT INTO profiles(user_id,name) VALUES (?,?)", (user_id, name))
    return {"id": cur.lastrowid, "name": name}


def _own_profile(db, user_id, profile_id):
    if not db.execute(
        "SELECT 1 FROM profiles WHERE id=? AND user_id=?", (profile_id, user_id)
    ).fetchone():
        raise HTTPException(404, "找不到该档案")


@router.post("/profiles")
def add_profile(payload: Profile, user: Writer):
    with connect(write=True) as db:
        _profiles(db, user["id"])
        return _add_profile(db, user["id"], payload.name)


@router.patch("/profiles/{profile_id}")
def edit_profile(profile_id: Id, payload: Profile, user: Writer):
    with connect(write=True) as db:
        _own_profile(db, user["id"], profile_id)
        db.execute("UPDATE profiles SET name=? WHERE id=?", (payload.name, profile_id))
        return {"id": profile_id, "name": payload.name}


@router.delete("/profiles/{profile_id}")
def delete_profile(profile_id: Id, user: Writer):
    with connect(write=True) as db:
        _own_profile(db, user["id"], profile_id)
        if len(_profiles(db, user["id"])) == 1:
            raise HTTPException(409, "至少保留一个家庭档案")
        db.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
        return {"ok": True}


def _own_medicine(db, user_id, medicine_id, *, include_archived=False):
    row = db.execute(
        """SELECT m.* FROM medicines m JOIN profiles p ON p.id=m.profile_id
           WHERE m.id=? AND p.user_id=?""",
        (medicine_id, user_id),
    ).fetchone()
    if row is None or (row["archived_on"] and not include_archived):
        raise HTTPException(404, "找不到该药品")
    return dict(row)


def _save_plan(db, medicine_id, effective, plan):
    return db.execute(
        """INSERT INTO plans(medicine_id,effective,name,kind,dose,unit,times,interval,start,expiry)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            medicine_id,
            effective,
            plan.name,
            plan.kind,
            plan.dose,
            plan.unit,
            json.dumps(plan.times),
            plan.interval,
            plan.start,
            plan.expiry,
        ),
    ).lastrowid


def _decode(row):
    return {**row, "times": json.loads(row["times"])}


def _version(db, medicine_id, day):
    row = db.execute(
        """SELECT * FROM plans WHERE medicine_id=? AND effective<=?
           ORDER BY effective DESC,id DESC LIMIT 1""",
        (medicine_id, day),
    ).fetchone()
    return _decode(row) if row else None


def _expiry_status(expiry, today):
    days = (Date.fromisoformat(expiry) - today).days
    return "expired" if days < 0 else "soon" if days <= 30 else "normal"


def _item(med, plan, today):
    # 折算成千分之一计量单位后再比较，避免小数误差漏报恰好达到阈值的库存。
    stock = round(med["stock"] * 1000)
    dose = round(plan["dose"] * 1000)
    demand = dose * len(plan["times"])
    supply = stock * plan["interval"]
    return {
        **{field: plan[field] for field in Plan.model_fields},
        "id": med["id"],
        "profile_id": med["profile_id"],
        "stock": med["stock"],
        "threshold": med["threshold"],
        "days_left": round(supply / demand, 1) if demand else None,
        "low": supply <= med["threshold"] * demand or (bool(demand) and stock < dose),
        "expiry_status": _expiry_status(plan["expiry"], today),
    }


def insert_medicine(db, user_id, payload: MedicineCreate):
    _own_profile(db, user_id, payload.profile_id)
    medicine_id = db.execute(
        "INSERT INTO medicines(profile_id,stock,threshold) VALUES (?,?,?)",
        (payload.profile_id, payload.stock, payload.threshold),
    ).lastrowid
    # 初次录入允许填写早于今天的开始日期，之后的编辑只影响当天及以后。
    _save_plan(db, medicine_id, Date.min.isoformat(), payload)
    fields = payload.model_dump()
    return _item({"id": medicine_id, **fields}, fields, _now().date())


def update_medicine(db, user_id, medicine_id, payload: MedicinePatch):
    med = _own_medicine(db, user_id, medicine_id)
    day = _now().date()
    previous = _version(db, medicine_id, day.isoformat())
    fields = {field: previous[field] for field in Plan.model_fields}
    before = {
        **fields,
        "profile_id": med["profile_id"],
        "stock": med["stock"],
        "threshold": med["threshold"],
    }
    try:
        new = MedicineCreate(**{**before, **payload.model_dump(exclude_unset=True)})
    except ValidationError as exc:
        raise HTTPException(422, "修改后的用量或计划无效") from exc
    if new.profile_id != med["profile_id"]:
        raise HTTPException(409, "不能跨档案移动药品")
    if (
        new.unit != previous["unit"]
        and db.execute(
            "SELECT 1 FROM checkins WHERE medicine_id=? LIMIT 1",
            (medicine_id,),
        ).fetchone()
    ):
        raise HTTPException(409, "已有服用记录，变更计量单位请新建药品")
    if new.model_dump(include=set(Plan.model_fields)) != fields:
        _save_plan(db, medicine_id, day.isoformat(), new)
    db.execute(
        "UPDATE medicines SET stock=?,threshold=? WHERE id=?",
        (new.stock, new.threshold, medicine_id),
    )
    fields = new.model_dump()
    return _item({"id": medicine_id, **fields}, fields, day)


def remove_medicine(db, user_id, medicine_id):
    _own_medicine(db, user_id, medicine_id)
    db.execute("UPDATE medicines SET archived_on=? WHERE id=?", (_today(), medicine_id))
    return {"ok": True}


def _set_stock(db, medicine_id, value):
    value = round(value, 3)
    if value < 0:
        raise HTTPException(409, "库存不足，请核对库存后再记录")
    if value > MAX_STOCK:
        raise HTTPException(409, "库存超出允许范围")
    db.execute("UPDATE medicines SET stock=? WHERE id=?", (value, medicine_id))
    return value


def add_stock(db, user_id, medicine_id, amount: float):
    med = _own_medicine(db, user_id, medicine_id)
    amount = Restock(amount=amount).amount
    med["stock"] = _set_stock(db, medicine_id, med["stock"] + amount)
    day = _now().date()
    return _item(med, _version(db, medicine_id, day.isoformat()), day)


@router.post("/medicines")
def add_medicine(payload: MedicineCreate, user: Writer):
    with connect(write=True) as db:
        return insert_medicine(db, user["id"], payload)


@router.patch("/medicines/{medicine_id}")
def edit_medicine(medicine_id: Id, payload: MedicinePatch, user: Writer):
    with connect(write=True) as db:
        return update_medicine(db, user["id"], medicine_id, payload)


@router.delete("/medicines/{medicine_id}")
def delete_medicine(medicine_id: Id, user: Writer):
    with connect(write=True) as db:
        return remove_medicine(db, user["id"], medicine_id)


@router.post("/medicines/{medicine_id}/restock")
def restock(medicine_id: Id, payload: Restock, user: Writer):
    with connect(write=True) as db:
        return add_stock(db, user["id"], medicine_id, payload.amount)


def _scheduled(plan, day):
    if plan is None or not plan["start"] <= day <= plan["expiry"]:
        return []
    offset = (Date.fromisoformat(day) - Date.fromisoformat(plan["start"])).days
    return plan["times"] if offset % plan["interval"] == 0 else []


def set_checkin(db, user_id, payload: Checkin):
    m, day, clock = payload.medicine_id, payload.date, payload.time
    med = _own_medicine(db, user_id, m, include_archived=True)
    record = db.execute(
        """SELECT p.dose FROM checkins c JOIN plans p ON p.id=c.plan_id
           WHERE c.medicine_id=? AND c.date=? AND c.time=?""",
        (m, day, clock),
    ).fetchone()
    if bool(record) == payload.taken:
        return {"changed": False, "taken": payload.taken, "stock": med["stock"]}

    if payload.taken:
        today = _today()
        if med["archived_on"] or day > today:
            raise HTTPException(409, "不能为已删除药品或未来日期打卡")
        plan = _version(db, m, day)
        latest = _version(db, m, today)
        if today > latest["expiry"] or (plan and today > plan["expiry"]):
            raise HTTPException(409, "药品已过期，不能新增服用记录")
        if clock not in _scheduled(plan, day):
            raise HTTPException(422, "该时间不在服用计划内")
        if latest["unit"] != plan["unit"]:
            raise HTTPException(409, "库存单位已变更，不能补录旧单位的记录")
        stock = _set_stock(db, m, med["stock"] - plan["dose"])
        db.execute("INSERT INTO checkins VALUES (?,?,?,?)", (m, day, clock, plan["id"]))
    else:
        stock = _set_stock(db, m, med["stock"] + record["dose"])
        db.execute(
            "DELETE FROM checkins WHERE medicine_id=? AND date=? AND time=?",
            (m, day, clock),
        )
    return {"changed": True, "taken": payload.taken, "stock": stock}


@router.post("/checkins")
def checkin(payload: Checkin, user: Writer):
    with connect(write=True) as db:
        return set_checkin(db, user["id"], payload)


def _summary(days):
    total = sum(row["total"] for row in days)
    taken = sum(row["taken"] for row in days)
    return {
        "days": days,
        "total": total,
        "taken": taken,
        "missed": total - taken,
        "rate": round(100 * taken / total, 1) if total else 0,
    }


def _day_slots(day, medicines, versions, recorded):
    """未打卡时按当日生效的计划生成；已打卡时用原版本覆盖相同槽位。"""
    slots = {}
    for mid, med in medicines.items():
        if med["archived_on"] and day >= med["archived_on"]:
            continue
        plan = next((p for p in reversed(versions[mid]) if p["effective"] <= day), None)
        for clock in _scheduled(plan, day):
            slots[mid, clock] = plan, False
    for mid, clock, plan in recorded.get(day, []):
        slots[mid, clock] = plan, True
    return slots


def read_state(db, user_id, profile_id=None, date=None):
    now = _now()
    today = now.date()
    selected = date if date is not None else today.isoformat()
    try:
        if Date.fromisoformat(selected).isoformat() != selected:
            raise ValueError
    except (TypeError, ValueError):
        raise HTTPException(422, "日期请使用 YYYY-MM-DD 格式") from None
    profiles = _profiles(db, user_id)
    if profile_id is None:
        profile_id = profiles[0]["id"]
    if not any(p["id"] == profile_id for p in profiles):
        raise HTTPException(404, "找不到该档案")

    meds = {
        row["id"]: dict(row)
        for row in db.execute(
            "SELECT * FROM medicines WHERE profile_id=? ORDER BY id",
            (profile_id,),
        )
    }
    versions = {mid: [] for mid in meds}
    plans = {}
    for row in db.execute(
        """SELECT p.* FROM plans p JOIN medicines m ON p.medicine_id=m.id
           WHERE m.profile_id=? ORDER BY p.id""",
        (profile_id,),
    ):
        plan = _decode(row)
        versions[plan["medicine_id"]].append(plan)
        plans[plan["id"]] = plan

    first = today - timedelta(days=29)
    recorded = {}
    for c in db.execute(
        """SELECT c.* FROM checkins c JOIN medicines m ON c.medicine_id=m.id
           WHERE m.profile_id=? AND (c.date>=? OR c.date=?)""",
        (profile_id, first.isoformat(), selected),
    ):
        recorded.setdefault(c["date"], []).append(
            (c["medicine_id"], c["time"], plans[c["plan_id"]])
        )

    schedule = []
    for (mid, clock), (plan, taken) in _day_slots(
        selected, meds, versions, recorded
    ).items():
        med = meds[mid]
        schedule.append(
            {
                "medicine_id": mid,
                "time": clock,
                "taken": taken,
                "name": plan["name"],
                "kind": plan["kind"],
                "dose": plan["dose"],
                "unit": plan["unit"],
                "stock": med["stock"],
                "expiry_status": _expiry_status(plan["expiry"], today),
                "archived": med["archived_on"] is not None,
            }
        )
    schedule.sort(key=lambda slot: (slot["time"], slot["medicine_id"]))

    # 不把今天尚未到点的任务算作漏服。已提前记录的条目仍计入已完成。
    days = []
    hhmm = now.strftime("%H:%M")
    for offset in range(30):
        day = (first + timedelta(days=offset)).isoformat()
        slots = _day_slots(day, meds, versions, recorded)
        taken = sum(done for _, done in slots.values())
        missed = sum(
            not done and (day < today.isoformat() or clock <= hhmm)
            for (_, clock), (_, done) in slots.items()
        )
        days.append(
            {"date": day, "total": taken + missed, "taken": taken, "missed": missed}
        )
    return {
        "today": today.isoformat(),
        "date": selected,
        "profile_id": profile_id,
        "profiles": profiles,
        "medicines": [
            _item(m, versions[mid][-1], today)
            for mid, m in meds.items()
            if not m["archived_on"]
        ],
        "schedule": schedule,
        "week": _summary(days[-7:]),
        "month": _summary(days),
    }


def get_state(user_id, profile_id=None, date=None):
    with connect() as db:
        if db.execute("SELECT 1 FROM profiles WHERE user_id=?", (user_id,)).fetchone():
            return read_state(db, user_id, profile_id, date)
    # 首次访问走写事务，再次读取档案，以免多标签并发创建多个“本人”。
    with connect(write=True) as db:
        return read_state(db, user_id, profile_id, date)


@router.get("/state")
def state(user: Viewer, profile_id: Id | None = None, date: Day | None = None):
    return get_state(user["id"], profile_id, date)


class SavedProfile(Profile):
    id: Id


class SavedMedicine(Input):
    id: Id
    profile_id: Id
    stock: Quantity
    threshold: Threshold
    archived_on: Day | None


class SavedPlan(Plan):
    id: Id
    medicine_id: Id
    effective: Day
    # 文件必须带齐所有字段，避免缺失的历史值被替换为今天的默认值。
    dose: Quantity
    times: Times
    interval: Interval
    start: Day


class SavedCheckin(Input):
    medicine_id: Id
    plan_id: Id
    date: Day
    time: Clock


class Backup(Input):
    format: Literal["yaoban-v1"]
    profiles: list[SavedProfile] = Field(min_length=1)
    medicines: list[SavedMedicine]
    plans: list[SavedPlan]
    checkins: list[SavedCheckin]

    @model_validator(mode="after")
    def verify_references(self):
        today = _today()
        for rows in (self.profiles, self.medicines, self.plans):
            if len(rows) != len({row.id for row in rows}):
                raise ValueError("备份中有重复编号")
        owners = {p.id for p in self.profiles}
        medicines = {m.id: m for m in self.medicines}
        if any(
            m.profile_id not in owners or (m.archived_on and m.archived_on > today)
            for m in self.medicines
        ):
            raise ValueError("档案关联或归档日期无效")
        latest = {}
        end = {}
        for p in self.plans:
            if p.medicine_id not in medicines:
                raise ValueError("找不到计划所属药品")
            prior = latest.get(p.medicine_id)
            last = medicines[p.medicine_id].archived_on or today
            if prior:
                if (
                    not prior.effective <= p.effective <= last
                    or p.effective == Date.min.isoformat()
                ):
                    raise ValueError("计划版本顺序错误")
                # 修改当天，旧版本可能已有打卡记录。
                end[prior.id] = p.effective
            elif p.effective != Date.min.isoformat():
                raise ValueError("缺少初始计划")
            latest[p.medicine_id] = p
            end[p.id] = last
        if medicines.keys() != latest.keys():
            raise ValueError("有药品缺少计划版本")
        plans = {p.id: p.model_dump() for p in self.plans}
        seen = set()
        for c in self.checkins:
            key = c.medicine_id, c.date, c.time
            plan = plans.get(c.plan_id)
            if (
                key in seen
                or not plan
                or plan["medicine_id"] != c.medicine_id
                or not plan["effective"] <= c.date <= end[c.plan_id]
                or plan["unit"] != latest[c.medicine_id].unit
                or c.time not in _scheduled(plan, c.date)
            ):
                raise ValueError("服用记录重复或无法对应计划")
            seen.add(key)
        return self


def _compact_ids(rows):
    # 导出的编号只在文件内有效。重复恢复后再导出，文件内容也保持一致。
    mapping = {}
    for index, row in enumerate(rows, 1):
        mapping[row["id"]] = index
        row["id"] = index
    return mapping


@router.get("/backup")
def backup(user: Viewer):
    uid = user["id"]
    with connect(write=True) as db:
        profiles = _profiles(db, uid)
        medicines = [
            dict(row)
            for row in db.execute(
                """SELECT m.* FROM medicines m JOIN profiles f ON f.id=m.profile_id
               WHERE f.user_id=? ORDER BY m.id""",
                (uid,),
            )
        ]
        plans = [
            _decode(row)
            for row in db.execute(
                """SELECT p.* FROM plans p JOIN medicines m ON m.id=p.medicine_id
               JOIN profiles f ON f.id=m.profile_id WHERE f.user_id=? ORDER BY p.id""",
                (uid,),
            )
        ]
        records = [
            dict(row)
            for row in db.execute(
                """SELECT c.* FROM checkins c JOIN medicines m ON m.id=c.medicine_id
               JOIN profiles f ON f.id=m.profile_id WHERE f.user_id=?
               ORDER BY c.medicine_id,c.date,c.time""",
                (uid,),
            )
        ]
    fids = _compact_ids(profiles)
    mids = _compact_ids(medicines)
    pids = _compact_ids(plans)
    for m in medicines:
        m["profile_id"] = fids[m["profile_id"]]
    for p in plans:
        p["medicine_id"] = mids[p["medicine_id"]]
    for c in records:
        c["medicine_id"] = mids[c["medicine_id"]]
        c["plan_id"] = pids[c["plan_id"]]
    return {
        "format": "yaoban-v1",
        "profiles": profiles,
        "medicines": medicines,
        "plans": plans,
        "checkins": records,
    }


@router.post("/restore")
def restore(payload: Backup, user: Writer):
    # 校验在提交给函数前已完成。清除旧档案与分配新编号均位于同一事务。
    uid = user["id"]
    with connect(write=True) as db:
        db.execute("DELETE FROM profiles WHERE user_id=?", (uid,))
        fids = {f.id: _add_profile(db, uid, f.name)["id"] for f in payload.profiles}
        mids = {}
        for m in payload.medicines:
            mids[m.id] = db.execute(
                "INSERT INTO medicines(profile_id,stock,threshold,archived_on) VALUES (?,?,?,?)",
                (fids[m.profile_id], m.stock, m.threshold, m.archived_on),
            ).lastrowid
        pids = {
            p.id: _save_plan(db, mids[p.medicine_id], p.effective, p)
            for p in payload.plans
        }
        db.executemany(
            "INSERT INTO checkins VALUES (?,?,?,?)",
            (
                (mids[c.medicine_id], c.date, c.time, pids[c.plan_id])
                for c in payload.checkins
            ),
        )
    return {
        "ok": True,
        "profiles": len(fids),
        "medicines": len(mids),
        "checkins": len(payload.checkins),
        "profile_id": next(iter(fids.values())),
    }


def seed(user_id):
    """空账号一次性填充演示数据。药名、计划、库存与历史记录均为虚构。"""
    examples = (
        (
            "本人",
            [
                ("晨禾片", "处方药", 1, "片", ["08:00", "20:00"], 1, 8, 95),
                ("青柠胶囊", "补剂", 1, "粒", ["09:30"], 1, 24, 16),
                ("晴川口服液", "非处方药", 5, "毫升", ["12:30"], 1, 90, 127),
                ("暮云颗粒", "非处方药", 1, "袋", ["18:30"], 2, 12, 250),
                ("月舟滴剂", "补剂", 0, "滴", [], 1, 20, -3),
            ],
        ),
        (
            "妈妈",
            [
                ("晴岚片", "处方药", 0.5, "片", ["07:30", "19:30"], 1, 26, 18),
                ("橙光软胶囊", "补剂", 1, "粒", ["13:00"], 1, 5, 150),
            ],
        ),
        (
            "爸爸",
            [
                ("松涛片", "处方药", 1, "片", ["08:30"], 1, 20, 80),
                ("秋叶颗粒", "非处方药", 1, "袋", ["12:00", "19:00"], 2, 7, 60),
            ],
        ),
    )
    today = _now().date()
    with connect(write=True) as db:
        if db.execute("SELECT 1 FROM profiles WHERE user_id=?", (user_id,)).fetchone():
            return
        for index, (name, samples) in enumerate(examples):
            pid = _add_profile(db, user_id, name)["id"]
            for i, (
                label,
                kind,
                dose,
                unit,
                times,
                interval,
                stock,
                expiry,
            ) in enumerate(samples):
                medicine = insert_medicine(
                    db,
                    user_id,
                    MedicineCreate(
                        profile_id=pid,
                        name=label + "（虚构）",
                        kind=kind,
                        dose=dose,
                        unit=unit,
                        times=times,
                        interval=interval,
                        stock=stock,
                        threshold=7,
                        start=(today - timedelta(days=36)).isoformat(),
                        expiry=(today + timedelta(days=expiry)).isoformat(),
                    ),
                )
                mid = medicine["id"]
                plan = _version(db, mid, today.isoformat())
                # 示例库存为历史打卡后的余额，直接导入历史，避免二次扣减。
                for ago in range(29, -1, -1):
                    day = (today - timedelta(days=ago)).isoformat()
                    for j, clock in enumerate(_scheduled(plan, day)):
                        done = (
                            (ago * 3 + i + j * 2 + index) % 7 != 0
                            if ago
                            else (i < 2 and j == 0)
                        )
                        if done:
                            db.execute(
                                "INSERT INTO checkins VALUES (?,?,?,?)",
                                (mid, day, clock, plan["id"]),
                            )
