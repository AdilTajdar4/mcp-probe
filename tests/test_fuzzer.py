from mcp_probe.fuzzer import fuzz
from mcp_probe.inspector import inspect_server
from mcp_probe.transport import Client


def test_fuzzer_handles_timeout_and_malformed_json(command):
    processes = []

    def factory():
        client = Client(command, timeout=0.5)
        processes.append(client.proc)
        return client

    with factory() as client:
        tools = inspect_server(client)["tools"]
    rows = fuzz(factory, tools)
    statuses = {r["name"]: r["status"] for r in rows}
    assert statuses["slow"] == "timeout"
    assert statuses["broken"] == "malformed_json"
    assert statuses["healthy"] == "ok"
    assert statuses["write"] == "skipped"
    assert len([r for r in rows if r["name"] == "echo"]) == 3
    assert all(p.returncode is not None for p in processes)
