"""Keep the calculator in docs/index.html in step with the Python analyzer."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from mcp_probe.analyzer import analyze

PAGE = Path(__file__).parents[1] / "docs" / "index.html"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")

ODD_TOOLS = [
    {"name": "bare"},
    {"name": "blank", "description": " \n", "inputSchema": {}},
    {"name": "long", "description": "é" * 1500, "inputSchema": {"type": "object"}},
    {"name": "longer", "description": "é" * 1501, "inputSchema": {"type": "string"}},
    {
        "name": "nested",
        "description": 'Ünïcode 中文 😀 _x_ \u2028 a\tb \\ " / 1.5',
        "inputSchema": {
            "type": "object",
            "additionalProperties": {"type": "object"},
            "$defs": {"d": {"properties": {}}},
            "definitions": None,
            "patternProperties": {"^x": 3},
            "properties": {
                "10": {"type": []},
                "a": {"anyOf": [{"title": ""}, {"title": "T"}, 4]},
                "b": {"enum": []},
                "c": {"type": ["string", "null"], "items": {"allOf": {}}},
                "\U0001f600": {"const": None},
                "\uffff": {"prefixItems": [{"type": "object"}], "not": {}},
            },
            "if": {"oneOf": [{}]},
        },
    },
]


def script(block):
    page = PAGE.read_text(encoding="utf-8")
    return re.search(rf'<script[^>]*id="{block}">(.*?)</script>', page, re.DOTALL)[1]


def node(body, data):
    done = subprocess.run(
        [
            NODE,
            "-e",
            (
                f"{script('core')}\nconst input = JSON.parse("
                f"require('fs').readFileSync(0, 'utf8'));\n"
                f"process.stdout.write(JSON.stringify({body}));"
            ),
        ],
        input=json.dumps(data),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)


def test_matches_cli_on_presets_and_odd_schemas():
    presets = json.loads(script("preset-data"))
    assert [len(p["tools"]) for p in presets] == [18, 48, 69]
    for tools in [ODD_TOOLS, *(p["tools"] for p in presets)]:
        ours = node("Core.analyze(input)", tools)
        theirs = analyze(tools)
        assert (ours["cli"], ours["issues"]) == (theirs["tokens"], theirs["issues"])
        for row, expected in zip(ours["rows"], theirs["tools"]):
            assert row["cli"] == expected["tokens"]
            assert sorted(row["issues"]) == sorted(expected["issues"])


def test_accepts_common_shapes():
    schema = {"type": "object"}
    tool = {"name": "a", "description": "d", "inputSchema": schema}
    shapes = [
        {"jsonrpc": "2.0", "id": 1, "result": {"tools": [tool]}},
        {"tools": [tool]},
        [tool],
        [{"name": "a", "description": "d", "input_schema": schema}],
        [
            {
                "type": "function",
                "function": {"name": "a", "description": "d", "parameters": schema},
            }
        ],
    ]
    for shape in shapes:
        got = node("Core.parse(JSON.stringify(input)).tools", shape)
        assert got == [tool]


@pytest.mark.parametrize(
    "bad", ["{", "{}", "[]", "[1]", '[{"x": 1}]', "null", '{"error": {"code": 1}}']
)
def test_rejects_other_input(bad):
    body = (
        "(() => { try { Core.parse(input); return null; } "
        "catch (e) { return e.message; } })()"
    )
    assert node(body, bad)


def test_cost():
    price = {"input": 4, "write": 5, "read": 0.2}
    assert node("Core.cost(1e6, 10, input, false)", price) == 40
    assert node("Core.cost(1e6, 10, input, true)", price) == pytest.approx(6.8)
    assert node("Core.cost(1e6, 1, input, true)", price) == 5


def test_page_needs_nothing_external():
    page = PAGE.read_text(encoding="utf-8")
    markup = page.split('<script type="application/json"')[0]
    assert "default-src 'none'" in markup
    assert not re.search(r"<script[^>]+src=|<link[^>]+stylesheet|@import|url\(", markup)
