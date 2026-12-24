"""Local-only transport. No arbitrary URL or free text sent to chat."""

from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit
import asyncio, json, hmac, os, time, re
from hashlib import sha256
from datetime import datetime, timezone
from collections import deque
from secrets import token_urlsafe
from fastapi import HTTPException as Refusal
import jwt
from bootstrap import settings


def wire(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def sign(k, domain, payload):
    return hmac.digest(k, domain.encode() + b"\0" + payload, "sha256").hex()


def staff_token(key):
    return jwt.encode(
        dict(sub="synthetic-review", iss="local-test", aud="reed", exp=int(time.time()) + 900),
        bytes.fromhex(sign(key, "jwt", b"staff")),
        algorithm="HS256",
    )


def require(auth, k):
    if not auth.startswith("Bearer "):
        raise Refusal(401)
    try:
        claims = jwt.decode(
            auth[7:],
            bytes.fromhex(sign(k, "jwt", b"staff")),
            algorithms=["HS256"],
            audience="reed",
            issuer="local-test",
            options={"require": ["exp", "sub"]},
        )
    except jwt.InvalidTokenError:
        raise Refusal(401) from None
    if claims["sub"] != "synthetic-review":
        raise Refusal(403)


def local(port, path, b, mac, mode="", timeout=2):
    c = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request(
            "POST",
            path,
            b,
            {"Content-Type": "application/json", "X-Local-Signature": mac, "X-Fixture": mode},
        )
        r = c.getresponse()
        data = r.read(32769)
        if r.status != 200 or len(data) > 32768:
            raise ValueError("provider unavailable")
        return json.loads(data)
    finally:
        c.close()


class Transport:
    def __init__(self):
        self.pg, self.vk, self.key, self.port = settings()
        self.frames = deque(maxlen=64)
        self.base = os.getenv("REED_BASE_URL", f"http://127.0.0.1:{self.port}/api/v1/mock")
        if self.base not in {
            f"http://127.0.0.1:{self.port}/api/v1/mock",
            f"http://127.0.0.1:{self.port}/v1",
        }:
            raise RuntimeError("This build permits the local provider only")
        self.models = (os.getenv("REED_PRIMARY", "local-a"), os.getenv("REED_BACKUP", "local-b"))
        if len(set(self.models)) != 2 or not all(
            re.fullmatch(r"[a-zA-Z0-9._-]{1,32}", m) for m in self.models
        ):
            raise RuntimeError("Invalid model identifiers")

    async def tokenize(self, kind, value):
        from .dialog import ALIAS, sensitive

        token = "ref_" + token_urlsafe(24)
        if kind == "称呼" and value in ALIAS:
            await self.cache.set("alias:" + token, value, ex=1800)
        elif kind not in ("手机号", "证件", "敏感信息") or kind != sensitive(value):
            raise Refusal(422)
        # Unneeded sensitive data has no mapping or recovery path.
        return {"token": token, "placeholder": "〔" + kind + "_1〕"}

    async def model(self, conn, tag, fault=""):
        if tag not in ("称呼", "手机号", "证件", "敏感信息", "咨询", "输入", "确认"):
            raise ValueError("Non-allowlisted marker")
        for n, model in enumerate(self.models):
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": "仅输出引导语风格枚举 brief 或 neutral。"},
                    {"role": "user", "content": "〔" + tag + "_1〕"},
                ],
                "temperature": 0,
                "max_tokens": 4,
            }
            b = wire(payload)
            status = "unavailable"
            t0 = time.monotonic_ns()
            tokens = None
            try:
                data = await asyncio.to_thread(
                    local,
                    self.port,
                    urlsplit(self.base).path + "/chat/completions",
                    b,
                    sign(self.key, "model", b),
                    fault,
                    0.05 if "timeout" in fault else 2.0,
                )
                tokens = data["usage"]["total_tokens"]
                if type(tokens) != int or tokens < 0:
                    tokens = None
                    raise ValueError()
                choice = data["choices"][0]["message"]["content"]
                if choice not in ("brief", "neutral"):
                    raise ValueError()
                status = "ok"
            except TimeoutError:
                status = "timeout"
            except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError):
                pass
            took = max(1, (time.monotonic_ns() - t0) // 1000)
            await conn.execute(
                "INSERT INTO calls(model,result,tokens,elapsed_us) VALUES($1,$2,$3,$4)",
                model,
                status,
                tokens,
                took,
            )
            if status == "ok":
                return ("primary" if n == 0 else "backup"), choice
        return "form", "brief"

    async def mock(self, req):
        b = await req.body()
        if not hmac.compare_digest(
            req.headers.get("X-Local-Signature", "").encode(), sign(self.key, "model", b).encode()
        ):
            raise Refusal(403)
        body = json.loads(b)
        self.frames.append((sha256(b).hexdigest(), b))
        f = req.headers.get("X-Fixture", "")
        primary = body["model"] == self.models[0]
        if f == "both-timeout" or (primary and f == "primary-timeout"):
            await asyncio.sleep(0.26)
        if f == "both-down" or (primary and f == "primary-down"):
            raise Refusal(503)
        content = "brief" if primary else "neutral"
        if f == "bad-output":
            content = "unrecognized-class"
        # Fixed symbolic fixture units, not measured billable tokens.
        return {
            "id": "local",
            "object": "chat.completion",
            "model": body["model"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
        }

    async def dispatch(self):
        async with self.pool.acquire() as c:
            rows = await c.fetch(
                "SELECT seq,payload FROM outbox WHERE NOT delivered ORDER BY seq LIMIT 100"
            )
        for r in rows:
            b = wire(json.loads(r["payload"]))
            result = await asyncio.to_thread(
                local, self.port, "/api/v1/mock/webhook", b, sign(self.key, "event", b)
            )
            if result["id"] == json.loads(r["payload"])["id"]:
                await self.pool.execute("UPDATE outbox SET delivered=true WHERE seq=$1", r["seq"])
        return {"processed": len(rows)}


async def event(c, s, kind):
    from uuid import uuid4

    data = {"id": str(uuid4()), "type": kind, "candidate_id": s["id"]}
    if kind.startswith("booking."):
        data["booking_id"] = s["booking"]["id"]
    await c.execute("INSERT INTO outbox(payload) VALUES($1::jsonb)", json.dumps(data))


def utc():
    return datetime.now(timezone.utc).isoformat()
