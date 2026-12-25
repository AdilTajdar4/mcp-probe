"""Standalone stdio MCP fixture. No SDK required."""

import json
import sys
import time


def tool(name, description="Read a value."):
    return {
        "name": name,
        "description": description,
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
    }


echo = tool("echo")
echo["inputSchema"]["properties"]["text"] = {
    "type": "string",
    "description": "Text to echo.",
}
trap = tool("trap", "")
trap["inputSchema"] = {
    "type": "object",
    "properties": {
        "query": {},
        "filter": {
            "type": "array",
            "description": "Filters.",
            "items": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        },
    },
}
write = tool("write")
del write["annotations"]
tools = (
    [echo]
    if "--clean" in sys.argv
    else [
        echo,
        tool("bloated", "Long description. " * 90),
        trap,
        tool("slow"),
        tool("broken"),
        write,
        tool("healthy"),
    ]
)
ready = False
for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    if method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": "mock", "version": "1"},
        }
    elif method == "notifications/initialized":
        ready = True
        continue
    elif ready and method == "tools/list":
        result = (
            {"tools": tools[2:]}
            if request["params"]
            else {"tools": tools[:2], "nextCursor": "2"}
        )
    elif ready and method == "resources/list":
        result = {"resources": [{"name": "sample", "uri": "mock://sample"}]}
    elif ready and method == "tools/call":
        name = request["params"]["name"]
        if name == "slow":
            time.sleep(30)
        if name == "broken":
            print("{invalid", flush=True)
            continue
        if name == "write":
            raise RuntimeError("unsafe call")
        result = {"content": [{"type": "text", "text": "ok"}]}
    else:
        raise RuntimeError(method)
    print(
        json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}),
        flush=True,
    )
