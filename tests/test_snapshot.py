import hashlib
import json

import pytest

from mcp_probe.cli import main
from mcp_probe.snapshot import server_snapshot


def run(capsys, code, *args):
    assert main([*map(str, args), "--json"]) == code
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is (code == 0)
    return report


def test_order_and_encoding():
    tools = [{"name": "z", "description": "é"}, {"name": "a"}]
    snapshot = server_snapshot(tools)
    assert snapshot == server_snapshot(reversed(tools))
    assert (
        snapshot["tools"]["z"]
        == hashlib.sha256('{"description":"é","name":"z"}'.encode()).hexdigest()
    )


def test_roundtrip(command, capsys, tmp_path):
    path = tmp_path / "baseline"
    args = ["audit", command, "--write-snapshot", path]
    result = run(capsys, 0, *args)["schema_snapshot"]
    original = path.read_bytes()
    data = json.loads(original)
    assert original == (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()
    assert data["version"] == 1 and data["algorithm"] == "sha256"
    digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert result == {
        "status": "written",
        "added": [],
        "removed": [],
        "modified": [],
        "fingerprint": digest,
    }
    assert run(capsys, 0, *args)["schema_snapshot"] == result
    assert path.read_bytes() == original
    check = ["audit", command, "--snapshot", str(path)]
    assert run(capsys, 0, *check)["schema_snapshot"] == dict(result, status="unchanged")
    assert main(check) == 0
    assert "Schema snapshot unchanged (7 tools)" in capsys.readouterr().out


def test_edit(monkeypatch, capsys, tmp_path, command):
    tool = {"name": "test", "description": "abc"}
    monkeypatch.setattr(
        "mcp_probe.cli.inspect_server",
        lambda client: {"tools": [tool], "resources": [], "init_ms": 0},
    )
    path = tmp_path / "snapshot"
    args = ["audit", command, "--write-snapshot", path]
    first = run(capsys, 0, *args)
    original = path.read_bytes()
    tool["description"] = "abd"
    second = run(capsys, 1, *args, "--snapshot", path, "--max-tokens", 1000)
    assert first["tokens"] == second["tokens"]
    assert second["schema_snapshot"]["modified"] == ["server/test"]
    assert second["failures"] == ["Schema snapshot changed: modified server/test"]
    assert path.read_bytes() == original


def test_combined(command, tmp_path, capsys):
    path = tmp_path / "snapshot"
    clean = command + " --clean"
    run(capsys, 0, "fuzz", clean, "--max-tools", 1, "--write-snapshot", path)
    original = path.read_bytes()
    report = run(
        capsys,
        1,
        "audit",
        command,
        "--snapshot",
        path,
        "--write-snapshot",
        path,
        "--max-tools",
        6,
        "--max-tool-tokens",
        100,
        "--max-tokens",
        1000,
    )
    changes = report["schema_snapshot"]
    assert changes["status"] == "changed"
    assert changes["added"] == [
        f"server/{name}"
        for name in ("bloated", "broken", "healthy", "slow", "trap", "write")
    ]
    assert len(report["failures"]) == 9
    assert path.read_bytes() == original
    unchanged = run(capsys, 0, "audit", clean, "--snapshot", path)
    assert unchanged["schema_snapshot"]["status"] == "unchanged"
    assert unchanged["schema_snapshot"]["removed"] == []


def test_removed_tools_preserve_same_path_baseline(command, tmp_path, capsys):
    path = tmp_path / "snapshot"
    run(capsys, 0, "audit", command, "--write-snapshot", path)
    original = path.read_bytes()
    report = run(
        capsys,
        1,
        "audit",
        command + " --clean",
        "--snapshot",
        path,
        "--write-snapshot",
        path,
    )
    assert path.read_bytes() == original
    removed = report["schema_snapshot"]["removed"]
    assert len(removed) == 6
    assert report["failures"] == [
        f"Schema snapshot changed: removed {label}" for label in removed
    ]


def test_separate_output_requires_match(command, tmp_path, capsys):
    path = tmp_path / "baseline"
    output = tmp_path / "copy"
    run(capsys, 0, "audit", command, "--write-snapshot", path)
    flags = ["--snapshot", path, "--write-snapshot", output]
    run(capsys, 1, "audit", command + " --clean", *flags)
    assert not output.exists()
    run(capsys, 0, "audit", command, *flags)
    assert output.read_bytes() == path.read_bytes()


@pytest.mark.parametrize(
    "content",
    [
        None,
        "{",
        "[]",
        "{}",
        '{"version":1,"algorithm":"sha256","servers":{"x":{}}}',
        '{"version":1,"algorithm":"sha256","servers":{"x":{"tools":{},"fingerprint":"bad"}}}',
    ],
)
def test_bad_baseline(content, command, tmp_path, capsys):
    path = tmp_path / "baseline"
    if content is not None:
        path.write_text(content)
    report = run(
        capsys, 1, "audit", command, "--snapshot", path, "--write-snapshot", path
    )
    if content is None:
        assert not path.exists()
    else:
        assert path.read_bytes() == content.encode()
    assert "--snapshot" in report["failures"][0]


def test_write_error(command, tmp_path, capsys):
    path = tmp_path / "missing" / "file"
    report = run(capsys, 1, "audit", command, "--write-snapshot", path)
    assert "--write-snapshot" in report["failures"][0]
    assert not path.parent.exists()


def test_incomplete(tmp_path, capsys, command):
    path = tmp_path / "baseline"
    run(capsys, 0, "audit", command, "--write-snapshot", path)
    original = path.read_bytes()
    report = run(
        capsys,
        1,
        "audit",
        "missing-probe-command",
        "--snapshot",
        path,
        "--write-snapshot",
        path,
    )
    assert "incomplete" in report["failures"][0]
    assert path.read_bytes() == original
