"""Deterministic fingerprints of complete MCP tool definitions."""

import hashlib
import json
import re
from pathlib import Path

from .analyzer import canonical_json


def fingerprint(value):
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def server_snapshot(tools):
    hashes = {tool["name"]: fingerprint(tool) for tool in tools}
    return {"tools": hashes, "fingerprint": fingerprint(hashes)}


def _load(path):
    data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or type(data.get("version")) is not int
        or data["version"] != 1
        or data.get("algorithm") != "sha256"
        or not isinstance(data.get("servers"), dict)
    ):
        raise ValueError("expected a version 1 sha256 snapshot with a servers map")
    for server in data["servers"].values():
        tools = server.get("tools") if isinstance(server, dict) else None
        if not isinstance(tools, dict) or any(
            not name
            or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest)
            for name, digest in tools.items()
        ):
            raise ValueError("invalid snapshot tools map")
        if server.get("fingerprint") != fingerprint(tools):
            raise ValueError("invalid snapshot server fingerprint")
    return data["servers"]


def _compare(before, after, result):
    for name in before.keys() | after.keys():
        old = before.get(name, {}).get("tools", {})
        new = after.get(name, {}).get("tools", {})
        if name not in before:
            result["added"].append(name)
        if name not in after:
            result["removed"].append(name)
        result["added"].extend(f"{name}/{t}" for t in new.keys() - old.keys())
        result["removed"].extend(f"{name}/{t}" for t in old.keys() - new.keys())
        result["modified"].extend(
            f"{name}/{t}" for t in old.keys() & new.keys() if old[t] != new[t]
        )
    for change in ("added", "removed", "modified"):
        result[change].sort()
        for label in result[change]:
            yield f"Schema snapshot changed: {change} {label}"


def check_snapshot(servers, baseline, output, complete, failures):
    data = {"version": 1, "algorithm": "sha256", "servers": servers}
    result = {
        "status": "changed",
        "added": [],
        "removed": [],
        "modified": [],
        "fingerprint": fingerprint(data),
    }
    if not complete:
        failures.append("Schema snapshot unavailable: incomplete server audit")
        return result
    if baseline is not None:
        try:
            previous = _load(baseline)
        except (OSError, ValueError, RecursionError, RuntimeError) as exc:
            failures.append(f"Cannot read --snapshot: {exc}")
            return result
        changes = list(_compare(previous, servers, result))
        if changes:
            failures.extend(changes)
            return result
        result["status"] = "unchanged"
    if output is not None:
        try:
            content = json.dumps(data, sort_keys=True, indent=2) + "\n"
            Path(output).expanduser().write_bytes(content.encode("utf-8"))
        except (OSError, ValueError, RuntimeError) as exc:
            failures.append(f"Cannot write --write-snapshot: {exc}")
        else:
            if baseline is None:
                result["status"] = "written"
    return result
