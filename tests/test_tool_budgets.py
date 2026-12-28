import json
import shlex

import pytest

from mcp_probe.cli import main


def run_json(capsys, code, *args):
    assert main([*args, "--json"]) == code
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is (code == 0)
    return report


def write_json(path, config):
    path.write_text(json.dumps(config))
    return str(path)


@pytest.mark.parametrize("limit,code", [(684, 0), (683, 0), (682, 1), (0, 1)])
def test_boundary(command, capsys, limit, code):
    report = run_json(capsys, code, "audit", command, "--max-tool-tokens", str(limit))
    assert report["max_tool_tokens"] == limit
    assert len(report["tool_budget_violations"]) == (7 if limit == 0 else code)
    assert report["top_tools"][0]["over"] is bool(code)


def test_verbose_tool(command, capsys):
    args = ["audit", command, "--max-tokens", "1200", "--max-tool-tokens", "100"]
    report = run_json(capsys, 1, *args)
    assert report["tokens"] < 1200
    violation = {
        "server": "server",
        "tool": "bloated",
        "tokens": 683,
        "description_tokens": 630,
        "schema_tokens": 22,
        "budget": 100,
    }
    assert report["tool_budget_violations"] == [violation]
    assert len(report["failures"]) == 1
    top = report["top_tools"]
    assert [t["tool"] for t in top] == ["bloated", "trap", "echo", "broken", "healthy"]
    assert top[0] == dict(violation, share_pct=63.36, over=True)
    assert main(args) == 1
    text = capsys.readouterr().out
    assert "TOP TOOLS" in text
    assert "63.36%     100  OVER" in text
    assert "costs more than the other 6 tools combined (395 tokens)" in text
    assert "server/bloated (683 tokens > 100 allowed)" in text


def test_both_failures(command, capsys):
    report = run_json(
        capsys, 1, "audit", command, "--max-tokens", "1000", "--max-tool-tokens", "100"
    )
    aggregate, single = report["failures"]
    assert "1078 > 1000" in aggregate
    assert "bloated" in single


@pytest.mark.parametrize(
    "config,flag,expected",
    [
        ({"default": 100, "tools": {"bloated": 683}}, ["--max-tool-tokens", "0"], 100),
        ({"bloated": 683}, ["--max-tool-tokens", "95"], 95),
        ({"tools": {"bloated": 683}}, [], None),
    ],
)
def test_overrides(command, capsys, tmp_path, config, flag, expected):
    path = write_json(tmp_path / "limits.json", config)
    report = run_json(capsys, 0, "audit", command, "--tool-budgets", path, *flag)
    assert report["max_tool_tokens"] == expected
    assert report["top_tools"][0]["budget"] == 683
    assert report["top_tools"][1]["budget"] == expected
    assert report["tool_budget_violations"] == []


def test_scoped_limit(command, capsys, tmp_path):
    exe, script = shlex.split(command)
    server = {"command": exe, "args": [script, "--clean"]}
    path = write_json(tmp_path / "servers", {"mcpServers": {"b": server, "a": server}})
    limits = write_json(tmp_path / "limits", {"echo": 80, "b/echo": 0})
    args = ["config-audit", path, "--tool-budgets", limits]
    report = run_json(capsys, 1, *args)
    assert report["tool_budget_violations"] == [
        {
            "server": "b",
            "tool": "echo",
            "tokens": 80,
            "description_tokens": 7,
            "schema_tokens": 44,
            "budget": 0,
        }
    ]
    assert [t["server"] for t in report["top_tools"]] == ["a", "b"]
    assert report["top_tools"][0]["share_pct"] == 50
    assert "b/echo" in report["failures"][0]
    assert main(args) == 1
    assert "costs as much as the leanest tool (80 tokens)" in capsys.readouterr().out


def test_fuzz(command, capsys, tmp_path):
    path = write_json(tmp_path / "limits", {"tools": {"echo": 79}})
    report = run_json(
        capsys,
        1,
        "fuzz",
        command + " --clean",
        "--max-tool-tokens",
        "80",
        "--tool-budgets",
        path,
    )
    assert report["servers"][0]["probes"]
    assert len(report["failures"]) == 1
    assert report["tool_budget_violations"][0]["budget"] == 79


