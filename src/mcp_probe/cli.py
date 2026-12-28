"""Command line interface and aggregate CI gates."""

import argparse
import json
import sys
from functools import partial
from pathlib import Path

from .analyzer import analyze, tool_budget_report
from .fuzzer import fuzz
from .inspector import inspect_server
from .reporter import render
from .snapshot import check_snapshot, server_snapshot
from .transport import Client, ProtocolError


def _mapping(value):
    if not isinstance(value, dict) or not all(
        isinstance(v, str) for v in value.values()
    ):
        raise ValueError("expected string mapping")
    return value


def _tool_budgets(path, default):
    if path is None:
        return default, {}
    try:
        config = json.loads(Path(path).expanduser().read_text(encoding="utf8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"cannot read --tool-budgets: {exc}") from exc
    if not isinstance(config, dict):
        raise TypeError("--tool-budgets expects a JSON object")
    if "default" in config or "tools" in config:
        if config.keys() - {"default", "tools"}:
            raise ValueError("unexpected key in --tool-budgets")
        if "default" in config:
            default = config["default"]
            if type(default) is not int or default < 0:
                raise ValueError(
                    "--tool-budgets default must be a non-negative integer"
                )
        config = config.get("tools", {})
    if not isinstance(config, dict) or any(
        type(value) is not int or value < 0 for value in config.values()
    ):
        raise ValueError(
            "--tool-budgets expects tool names mapped to non-negative integers"
        )
    return default, config


def _targets(args):
    if args.command != "config-audit":
        headers = {}
        for item in args.header:
            key, sep, value = item.partition(":")
            if not key.strip() or not sep:
                raise ValueError("expected --header 'Name: value'")
            headers[key.strip()] = value.strip()
        yield "server", partial(Client, args.target, args.timeout, headers)
        return
    config = json.loads(Path(args.target).expanduser().read_text(encoding="utf8"))
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    if not isinstance(servers, dict) or not servers:
        raise ValueError("expected nonempty mcpServers object")
    for name, entry in servers.items():
        if not isinstance(entry, dict):
            raise TypeError("invalid server entry")
        if "url" in entry:
            target = entry["url"]
            if not isinstance(target, str) or not target.startswith(
                ("https://", "http://")
            ):
                raise ValueError("invalid server URL")
        else:
            command, argv = entry.get("command"), entry.get("args", [])
            if (
                not isinstance(command, str)
                or not command
                or not isinstance(argv, list)
            ):
                raise ValueError("invalid command or args")
            if not all(isinstance(s, str) for s in argv):
                raise ValueError("expected string arguments")
            target = [command, *argv]
        yield (
            name,
            partial(
                Client,
                target,
                args.timeout,
                _mapping(entry.get("headers", {})),
                _mapping(entry.get("env", {})),
            ),
        )


def _audit(factory, args, name, snapshots):
    with factory() as client:
        catalog = inspect_server(client)
    result = analyze(catalog["tools"], args.usd_per_million, args.tiktoken)
    result.update(init_ms=catalog["init_ms"], resources=len(catalog["resources"]))
    if args.command == "fuzz":
        result["probes"] = fuzz(factory, catalog["tools"])
    if snapshots is not None:
        snapshots[name] = server_snapshot(catalog["tools"])
    return result


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(1, f"{self.prog}: {message}\n")


def main(argv=None):
    parser = Parser(prog="mcp-probe")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("audit", "config-audit", "fuzz"):
        p = sub.add_parser(cmd)
        p.add_argument(
            "target",
            help="config path" if cmd == "config-audit" else "quoted command or URL",
        )
        p.add_argument(
            "--timeout", type=float, default=5, help="seconds per RPC (default 5)"
        )
        p.add_argument("--max-tokens", type=int)
        p.add_argument(
            "--max-tool-tokens", type=int, help="default token limit per tool"
        )
        p.add_argument("--tool-budgets", metavar="PATH", help="JSON tool budget file")
        p.add_argument("--max-tools", type=int, help="maximum total tool count")
        p.add_argument(
            "--snapshot",
            metavar="PATH",
            help="compare tool definitions with a saved snapshot",
        )
        p.add_argument(
            "--write-snapshot", metavar="PATH", help="save tool definition fingerprints"
        )
        p.add_argument("--strict-schema", action="store_true")
        p.add_argument("--json", action="store_true")
        p.add_argument("--usd-per-million", type=float, default=1.0)
        p.add_argument("--tiktoken", action="store_true", help="use o200k_base")
        if cmd != "config-audit":
            p.add_argument("--header", action="append", default=[])
        if cmd == "fuzz":
            p.add_argument(
                "--safe-only",
                action="store_true",
                help="read-only hints required (always enabled)",
            )
    args = parser.parse_args(argv)
    servers, failures = [], []
    snapshots = (
        {} if args.snapshot is not None or args.write_snapshot is not None else None
    )
    default, overrides = None, {}
    try:
        if args.max_tools is not None and args.max_tools < 1:
            raise ValueError("--max-tools must be at least 1")
        if not 0 < args.timeout <= 86400 or not 0 <= args.usd_per_million <= 1e12:
            raise ValueError("invalid timeout or price")
        if any(
            limit is not None and limit < 0
            for limit in (args.max_tokens, args.max_tool_tokens)
        ):
            raise ValueError("negative token budget")
        default, overrides = _tool_budgets(args.tool_budgets, args.max_tool_tokens)
        for name, factory in _targets(args):
            try:
                servers.append({"name": name, **_audit(factory, args, name, snapshots)})
            except (
                OSError,
                ValueError,
                RecursionError,
                OverflowError,
                EOFError,
            ) as exc:
                # Avoid leaking command arguments, URLs and credentials in CI.
                detail = type(exc).__name__
                if isinstance(exc, (ProtocolError, TimeoutError, FileNotFoundError)):
                    detail = (
                        str(exc)
                        if not isinstance(exc, FileNotFoundError)
                        else "command not found"
                    )
                elif isinstance(exc, ValueError) and str(exc).startswith(
                    "install mcp-probe"
                ):
                    detail = str(exc)
                servers.append({"name": name, "error": detail})
    except (OSError, ValueError, TypeError) as exc:
        failures.append(str(exc))
    extra = {}
    if snapshots is not None:
        complete = not failures and all("error" not in s for s in servers)
        extra["schema_snapshot"] = check_snapshot(
            snapshots, args.snapshot, args.write_snapshot, complete, failures
        )
    if args.max_tools is not None:
        count = sum(len(s.get("tools", [])) for s in servers)
        extra.update(tool_count=count, max_tools=args.max_tools)
        if count > args.max_tools:
            failures.append(f"Tool count exceeded ({count} > {args.max_tools} allowed)")
    total = sum(s.get("tokens", 0) for s in servers)
    issues = sum(s.get("issues", 0) for s in servers)
    if args.max_tokens is not None and total > args.max_tokens:
        failures.append(f"Token budget exceeded ({total} > {args.max_tokens})")
    if args.strict_schema and issues:
        failures.append("Schema checks failed")
    if any(
        p["status"] not in ("ok", "rejected", "skipped")
        for s in servers
        for p in s.get("probes", [])
    ):
        failures.append("Tool probe failed")
    budgets = {}
    if args.max_tool_tokens is not None or args.tool_budgets is not None:
        budgets = tool_budget_report(
            servers, total, default, overrides, scoped=args.command == "config-audit"
        )
        for violation in budgets["tool_budget_violations"]:
            failures.append(
                f"Tool token budget exceeded for {violation['server']}/{violation['tool']} "
                f"({violation['tokens']} tokens > {violation['budget']} allowed)"
            )
    report = {
        "servers": servers,
        **budgets,
        **extra,
        "tokens": total,
        "issues": issues,
        "failures": failures,
        "cost_usd_per_turn": sum(s.get("cost_usd_per_turn", 0) for s in servers),
        "ok": not failures and all("error" not in s for s in servers),
    }
    print(render(report, args.json))
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
