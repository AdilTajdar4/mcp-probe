import pytest

from mcp_probe.analyzer import analyze, estimate_tokens, lint_tool


def test_schema_token_tax_calculation():
    tool = {"name": "echo", "inputSchema": {"type": "object"}}
    assert estimate_tokens(tool) == estimate_tokens(dict(reversed(list(tool.items()))))
    result = analyze([tool, tool], rate=2.5)
    assert result["tokens"] == 2 * estimate_tokens(tool) > 0
    assert result["cost_usd_per_turn"] == pytest.approx(result["tokens"] * 2.5e-6)
    assert estimate_tokens({**tool, "description": "word " * 500}) > result["tokens"]


def test_schema_linter_catches_agent_traps():
    tool = {
        "description": "x" * 1501,
        "inputSchema": {
            "type": "object",
            "properties": {
                "a": {},
                "b": {
                    "description": "Values",
                    "type": "array",
                    "items": {
                        "anyOf": [
                            {"type": "string"},
                            {"type": "number", "title": "Count"},
                        ]
                    },
                },
            },
        },
    }
    issues = lint_tool(tool)
    assert len(issues) == 5
    for text in (
        "1500",
        "additionalProperties:false",
        "missing description",
        "untyped property",
        "items.anyOf[0]",
    ):
        assert any(text in i for i in issues)