@pytest.mark.parametrize(
    "content",
    [
        None,
        "{",
        "[]",
        '{"default": -1}',
        '{"default": true}',
        '{"default": null}',
        '{"tools": []}',
        '{"tools": {"echo": false}}',
        '{"echo": 1.5}',
        '{"echo": "80"}',
        '{"echo": -1}',
        '{"tools": {}, "extra": 1}',
    ],
)
def test_invalid_file(tmp_path, capsys, content):
    path = tmp_path / "limits"
    if content is not None:
        path.write_text(content)
    report = run_json(capsys, 1, "audit", "unused", "--tool-budgets", str(path))
    assert "--tool-budgets" in report["failures"][0]
    assert report["servers"] == []


def test_negative(capsys):
    report = run_json(capsys, 1, "audit", "unused", "--max-tool-tokens", "-1")
    assert report["failures"] == ["negative token budget"]


@pytest.mark.parametrize("counts", [[], [0]])
def test_empty_or_zero(monkeypatch, capsys, counts):
    tools = [{"name": "zero", "tokens": n, "issues": []} for n in counts]
    monkeypatch.setattr(
        "mcp_probe.cli._audit",
        lambda *_: {"tools": tools, "tokens": 0, "init_ms": 0, "resources": 0},
    )
    args = ["audit", "unused", "--max-tool-tokens", "0"]
    report = run_json(capsys, 0, *args)
    assert report["tool_budget_violations"] == []
    assert [t["share_pct"] for t in report["top_tools"]] == counts
    assert main(args) == 0
    assert ("TOP TOOLS" in capsys.readouterr().out) == bool(counts)


def test_server_error(capsys):
    assert main(["audit", "missing-probe-executable", "--max-tool-tokens", "0"]) == 1
    assert "TOP TOOLS" not in capsys.readouterr().out


def test_legacy_output(monkeypatch, capsys):
    server = {
        "tools": [{"name": "echo", "tokens": 80, "issues": []}],
        "tokens": 80,
        "issues": 0,
        "cost_usd_per_turn": 0.00008,
        "init_ms": 1,
        "resources": 1,
    }
    monkeypatch.setattr("mcp_probe.cli._audit", lambda *_: server)
    args = ["audit", "unused", "--max-tokens", "80"]
    assert main(args) == 0
    assert capsys.readouterr().out == (
        "server  init 1.00 ms  resources 1\n"
        "TOOL  TOKENS  DESC  SCHEMA  ISSUES\n"
        "echo      80     0       0       0\n"
        "PASS  80 tokens  0 issues  $0.000080/turn\n"
    )
    assert main(args + ["--json"]) == 0
    expected = {
        "servers": [{"name": "server", **server}],
        "tokens": 80,
        "issues": 0,
        "failures": [],
        "cost_usd_per_turn": 0.00008,
        "ok": True,
    }
    assert capsys.readouterr().out == json.dumps(expected) + "\n"


def test_unranked_overage(command, capsys, tmp_path):
    path = write_json(tmp_path / "limits", {"write": 46})
    report = run_json(capsys, 1, "audit", command, "--tool-budgets", path)
    assert report["tool_budget_violations"] == [
        {
            "server": "server",
            "tool": "write",
            "tokens": 47,
            "description_tokens": 7,
            "schema_tokens": 22,
            "budget": 46,
        }
    ]
    assert all(t["budget"] is None and not t["over"] for t in report["top_tools"])


@pytest.mark.parametrize(
    "largest,comparison", [(5, "as much as"), (6, "at least as much as")]
)
def test_leanest_comparison(monkeypatch, capsys, largest, comparison):
    tools = [
        {"name": name, "tokens": tokens, "issues": []}
        for name, tokens in [("big", largest), ("a", 3), ("b", 4), ("c", 2)]
    ]
    server = {"tools": tools, "tokens": largest + 9, "init_ms": 0, "resources": 0}
    monkeypatch.setattr("mcp_probe.cli._audit", lambda *_: server)
    assert main(["audit", "unused", "--max-tool-tokens", "6"]) == 0
    assert (
        f"costs {comparison} the 2 leanest tools combined (5 tokens)"
        in capsys.readouterr().out
    )
