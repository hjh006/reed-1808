"""Local API for an entirely fictitious, consent-based intake exercise."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta, date
import json, hmac, os, re, secrets
from uuid import UUID, uuid4
from pathlib import Path
from typing import Literal, Annotated
from hashlib import sha256
import asyncpg
from valkey.asyncio import Valkey
from fastapi import FastAPI, Response, Request, HTTPException, Header, Depends
from fastapi.security import APIKeyHeader, HTTPBearer
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as WebError
from pydantic import BaseModel, Field, ConfigDict
from . import knowledge
from .dialog import FIELDS, QUESTIONS, age_stop, sensitive, norm, parse, block
from .transport import Transport, require, sign, event, utc

ROOT = Path(__file__).resolve().parent
P = "/api/v1"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Issue(Strict):
    code: str
    message: str


class Start(Strict):
    consent: bool = Field(strict=True)
    city: Literal["岚汐", "雾屿"]
    consent_version: Literal["demo-v1"] = "demo-v1"


class Started(Strict):
    session_id: UUID


class Say(Strict):
    text: str = Field(min_length=1, max_length=256)


class Progress(Strict):
    done: int
    total: int
    fields: list[str]


class Candidate(Strict):
    id: UUID
    name_token: str
    phone_token: str | None
    birth_ym: str
    area_text: str
    job_type: Literal["fulltime", "parttime", "undecided"]
    has_ebike: bool | None
    start_text: str
    experience_text: str
    health_cert: Literal["unknown"]
    source_channel: str
    station_id: str | None
    status: Literal["complete", "booked"]
    consent_version: str
    consent_at: datetime
    retention_until: datetime
    created_at: datetime
    updated_at: datetime


class Source(Strict):
    doc: str
    topic: str
    version: str
    answer: str


class Station(Strict):
    id: str
    name: str
    lat: float
    lng: float
    open_quota: int
    distance_m: int
    slots: list[str]


class Booking(Strict):
    id: UUID
    candidate_id: UUID
    station_id: str
    slot_start: datetime
    status: Literal["booked", "cancelled"]


class Reply(Strict):
    reply: str
    quick_replies: list[str]
    progress: Progress
    actions: list[Literal["show_stations", "booking_confirmed", "handoff", "end_minor"]]
    mode: Literal["primary", "backup", "form", "local"]
    source: Source | None = None
    candidate: Candidate | None = None
    stations: list[Station] | None = None
    booking: Booking | None = None


class Tokenize(Strict):
    type: Literal["称呼", "手机号", "证件", "敏感信息"]
    value: str = Field(max_length=256)


class Reveal(Strict):
    token: str = Field(pattern=r"^ref_[A-Za-z0-9_-]{32}$")
    reason: Literal["synthetic-verification"]


@asynccontextmanager
async def lifespan(app):
    t = Transport()
    async with asyncpg.create_pool(**t.pg, min_size=1, max_size=10) as pool, Valkey(**t.vk) as cache:
        t.pool = pool
        t.cache = cache
        await cache.ping()
        async with pool.acquire() as c:
            if c.get_server_version().major != 16:
                raise RuntimeError("PG16 required")
            await c.execute((ROOT / "storage.sql").read_text())
            await knowledge.init(c)
        app.state.t = t
        yield


app = FastAPI(
    title="芦汀 · 合成对话实验",
    version="1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=P + "/openapi.json",
    lifespan=lifespan,
    responses={n: {"model": Issue} for n in (400, 401, 403, 404, 409, 413, 422, 500)},
)


def err(code):
    return JSONResponse(
        dict(
            code="E" + str(code),
            message={
                401: "缺少有效身份",
                403: "未获允许",
                404: "记录不存在或已过期",
                409: "当前步骤无法执行",
                422: "请核对输入",
                413: "内容过长",
            }.get(code, "暂时无法处理"),
        ),
        status_code=code,
    )


@app.exception_handler(WebError)
async def fail(req, e):
    return err(e.status_code)


@app.exception_handler(RequestValidationError)
async def invalid(req, e):
    return err(422)


@app.middleware("http")
async def scope(req, call_next):
    try:
        if int(req.headers.get("content-length", "0")) > 8192:
            return err(413)
        r = await call_next(req)
    except Exception:
        return err(500)
    r.headers["Cache-Control"] = "no-store"
    return r


async def staff(b=Depends(HTTPBearer(auto_error=False))):
    require(("Bearer " + b.credentials) if b else "", app.state.t.key)


async def sid_token(token=Depends(APIKeyHeader(name="X-Session-Token", auto_error=False))):
    if not token:
        raise HTTPException(401)
    return token


@app.get(P + "/health")
async def health():
    t = app.state.t
    return {"ok": bool(await t.cache.ping() and await t.pool.fetchval("SELECT 1"))}


@app.post("/v1/chat/completions", include_in_schema=False)
@app.post(P + "/mock/chat/completions", include_in_schema=False)
async def model(req: Request):
    return await app.state.t.mock(req)


@app.post(P + "/mock/webhook", include_in_schema=False)
async def hook(req: Request):
    t = app.state.t
    b = await req.body()
    if not hmac.compare_digest(
        sign(t.key, "event", b).encode(), req.headers.get("X-Local-Signature", "").encode()
    ):
        raise HTTPException(403)
    eid = UUID(json.loads(b)["id"])
    digest = sha256(b).hexdigest()
    async with t.pool.acquire() as c, c.transaction():
        await c.execute("INSERT INTO inbox VALUES($1,$2) ON CONFLICT DO NOTHING", eid, digest)
        if await c.fetchval("SELECT digest FROM inbox WHERE id=$1", eid) != digest:
            raise HTTPException(409)
    return {"id": str(eid)}


@app.post(P + "/agent/dispatch", dependencies=[Depends(staff)])
async def dispatch():
    return await app.state.t.dispatch()


@app.post(P + "/vault/tokenize", dependencies=[Depends(staff)])
async def tokenize(v: Tokenize):
    return await app.state.t.tokenize(v.type, v.value)


@app.post(P + "/vault/detokenize", dependencies=[Depends(staff)])
async def reveal(v: Reveal):
    t = app.state.t
    await t.pool.execute("INSERT INTO audit(what) VALUES($1)", v.reason)
    alias = await t.cache.get("alias:" + v.token)
    if not alias:
        raise HTTPException(404)
    return {"value": alias.decode()}


@app.get(P + "/agent/quality/daily", dependencies=[Depends(staff)])
async def daily(day: date):
    t = app.state.t
    rows = await t.pool.fetch(
        """SELECT kind,mode,cited,count(*) AS n FROM review
 WHERE (at AT TIME ZONE 'UTC')::date=$1 GROUP BY kind,mode,cited ORDER BY kind,mode,cited""",
        day,
    )
    sample = await t.pool.fetch(
        """SELECT id,kind,mode,cited FROM review
 WHERE (at AT TIME ZONE 'UTC')::date=$1 ORDER BY md5(id::text) LIMIT 20""",
        day,
    )
    calls = await t.pool.fetch(
        """SELECT model,result,count(*) AS attempts,sum(tokens) AS known_units,
 count(*) FILTER (WHERE tokens IS NULL) AS unavailable_units, max(elapsed_us) AS max_us
 FROM calls WHERE (at AT TIME ZONE 'UTC')::date=$1 GROUP BY model,result ORDER BY model,result""",
        day,
    )
    return {
        "utc": day,
        "groups": list(map(dict, rows)),
        "sample": list(map(dict, sample)),
        "models": list(map(dict, calls)),
    }


def start_data(body):
    now = datetime.now(timezone.utc)
    return dict(
        id=str(uuid4()),
        city=body.city,
        status="new",
        fields={},
        consent_at=now.isoformat(),
        consent_version=body.consent_version,
        retention_until=(now + timedelta(minutes=30)).isoformat(),
        created_at=now.isoformat(),
        updated_at=now.isoformat(),
        station_id=None,
    )


@app.post(
    P + "/agent/sessions",
    response_model=Started,
    responses={
        200: {
            "headers": {
                "X-Session-Token": {
                    "schema": {"type": "string"},
                    "description": "Only for the newly created synthetic session",
                }
            }
        }
    },
)
async def start(body: Start, response: Response):
    if not body.consent:
        raise HTTPException(403)
    t = app.state.t
    sid = uuid4()
    token = secrets.token_urlsafe(32)
    s = start_data(body)
    async with t.pool.acquire() as c, c.transaction():
        await c.execute("DELETE FROM sessions WHERE expires<=now()")
        await c.execute(
            "INSERT INTO sessions VALUES($1,$2,$3::jsonb,$4)",
            sid,
            sign(t.key, "session", token.encode()),
            json.dumps(s),
            datetime.fromisoformat(s["retention_until"]),
        )
    response.headers["X-Session-Token"] = token
    return {"session_id": sid}


def candidate(s):
    out = {
        k: s[k]
        for k in (
            "id",
            "created_at",
            "updated_at",
            "retention_until",
            "consent_at",
            "consent_version",
            "status",
            "station_id",
        )
    }
    return dict(**out, **s["fields"], phone_token=None, health_cert="unknown", source_channel="synthetic")


def prompts(s):
    i = len(s["fields"])
    if i < 7:
        return QUESTIONS[i]
    f = s["fields"]
    job = {"parttime": "兼职", "fulltime": "全职", "undecided": "待定"}[f["job_type"]]
    bike = {True: "有车", False: "无车", None: "车辆待定"}[f["has_ebike"]]
    return (
        f"请确认演示信息。{f['area_text']}，{job}，{bike}，{f['start_text']}到岗，{f['experience_text']}。",
        ["确认", "重新填写"],
    )


async def available(c, city):
    rows = await c.fetch("SELECT * FROM desk WHERE city=$1 AND quota>0 ORDER BY hop,quota DESC,id", city)
    return [
        dict(
            id=r["id"],
            name=r["label"],
            lat=0.0,
            lng=round(r["hop"] / 111320, 6),
            open_quota=r["quota"],
            distance_m=r["hop"],
            slots=["2027-01-06T09:00:00+08:00"],
        )
        for r in rows
    ]


async def conversation(c, t, s, text, fault):
    def respond(what, reply, choices=None, act=None, **more):
        q = list(s.get("fields", {}))
        answer = dict(
            reply=reply,
            quick_replies=choices or [],
            actions=[act] if act else [],
            progress=dict(done=len(q), total=7, fields=[k for k in FIELDS if k in q]),
            mode=mode,
            **more,
        )
        return what, answer

    mode = "local"
    if s.get("stop"):
        return respond("terminal", "本次信息收集已结束。", act=s["stop"])

    async def halt(reason):
        if reason == "handoff":
            await event(c, s, "handoff.requested")
        ref = s["fields"].get("name_token")
        if ref:
            await t.cache.delete("alias:" + ref)
        # Tombstone only. No message text, birth data, contact or candidate retained.
        s.clear()
        s.update(stop=reason)
        return respond(
            "stop",
            "感谢了解，本次到此结束，不再收集信息。"
            if reason == "end_minor"
            else "已转交人工，请等待专员确认。",
            act=reason,
        )

    plain = norm(text)
    if not plain:
        raise HTTPException(422)
    age = age_stop(plain)
    if age:
        kind, out = await halt(age)
        if sensitive(text):
            out["reply"] = "无需发送此类敏感信息。" + out["reply"]
        return kind, out
    secret = sensitive(text)
    if secret:
        ref = await t.tokenize(secret, text)
        mode, _ = await t.model(c, ref["placeholder"][1:].split("_")[0], fault)
        return respond("redacted", "无需发送此类敏感信息，请只按提示补充。", prompts(s)[1])
    if block(plain):
        return await halt("handoff")
    if plain == "重新填写" and s["status"] not in ("complete", "booked"):
        if s["fields"].get("name_token"):
            await t.cache.delete("alias:" + s["fields"]["name_token"])
        s["fields"] = {}
        return respond("reset", *QUESTIONS[0])
    if s["status"] == "booked" and re.fullmatch(r"预约[rsm]\d", plain):
        if plain[2:] != s["station_id"]:
            raise HTTPException(409)
        plain = "查看预约"
    if plain == "取消预约" and s["status"] == "booked":
        await c.execute("UPDATE desk SET quota=quota+1 WHERE id=$1", s["station_id"])
        s["booking"]["status"] = "cancelled"
        s["status"] = "complete"
        await event(c, s, "booking.cancelled")
        s["station_id"] = None
        return respond(
            "cancel",
            "模拟预约已取消。",
            act="show_stations",
            stations=await available(c, s["city"]),
            booking=s["booking"],
            candidate=candidate(s),
        )
    if s["status"] == "complete" and plain.startswith("预约") and re.fullmatch(r"预约[rsm]\d", plain):
        station = plain[2:]
        rows = await available(c, s["city"])
        row = next((r for r in rows if r["id"] == station), None)
        if not row or not await c.fetchval(
            "UPDATE desk SET quota=quota-1 WHERE id=$1 AND quota>0 RETURNING 1", station
        ):
            raise HTTPException(409)
        s["status"] = "booked"
        s["station_id"] = station
        s["booking"] = dict(
            id=str(uuid4()),
            candidate_id=s["id"],
            station_id=station,
            slot_start=row["slots"][0],
            status="booked",
        )
        await event(c, s, "booking.created")
        return respond(
            "booking",
            "本地演示预约已确认。",
            ["取消预约"],
            "booking_confirmed",
            booking=s["booking"],
            candidate=candidate(s),
        )
    if s["status"] in ("complete", "booked") and plain in (
        "确认",
        "确认无误",
        "确定",
        "没问题",
        "查看站点",
        "查看预约",
    ):
        if s["status"] == "booked":
            return respond(
                "booking",
                "已存在本地预约。",
                ["取消预约"],
                "booking_confirmed",
                booking=s["booking"],
                candidate=candidate(s),
            )
        rows = await available(c, s["city"])
        return respond(
            "station",
            "请查看演示站点。",
            ["预约" + x["id"] for x in rows],
            "show_stations",
            candidate=candidate(s),
            stations=rows,
        )
    i = len(s["fields"])
    if s["status"] == "collecting" and i == 7 and plain in ("确认", "确认无误", "没问题", "确定"):
        mode, _ = await t.model(c, "确认", fault)
        s["status"] = "complete"
        await event(c, s, "candidate.completed")
        rows = await available(c, s["city"])
        return respond(
            "confirm",
            "七项已确认。可选择演示时段。",
            ["预约" + x["id"] for x in rows],
            "show_stations",
            candidate=candidate(s),
            stations=rows,
        )
    source = await knowledge.answer(c, s["city"], text)
    if source:
        mode, _ = await t.model(c, "咨询", fault)
        return respond(
            "policy",
            f"{source['answer']}〔{source['doc']} · {source['version']}〕",
            prompts(s)[1],
            source=source,
        )
    if i >= 7 or any(city in text and city != s["city"] for city in ("岚汐", "雾屿")):
        return await halt("handoff")
    if plain in ("开始", "继续", "下一步", "跳过", "不知道怎么填", ""):
        return respond("repeat", *prompts(s))
    if re.search("政策|说明|咨询|哪[里个儿]|怎么|为何|能否|可否|如何|什么|几点|吗$|[?？]", text):
        return await halt("handoff")
    value = parse(i, plain)
    if value is None:
        if (i == 1 and re.search("月|年|[0-9]", plain)) or i > 0 and len(plain) < 5:
            question, options = prompts(s)
            return respond("invalid", "请重新填写。" + question, options)
        return await halt("handoff")
    if i == 0:
        value = (await t.tokenize("称呼", value))["token"]
        s["status"] = "collecting"
    elif value == "unknown":
        value = None
    s["fields"][FIELDS[i]] = value
    mode, style = await t.model(c, "称呼" if i == 0 else "输入", fault)
    if i == 1 and not s.get("created_sent"):
        await event(c, s, "candidate.created")
        s["created_sent"] = True
    if i >= 2:
        await event(c, s, "candidate.updated")
    q, choices = prompts(s)
    prefix = "表单模式。" if mode == "form" else "已记录。" if style == "neutral" else ""
    return respond("field", prefix + q, choices)


@app.post(P + "/agent/sessions/{id}/messages", response_model=Reply, response_model_exclude_unset=True)
async def send(
    id: UUID,
    body: Say,
    token: str = Depends(sid_token),
    x_fixture: Annotated[str, Header()] = "",
    authorization: Annotated[str, Header()] = "",
):
    t = app.state.t
    if x_fixture:
        if os.getenv("REED_FIXTURES") != "1":
            raise HTTPException(403)
        require(authorization, t.key)
        if x_fixture not in (
            "primary-timeout",
            "both-timeout",
            "primary-down",
            "both-down",
            "bad-output",
        ):
            raise HTTPException(422)
    async with t.pool.acquire() as c, c.transaction():
        row = await c.fetchrow(
            "SELECT auth,state FROM sessions WHERE sid=$1 AND expires>now() FOR UPDATE", id
        )
        if not row or not hmac.compare_digest(row["auth"], sign(t.key, "session", token.encode())):
            raise HTTPException(404)
        s = json.loads(row["state"])
        if not s.get("stop"):
            s["updated_at"] = utc()
        kind, r = await conversation(c, t, s, body.text, x_fixture)
        valid = Reply.model_validate(r)
        await c.execute("UPDATE sessions SET state=$2::jsonb WHERE sid=$1", id, json.dumps(s))
        await c.execute(
            "INSERT INTO review(kind,mode,cited) VALUES($1,$2,$3)", kind, r["mode"], "source" in r
        )
        return valid


@app.get(P + "/mock/captures", dependencies=[Depends(staff)], include_in_schema=False)
async def captures():
    if os.getenv("REED_FIXTURES") != "1":
        raise HTTPException(404)
    return [{"sha256": digest, "request_utf8": buf.decode()} for digest, buf in app.state.t.frames]
