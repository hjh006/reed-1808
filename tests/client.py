"""Black-box client for the fresh, locally generated demo."""

import json
from http.client import HTTPConnection
from bootstrap import settings
from service.transport import staff_token, wire

pg, cache, key, port = settings()
auth = {"Authorization": "Bearer " + staff_token(key)}


def api(path, body=None, headers=None, status=200):
    c = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        c.request(
            "POST" if body is not None else "GET",
            "/api/v1/" + path,
            None if body is None else wire(body),
            {"Content-Type": "application/json", **(headers or {})},
        )
        r = c.getresponse()
        obj = json.loads(r.read())
        assert r.status == status, (path.split("/")[0], r.status, status)
        if status >= 400:
            assert set(obj) == {"code", "message"}
        return obj, r.getheader("X-Session-Token")
    finally:
        c.close()


def begin(city="岚汐"):
    s, token = api("agent/sessions", dict(consent=True, city=city))
    assert token and list(s) == ["session_id"]
    return s["session_id"], token


def turn(session, text, fault="", status=200):
    sid, token = session
    h = {"X-Session-Token": token}
    if fault:
        h.update(auth | {"X-Fixture": fault})
    return api(f"agent/sessions/{sid}/messages", {"text": text}, h, status)[0]


def run(case):
    session = begin(case["city"])
    messages = [turn(session, text) for text in case["texts"]]
    candidate = messages[-1].get("candidate")
    if candidate:
        assert "name" not in candidate and candidate["phone_token"] is None
        candidate = dict(candidate)
        candidate["name"] = api(
            "vault/detokenize",
            {"reason": "synthetic-verification", "token": candidate["name_token"]},
            auth,
        )[0]["value"]
    return messages, candidate
