"""Optional source preflight with PyYAML. No Docker requests."""
import ast
import copy
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if not __debug__:
    raise SystemExit("Enable assertions")


def check(cfg):
    assert cfg["networks"] == {
        "island": {"driver": "bridge", "internal": True},
        "local": {"driver": "bridge", "internal": False},
    }
    assert cfg["networks"]["island"]["internal"] is True
    assert cfg["networks"]["local"]["internal"] is False
    assert cfg["volumes"] == dict.fromkeys(["pgdata", "app_key", "db_key", "cache_key"])
    svc = cfg["services"]
    assert set(svc) == {"seed", "pg", "cache", "schema", "api"}
    for name, spec in svc.items():
        assert not {"privileged", "cap_add", "extra_hosts", "links", "external_links",
                    "extends", "env_file", "expose"} & spec.keys()
        if name == "seed":
            assert spec["network_mode"] == "none" and "networks" not in spec
        else:
            assert "network_mode" not in spec
            assert spec["networks"] == (["island", "local"] if name == "api" else ["island"])
        if name != "api":
            assert "ports" not in spec
    pg, cache, api = (svc[n] for n in ("pg", "cache", "api"))
    assert pg["image"] == "pgvector/pgvector:pg16"
    assert pg["volumes"] == ["db_key:/run/reed-db:ro", "pgdata:/var/lib/postgresql/data"]
    assert cache["image"] == "valkey/valkey:9.2.2"
    assert cache["volumes"] == ["cache_key:/run/reed-cache:ro"]
    assert cache["command"] == ["valkey-server", "/run/reed-cache/valkey.conf"]
    assert api["ports"] == ["127.0.0.1:8198:8198"]
    assert api["volumes"] == ["app_key:/run/reed-api:ro"]
    assert api["environment"] == {
        "REED_SETTINGS": "/run/reed-api/settings.json", "REED_DEMO": "synthetic-only", "REED_FIXTURES": "1"
    }
    assert not {"command", "entrypoint", "user"} & api.keys()
    assert "127.0.0.1:8198/api/v1/health" in api["healthcheck"]["test"][-1]
    for name, parent, state in [
        ("pg", "seed", "service_completed_successfully"),
        ("cache", "seed", "service_completed_successfully"),
        ("schema", "pg", "service_healthy"),
        ("api", "schema", "service_completed_successfully"),
        ("api", "cache", "service_healthy"),
    ]:
        assert svc[name]["depends_on"][parent]["condition"] == state


cfg = yaml.safe_load((ROOT / "compose.yaml").read_text())
check(cfg)
bad = [
    ("networks.local.internal", True),
    ("networks.island.internal", False),
    ("services.api.networks", ["island"]),
    ("services.api.ports", ["0.0.0.0:8198:8198"]),
    ("services.api.network_mode", "host"),
    ("services.pg.ports", ["5432:5432"]),
    ("services.cache.ports", ["6379:6379"]),
    ("services.pg.networks", ["island", "local"]),
    ("services.cache.networks", ["local"]),
    ("services.schema.networks", ["local"]),
    ("services.seed.network_mode", "host"),
    ("services.api.environment.REED_BASE_URL", "https://invalid.invalid"),
    ("services.pg.volumes", ["db_key:/run/reed-db:ro"]),
    ("services.cache.volumes", ["cache_key:/run/reed-cache:ro", "pgdata:/data"]),
]
for path, value in bad:
    changed = copy.deepcopy(cfg)
    obj = changed
    *parts, key = path.split(".")
    for p in parts:
        obj = obj[p]
    obj[key] = value
    try:
        check(changed)
    except AssertionError:
        continue
    raise AssertionError("Missed invalid configuration " + path)
print(f"PASS two bridges, only API on local, loopback publication only, isolated data tier; rejected {len(bad)}/{len(bad)} mutations")
for path in ("native.py", "bootstrap.py", "verify.py", "tests/retention.py", "service/transport.py"):
    ast.parse((ROOT / path).read_text())
docker = (ROOT / "Dockerfile").read_text()
cmd = json.loads(docker.split("CMD ")[-1])
assert "--no-access-log" in cmd and "service.main:app" in cmd and cmd[cmd.index("--workers") + 1] == "1"
assert cmd[cmd.index("--port") + 1] == "8198" and cmd[cmd.index("--host") + 1] == "0.0.0.0"
assert docker.index("chmod -R a+rX,go-w /demo") < docker.index("USER 10001")
assert 'save ""\\nappendonly no' in (ROOT / "bootstrap.py").read_text()
for p in ("docs/openapi.json", "service/storage.sql", "fixtures/policy.csv", "tests/cases.jsonl"):
    assert (ROOT / p).is_file()
print("PASS startup AST, Dockerfile, app role, mounts, disabled Valkey persistence, health ordering, fixtures")
print("NOT RUN V2 Docker image pull, build, cold start, volume recreation or host-to-container curl")
