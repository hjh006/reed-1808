"""Call actual curl without placing session secrets in arguments, files or stdout."""

import sys, json, subprocess, re


def smoke(port):
    def request(suffix, body, token=None):
        extra = 'header = "X-Session-Token: ' + token + '"\n' if token else ""
        p = subprocess.run(
            [
                "curl",
                "-q",
                "--noproxy",
                "*",
                "--silent",
                "--show-error",
                "--fail",
                "--max-time",
                "10",
                "-i",
                "-H",
                "Content-Type: application/json",
                "-K",
                "-",
                "--data-binary",
                json.dumps(body, ensure_ascii=False),
                "http://127.0.0.1:" + str(port) + "/api/v1/agent/sessions" + suffix,
            ],
            input=extra.encode(),
            capture_output=True,
        )
        if p.returncode:
            raise RuntimeError("Local curl failed")
        head, raw = p.stdout.split(b"\r\n\r\n", 1)
        return head, json.loads(raw)

    head, obj = request("", {"consent": True, "city": "岚汐"})
    tok = re.search(rb"(?im)^x-session-token:\s*([a-zA-Z0-9_-]+)\r?$", head)[1].decode()
    for i, v in enumerate(
        ["小舟", "91 年 5 月", "住青帆街道某小区附近", "全织", "还没定", "下星期", "半年", "确认"]
    ):
        _, m = request("/" + obj["session_id"] + "/messages", dict(text=v), tok)
        if m["progress"]["done"] != min(i + 1, 7):
            raise AssertionError("progress")
    r = m["candidate"]
    expected = dict(
        birth_ym="1991-05",
        area_text="青帆街道",
        job_type="fulltime",
        has_ebike=None,
        start_text="下周",
        experience_text="半年",
        status="complete",
    )
    if not (
        r["name_token"].startswith("ref_")
        and r["phone_token"] is None
        and all(k in r and r[k] == v for k, v in expected.items())
    ):
        raise AssertionError("candidate")
    print(
        "PASS curl session + 8 turns, progress 7/7, complete, street only, null vehicle retained, tokenized alias"
    )


if __name__ == "__main__":
    smoke(int(sys.argv[1]) if len(sys.argv) > 1 else 8198)
