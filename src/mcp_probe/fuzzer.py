"""Bounded tool probes. Only use with trusted read-only implementations."""

import json
from time import perf_counter

from .inspector import initialize
from .transport import RPCError


def _cases(tool):
    yield "empty", {}
    schema = tool.get("inputSchema")
    props = schema.get("properties") if isinstance(schema, dict) else None
    if isinstance(props, dict) and props:
        key = next(iter(props))
        yield "null", {key: None}
        yield (
            "wrong_type",
            {
                key: []
                if not isinstance(props[key], dict) or props[key].get("type") != "array"
                else {}
            },
        )


def fuzz(factory, tools):
    rows = []
    for tool in tools:
        hints = tool.get("annotations")
        name = tool["name"]
        if (
            not isinstance(hints, dict)
            or hints.get("readOnlyHint") is not True
            or hints.get("destructiveHint") is True
        ):
            rows.append({"name": name, "status": "skipped"})
            continue
        with factory() as client:
            initialize(client)
            for case, arguments in _cases(tool):
                start = perf_counter()
                try:
                    result = client.request(
                        "tools/call", {"name": name, "arguments": arguments}
                    )
                    if not isinstance(result.get("content"), list):
                        status = "invalid_result"
                    else:
                        status = "rejected" if result.get("isError") else "ok"
                except TimeoutError:
                    status = "timeout"
                except json.JSONDecodeError:
                    status = "malformed_json"
                except RPCError as exc:
                    status = "rejected" if exc.code == -32602 else "rpc_error"
                except (OSError, ValueError, EOFError):
                    status = "transport_error"
                rows.append(
                    {
                        "name": name,
                        "case": case,
                        "status": status,
                        "ms": round((perf_counter() - start) * 1000, 2),
                    }
                )
                if status not in ("ok", "rejected"):
                    break
    return rows
