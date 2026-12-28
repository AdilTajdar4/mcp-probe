import json
import shlex

import pytest

from mcp_probe.analyzer import analyze
from mcp_probe.cli import main


@pytest.mark.parametrize("exact", [False, True])
def test_split(exact):
    tool = {
        "name": "é",
        "description": "Hello, world!",
        "inputSchema": {"type": "object", "properties": {}},
    }
    if exact:
        tiktoken = pytest.importorskip("tiktoken")
    row, bare, invalid = analyze(
        [
            tool,
            {"name": "bare"},
            {"name": "invalid", "description": 2, "inputSchema": None},
        ],
        exact=exact,
    )["tools"]
    if exact:
        encode = tiktoken.get_encoding("o200k_base").encode_ordinary
        assert row["description_tokens"] == len(encode("Hello, world!"))
        assert row["schema_tokens"] == len(encode('{"properties":{},"type":"object"}'))
    else:
        assert row["description_tokens"] == 7
        assert row["schema_tokens"] == 13
    assert bare["description_tokens"] == bare["schema_tokens"] == 0
    assert invalid["description_tokens"] == 0
    assert invalid["schema_tokens"] == 1


def test_default_and_ranked(command, capsys):
    args = ["audit", command]
    assert main(args + ["--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (
        not {"schema_snapshot", "tool_count", "max_tools", "top_tools"} & report.keys()
    )
    assert report["tokens"] == 1078
    args.extend(["--max-tool-tokens", "100"])
    assert main(args) == 1
    assert capsys.readouterr().out.count("TOKENS  DESC  SCHEMA") == 2
    assert main(args + ["--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    for row in (
        report["servers"][0]["tools"][1],
        report["top_tools"][0],
        report["tool_budget_violations"][0],
    ):
        assert (row["description_tokens"], row["schema_tokens"]) == (630, 22)


@pytest.mark.parametrize("limit", [7, 6, 1])
def test_cap(command, capsys, limit):
    assert main(["audit", command, "--max-tools", str(limit), "--json"]) == int(
        limit < 7
    )
    report = json.loads(capsys.readouterr().out)
    assert (report["tool_count"], report["max_tools"]) == (7, limit)
    assert report["failures"] == (
        [] if limit == 7 else [f"Tool count exceeded (7 > {limit} allowed)"]
    )


@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_invalid_cap(value, capsys):
    args = ["audit", "unused", "--max-tools", value]
    if value == "abc":
        with pytest.raises(SystemExit) as exc:
            main(args)
        assert exc.value.code == 1
        assert "--max-tools" in capsys.readouterr().err
    else:
        assert main(args) == 1
        assert "--max-tools" in capsys.readouterr().out


def test_config(command, tmp_path, capsys):
    exe, script = shlex.split(command)
    server = {"command": exe, "args": [script, "--clean"]}
    config = tmp_path / "config"
    path = str(tmp_path / "snapshot")
    args = ["config-audit", str(config)]
    config.write_text(json.dumps({"mcpServers": {"a": server, "b": server}}))
    assert main(args + ["--max-tools", "2", "--write-snapshot", path]) == 0
    assert main(args + ["--max-tools", "1"]) == 1
    assert "Tool count exceeded (2 > 1 allowed)" in capsys.readouterr().out
    config.write_text(json.dumps({"mcpServers": {"a": server, "c": server}}))
    assert main(args + ["--snapshot", path, "--json"]) == 1
    changes = json.loads(capsys.readouterr().out)["schema_snapshot"]
    assert changes["added"] == ["c", "c/echo"]
    assert changes["removed"] == ["b", "b/echo"]
