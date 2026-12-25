"""MCP lifecycle and paginated catalog discovery."""

from time import perf_counter

from .transport import ProtocolError


def initialize(client):
    start = perf_counter()
    info = client.request(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "mcp-probe", "version": "0.1.0"},
        },
    )
    version = info.get("protocolVersion")
    if version not in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
        raise ProtocolError("unsupported MCP version")
    client.headers["MCP-Protocol-Version"] = version
    client.request("notifications/initialized", notify=True)
    return info, round((perf_counter() - start) * 1000, 2)


def _list(client, kind):
    items, seen, params = [], set(), {}
    for _ in range(100):
        page = client.request(kind + "/list", params)
        batch = page.get(kind)
        if not isinstance(batch, list) or not all(isinstance(x, dict) for x in batch):
            raise ProtocolError(f"invalid {kind} list")
        items.extend(batch)
        cursor = page.get("nextCursor")
        if cursor is None:
            return items
        if not isinstance(cursor, str) or cursor in seen:
            raise ProtocolError("invalid pagination cursor")
        seen.add(cursor)
        params = {"cursor": cursor}
    raise ProtocolError("pagination limit exceeded")


def inspect_server(client):
    info, latency = initialize(client)
    caps = info.get("capabilities", {})
    if not isinstance(caps, dict):
        raise ProtocolError("invalid capabilities")
    tools = _list(client, "tools") if "tools" in caps else []
    names = [t.get("name") for t in tools]
    if not all(isinstance(n, str) and n for n in names) or len(set(names)) != len(
        names
    ):
        raise ProtocolError("invalid or duplicate tool name")
    return {
        "init_ms": latency,
        "tools": tools,
        "resources": _list(client, "resources") if "resources" in caps else [],
    }
