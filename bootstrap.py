"""Bootstrap only an isolated synthetic stack. No production connection mode."""

import asyncio
import json
import os
from pathlib import Path
import secrets
import stat
import sys


def settings():
    """Runtime interface used by the API and its in-stack verifier."""
    if os.getenv("REED_DEMO") != "synthetic-only":
        raise RuntimeError("Use native.py or the supplied isolated demo stack")
    path = Path(os.environ["REED_SETTINGS"])
    with path.open("r", encoding="utf-8") as fd:
        info = os.fstat(fd.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o077
            or info.st_uid != os.getuid()
            or info.st_size > 4096
        ):
            raise RuntimeError("Require an owner-only demo settings file")
        cfg = json.load(fd)
    pg, cache = cfg["pg"], cfg["cache"]
    if (pg["host"], cache["host"]) not in {("127.0.0.1", "127.0.0.1"), ("pg", "cache")}:
        raise RuntimeError("Only isolated service endpoints are supported")
    signing = bytes.fromhex(cfg["signing"])
    if len(signing) != 32 or pg["user"] != "reed_app":
        raise RuntimeError("Invalid demo identity")
    return pg, cache, signing, int(cfg["port"])


def private_file(path, value, uid=None):
    with path.open("x", encoding="utf-8") as fd:
        os.fchmod(fd.fileno(), 0o600)
        fd.write(value)
        if uid is not None:
            os.fchown(fd.fileno(), uid, uid)


def generate(app_file, admin_file, cache_file, pg_port, cache_port, api_port, container=False):
    """Write three disjoint secrets. The application never receives the DB admin key."""
    owner = 10001 if container else None
    cfg = {
        "pg": dict(
            host="pg" if container else "127.0.0.1",
            port=pg_port,
            user="reed_app",
            password=secrets.token_hex(32),
            database="postgres",
            ssl=False,
        ),
        "cache": dict(
            host="cache" if container else "127.0.0.1", port=cache_port, password=secrets.token_hex(32)
        ),
        "signing": secrets.token_hex(32),
        "port": api_port,
    }
    private_file(admin_file, secrets.token_hex(32) + "\n")
    private_file(
        cache_file,
        (
            f"bind {'0.0.0.0' if container else '127.0.0.1'}\nport {cache_port}\n"
            f"requirepass {cfg['cache']['password']}\nprotected-mode yes\n"
            'save ""\nappendonly no\ndaemonize no\n'
        ),
        owner,
    )
    private_file(app_file, json.dumps(cfg) + "\n", owner)


async def provision(app_file, admin_file):
    import asyncpg

    config = json.loads(app_file.read_text(encoding="utf-8"))["pg"]
    password = config["password"]
    if config["host"] not in ("127.0.0.1", "pg") or not config["user"] == "reed_app":
        raise RuntimeError("Invalid stack")
    config.update(user="postgres", password=admin_file.read_text(encoding="ascii").strip())
    conn = await asyncpg.connect(**config, timeout=10)
    try:
        async with conn.transaction():
            await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            exists = await conn.fetchval("SELECT EXISTS(SELECT FROM pg_roles WHERE rolname='reed_app')")
            verb = "ALTER" if exists else "CREATE"
            sql = await conn.fetchval(
                "SELECT format('" + verb + " ROLE reed_app LOGIN NOSUPERUSER NOCREATEDB "
                "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD %L', $1::text)",
                password,
            )
            await conn.execute(sql)
            await conn.execute("GRANT USAGE, CREATE ON SCHEMA public TO reed_app")
    finally:
        await conn.close()


def container_init():
    paths = (
        Path("/run/reed-api/settings.json"),
        Path("/run/reed-db/password"),
        Path("/run/reed-cache/valkey.conf"),
    )
    if sys.argv[1:] == ["seed"]:
        if not any(p.exists() for p in paths):
            generate(*paths, 5432, 6379, 8198, container=True)
        elif not all(p.is_file() for p in paths):
            raise RuntimeError("Incomplete stack. Remove this demo's volumes before restarting")
    elif sys.argv[1:] == ["schema"]:
        asyncio.run(provision(*paths[:2]))
    else:
        raise SystemExit("Use native.py serve or native.py verify")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        container_init()
    except Exception as exc:
        sys.exit(f"Demo bootstrap failed ({type(exc).__name__})")
