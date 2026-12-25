"""Estimate the compact tool catalog cost and identify common schema traps."""

import json
import re
from functools import lru_cache

PIECES = re.compile(r"\w+|[^\w\s]+|\s+")


@lru_cache(maxsize=1)
def _encoding():
    try:
        import tiktoken
    except ImportError:
        raise ValueError("install mcp-probe[tokens] for --tiktoken") from None
    return tiktoken.get_encoding("o200k_base")


def estimate_tokens(tool, exact=False):
    text = json.dumps(tool, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if exact:
        return len(_encoding().encode_ordinary(text))
    # Approximate BPE pre-tokenization and short punctuation merges.
    total = 0
    for match in PIECES.finditer(text):
        part = match[0]
        width = 4 if part[0].isalnum() or part[0].isspace() else 2
        total += (len(part.encode()) + width - 1) // width
    return total


def lint_tool(tool):
    issues = []

    def description(node, path, required=True):
        value = node.get("description")
        if not isinstance(value, str) or not value.strip():
            if required:
                issues.append(f"{path}: missing description")
        elif len(value) > 1500:
            issues.append(f"{path}: description exceeds 1500 characters")

    def walk(node, path, prop=False):
        if not isinstance(node, dict):
            issues.append(f"{path}: expected schema object")
            return
        description(node, path, prop)
        if (
            prop
            and not node.get("type")
            and not any(
                key in node
                for key in ("$ref", "anyOf", "oneOf", "allOf", "const", "enum")
            )
        ):
            issues.append(f"{path}: untyped property")
        if (node.get("type") == "object" or "properties" in node) and node.get(
            "additionalProperties"
        ) is not False:
            issues.append(f"{path}: missing additionalProperties:false")
        for key in ("properties", "$defs", "definitions", "patternProperties"):
            children = node.get(key, {})
            if not isinstance(children, dict):
                issues.append(f"{path}.{key}: expected object")
                continue
            for name, child in children.items():
                walk(child, f"{path}.{key}.{name}", key == "properties")
        for key in ("items", "not", "if", "then", "else", "additionalProperties"):
            if isinstance(node.get(key), dict):
                walk(node[key], f"{path}.{key}")
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            branches = node.get(key, [])
            if not isinstance(branches, list):
                issues.append(f"{path}.{key}: expected array")
                continue
            for i, branch in enumerate(branches):
                loc = f"{path}.{key}[{i}]"
                if (
                    key == "anyOf"
                    and isinstance(branch, dict)
                    and not branch.get("title")
                ):
                    issues.append(f"{loc}: anyOf branch missing title")
                walk(branch, loc)

    description(tool, "tool")
    schema = tool.get("inputSchema")
    if isinstance(schema, dict) and schema.get("type") != "object":
        issues.append("inputSchema: expected type object")
    walk(schema, "inputSchema")
    return issues


def analyze(tools, rate=1.0, exact=False):
    rows = [
        {"name": t["name"], "tokens": estimate_tokens(t, exact), "issues": lint_tool(t)}
        for t in tools
    ]
    total = sum(row["tokens"] for row in rows)
    return {
        "tools": rows,
        "tokens": total,
        "cost_usd_per_turn": total * rate / 1e6,
        "issues": sum(len(row["issues"]) for row in rows),
    }
