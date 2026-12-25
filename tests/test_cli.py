import json
import shlex

from mcp_probe.cli import main


def test_ci_budget_exit_codes(command, capsys):
    args = ["audit", command, "--json"]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    tokens = report["tokens"]
    assert tokens > 0 and report["issues"] == 7
    assert main(args + ["--max-tokens", str(tokens)]) == 0
    assert main(args + ["--max-tokens", str(tokens - 1)]) == 1
    assert main(args + ["--strict-schema"]) == 1
    assert main(["audit", command + " --clean", "--strict-schema"]) == 0


def test_config_audit(command, tmp_path, capsys):
    exe, script = shlex.split(command)
    server = {"command": exe, "args": [script, "--clean"]}
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"mcpServers": {"a": server, "b": server}}))
    args = ["config-audit", str(path), "--json"]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    single = report["servers"][0]["tokens"]
    assert report["tokens"] == 2 * single
    assert main(args + ["--max-tokens", str(single)]) == 1


def test_errors_are_json(capsys):
    assert main(["audit", "does-not-exist-probe secret", "--json"]) == 1
    output = capsys.readouterr().out
    assert not json.loads(output)["ok"] and "secret" not in output
    assert main(["audit", "unused", "--timeout", "nan", "--json"]) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]


def test_fuzz_ci(command, capsys):
    assert main(["fuzz", command, "--safe-only", "--timeout", "0.5", "--json"]) == 1
    probes = json.loads(capsys.readouterr().out)["servers"][0]["probes"]
    assert probes[-1]["status"] == "ok"
    assert {p["status"] for p in probes} >= {"timeout", "malformed_json", "skipped"}
