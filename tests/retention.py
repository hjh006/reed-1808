"""Only for the isolated synthetic fixture. Emits counts and a metadata digest, never row values."""
import asyncio
import hashlib
import json
import os
import sys

import asyncpg
from valkey.asyncio import Valkey

from bootstrap import settings

# No authentication values, aliases, message text, session bodies or event payloads.
FIELDS = {
    "reed_policy": "city, topic, version, doc, valid_from, valid_until",
    "sessions": "sid, expires",
    "calls": "id, at, model, result, tokens, elapsed_us",
    "review": "id, at, kind, mode, cited",
    "outbox": "seq, delivered",
    "inbox": "id, digest",
    "audit": "at, what",
    "desk": "id, quota",
}
MARK = "reed:verification:volatile"


async def capture(phase):
    pg, cache, _, _ = settings()
    con = await asyncpg.connect(**pg, timeout=10)
    counts = {}
    digest = hashlib.sha256()
    try:
        async with con.transaction(isolation="repeatable_read", readonly=True):
            await con.execute("SET LOCAL TIME ZONE 'UTC'")
            assert not await con.fetchval("SELECT rolsuper FROM pg_roles WHERE rolname=current_user")
            for table, fields in FIELDS.items():
                query = f"SELECT row_to_json(t)::text FROM (SELECT {fields} FROM {table}) t"
                rows = sorted(x[0] for x in await con.fetch(query))
                counts[table] = len(rows)
                digest.update((table + "\n" + "\n".join(rows) + "\n").encode())
            assert counts["reed_policy"] == 16 and counts["desk"] == 4
            assert counts["sessions"] >= 588 and counts["review"] >= 3132
            assert counts["calls"] > 0 and counts["audit"] > 0
            assert counts["inbox"] == counts["outbox"] > 0
            assert not await con.fetchval("SELECT EXISTS(SELECT 1 FROM outbox WHERE NOT delivered)")
    finally:
        await con.close()
    async with Valkey(**cache, socket_timeout=5) as vk:
        assert await vk.ping()
        if phase == "before":
            assert await vk.set(MARK, "ephemeral", nx=True)
            assert await vk.get(MARK) == b"ephemeral" and await vk.ttl(MARK) == -1
        else:
            assert await vk.get(MARK) is None
    print(json.dumps(dict(counts=counts, metadata_sha256=digest.hexdigest()), sort_keys=True))


if __name__ == "__main__":
    if not __debug__ or os.getenv("REED_FIXTURES") != "1" or sys.argv[1:] not in (["before"], ["after"]):
        raise SystemExit("Requires the isolated fixture, assertions and before/after")
    try:
        asyncio.run(capture(sys.argv[1]))
    except Exception as exc:
        raise SystemExit("Retention verification failed: " + type(exc).__name__) from None
