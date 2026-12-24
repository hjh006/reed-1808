"""Rebuild the dependency declaration inventory in the test environment."""

import csv, importlib.metadata as md
from pathlib import Path
from collections import Counter

root = Path(__file__).resolve().parents[1]
rows = []
for line in (root / "requirements.txt").read_text().splitlines():
    name, v = line.split("==")
    dist = md.distribution(name)
    if dist.version != v:
        raise SystemExit("version mismatch")
    license = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
    if license.startswith("MIT License"):
        license = "MIT"
    if license not in {"MIT", "BSD-3-Clause", "Apache-2.0", "PSF-2.0"}:
        raise SystemExit("Review license metadata")
    rows.append((name, v, license, "https://pypi.org/project/" + name + "/" + v + "/"))
    for dep in dist.requires or []:
        if "typing-extensions" in dep.replace("_", "-") and "3.11" not in dep:
            print(name, dep)
print("Locked", len(rows), dict(Counter(x[2] for x in rows)))
with (root / "docs/dependencies.csv").open("w", encoding="utf-8", newline="") as f:
    w = csv.writer(f)
    w.writerow(["distribution", "version", "declared_license", "reference"])
    w.writerows(rows)
