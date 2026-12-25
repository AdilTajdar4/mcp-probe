"""Render the same report for humans and CI."""

import json


def _safe(value):
    return "".join(c if c.isprintable() else "?" for c in str(value))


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
        lines.append(f"{'TOOL':<{width}}  TOKENS  ISSUES")
        for tool in server["tools"]:
            lines.append(
                f"{_safe(tool['name']):<{width}}  {tool['tokens']:>6}  {len(tool['issues']):>6}"
            )
            lines.extend("  - " + _safe(i) for i in tool["issues"])
        for probe in server.get("probes", []):
            detail = f"  {probe['ms']:.2f} ms" if "ms" in probe else ""
            label = _safe(probe["name"]) + " " + probe.get("case", "")
            lines.append(f"{label.rstrip()}  {probe['status']}{detail}")
    lines.extend(report["failures"])
    status = "PASS" if report["ok"] else "FAIL"
    lines.append(
        f"{status}  {report['tokens']} tokens  {report['issues']} issues  "
        f"${report['cost_usd_per_turn']:.6f}/turn"
    )
    return "\n".join(lines)
