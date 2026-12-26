#!/usr/bin/env python3
import datetime as dt
import json
import os
from pathlib import Path


def parse_semver(tag: str):
    raw = tag.lstrip("v")
    parts = raw.split(".")
    if len(parts) != 3:
        return None
    try:
        return tuple(int(p) for p in parts)
    except ValueError:
        return None


def write_output(name: str, value: str) -> None:
    output = os.environ.get("GITHUB_OUTPUT")
    if not output:
        return
    with open(output, "a", encoding="utf-8") as out:
        out.write(f"{name}={value}\n")


pin_path = Path("contracts/contract-pin.json")

tag = os.environ["TAG"]
commit = os.environ["COMMIT"]

previous = json.loads(pin_path.read_text(encoding="utf-8"))

classification = "unknown"
breaking = False
prev = parse_semver(previous["tag"])
curr = parse_semver(tag)
if curr is not None:
    if prev is None:
        classification = "breaking"
        breaking = True
    elif curr[0] > prev[0]:
        classification = "breaking"
        breaking = True
    elif curr[1] > prev[1]:
        classification = "minor"
    elif curr[2] >= prev[2]:
        classification = "patch"

pin = {
    "contract_repo": previous["contract_repo"],
    "tag": tag,
    "commit_sha": commit,
    "schemas": previous["schemas"],
    "synced_at_utc": dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    "compatibility": {
        "classification": classification,
        "breaking": breaking,
        "source": "semver",
    },
}

pin_path.write_text(json.dumps(pin, indent=2) + "\n", encoding="utf-8")
write_output("classification", classification)
print(f"compatibility_classification={classification}")
