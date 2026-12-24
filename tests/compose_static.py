"""Optional PyYAML source-level preflight. No Docker requests."""

from pathlib import Path
import yaml, json, ast

root = Path(__file__).resolve().parents[1]
if not __debug__:
    raise SystemExit("Enable checks")
for p in ("native.py", "bootstrap.py", "verify.py"):
    ast.parse((root / p).read_text())
config = yaml.safe_load((root / "compose.yaml").read_text())
s = config["services"]
assert set(s) == {"seed", "pg", "cache", "schema", "api"}
assert config["networks"]["default"]["internal"] is True
assert s["seed"]["network_mode"] == "none"
assert s["pg"]["image"] == "pgvector/pgvector:pg16"
assert s["cache"]["image"] == "valkey/valkey:9.2.2"
assert s["api"]["ports"] == ["127.0.0.1:8198:8198"] and s["api"]["volumes"] == [
    "app_key:/run/reed-api:ro"
]
assert not any("ports" in svc for name, svc in s.items() if name != "api")
assert all("privileged" not in svc for svc in s.values())
assert s["api"]["depends_on"]["schema"]["condition"] == "service_completed_successfully"
assert s["api"]["depends_on"]["cache"]["condition"] == "service_healthy"
docker = (root / "Dockerfile").read_text()
cmd = json.loads(docker.split("CMD ")[-1])
assert "--no-access-log" in cmd and "service.main:app" in cmd and cmd[cmd.index("--workers") + 1] == "1"
assert docker.index("chmod -R a+rX,go-w /demo") < docker.index("USER 10001")
for p in ("docs/openapi.json", "service/storage.sql", "fixtures/policy.csv", "tests/cases.jsonl"):
    assert (root / p).is_file()
print(
    "PASS static YAML, startup source AST, Dockerfile command, local-only port and app volume, role, dependency ordering, required paths"
)
print("NOT RUN Docker image pull, build, cold start, volume restart, host-to-container curl")
