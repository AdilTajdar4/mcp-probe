"""Render the same report for humans and CI."""

import json


def _safe(value):
    return "".join(c if c.isprintable() else "?" for c in str(value))


def _token_columns(row):
    return (
        f"{row['tokens']:>6}  {row.get('description_tokens', 0):>4}  "
        f"{row.get('schema_tokens', 0):>6}"
    )


def _top_tools(report):
    top = report["top_tools"]
    if not top:
        return
    labels = [_safe(f"{row['server']}/{row['tool']}") for row in top]
    width = max(4, *map(len, labels))
    yield ""
    yield "TOP TOOLS"
    yield f"{'TOOL':<{width}}  TOKENS  DESC  SCHEMA    SHARE  BUDGET  STATUS"
    for label, row in zip(labels, top):
        budget = row["budget"] if row["budget"] is not None else "none"
        status = "OVER" if row["over"] else "ok"
        yield (
            f"{label:<{width}}  {_token_columns(row)}  {row['share_pct']:>6.2f}%  "
            f"{budget:>6}  {status}"
        )
    yield ""
    counts = sorted(
        tool["tokens"] for s in report["servers"] for tool in s.get("tools", [])
    )
    if len(counts) < 2:
        return
    largest = counts.pop()
    subject = f"{labels[0]} ({largest} tokens)"
    others = report["tokens"] - largest
    if largest > others:
        group = (
            "the other tool"
            if len(counts) == 1
            else f"the other {len(counts)} tools combined"
        )
        yield f"{subject} costs more than {group} ({others} tokens)"
    else:
        subtotal = k = 0
        for tokens in counts:
            if subtotal + tokens > largest:
                break
            subtotal += tokens
            k += 1
        comparison = "as much as" if subtotal == largest else "at least as much as"
        group = "the leanest tool" if k == 1 else f"the {k} leanest tools combined"
        yield f"{subject} costs {comparison} {group} ({subtotal} tokens)"
    yield ""


def render(report, as_json=False):
    if as_json:
        return json.dumps(report, ensure_ascii=True, allow_nan=False)
    lines = []
    for server in report["servers"]:
        name = _safe(server["name"])
        if "error" in server:
            lines.append(f"{name}  ERROR  {_safe(server['error'])}")
            continue
        lines.append(
            f"{name}  init {server['init_ms']:.2f} ms  resources {server['resources']}"
        )
        width = max([4] + [len(t["name"]) for t in server["tools"]])
        lines.append(f"{'TOOL':<{width}}  TOKENS  DESC  SCHEMA  ISSUES")
        for tool in server["tools"]:
            lines.append(
                f"{_safe(tool['name']):<{width}}  {_token_columns(tool)}  {len(tool['issues']):>6}"
            )
            lines.extend("  - " + _safe(i) for i in tool["issues"])
        for probe in server.get("probes", []):
            detail = f"  {probe['ms']:.2f} ms" if "ms" in probe else ""
            label = _safe(probe["name"]) + " " + probe.get("case", "")
            lines.append(f"{label.rstrip()}  {probe['status']}{detail}")
    if "top_tools" in report:
        lines.extend(_top_tools(report))
    if report.get("schema_snapshot", {}).get("status") == "unchanged":
        count = sum(len(s["tools"]) for s in report["servers"])
        lines.append(f"Schema snapshot unchanged ({count} tools)")
    if "top_tools" in report or "schema_snapshot" in report:
        lines.extend(map(_safe, report["failures"]))
    else:
        lines.extend(report["failures"])
    status = "PASS" if report["ok"] else "FAIL"
    lines.append(
        f"{status}  {report['tokens']} tokens  {report['issues']} issues  "
        f"${report['cost_usd_per_turn']:.6f}/turn"
    )
    return "\n".join(lines)
