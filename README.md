# mcp-probe

Measure how much context your MCP tools use before an agent calls one. Inspect a server's tool catalog, find ambiguous schemas, and put a token budget in CI.

Python 3.10+ · No runtime dependencies · [MIT](LICENSE)

## Try it locally

From the repository root, in a virtual environment, run

```sh
python -m pip install -e .
mcp-probe audit "python3 tests/fixtures/mock_mcp_server.py"
```

This is output from the included fixture. Timing varies.

```text
server  init 22.56 ms  resources 1
TOOL     TOKENS  DESC  SCHEMA  ISSUES
echo         80     7      44       0
bloated     683   630      22       1
  - tool: description exceeds 1500 characters
trap         92     0      63       6
  - tool: missing description
  - inputSchema: missing additionalProperties:false
  - inputSchema.properties.query: missing description
  - inputSchema.properties.query: untyped property
  - inputSchema.properties.filter.items.anyOf[0]: anyOf branch missing title
  - inputSchema.properties.filter.items.anyOf[1]: anyOf branch missing title
slow         58     7      22       0
broken       59     7      22       0
write        47     7      22       0
healthy      59     7      22       0
PASS  1078 tokens  7 issues  $0.001078/turn
```

The seven findings are warnings by default. Add `--strict-schema` to fail on any finding. Try `--max-tokens 1000` to see a budget failure.

## Audit a server

```sh
mcp-probe audit "python my_server.py" --max-tokens 4000 --strict-schema --json
mcp-probe audit https://mcp.example.com/mcp --header "Authorization: Bearer $TOKEN"
mcp-probe audit https://mcp.example.com/sse --timeout 10
```

Quote the whole stdio command. The CLI splits it with shell-style quoting and starts the executable directly. HTTP endpoints accept JSON or streamed SSE responses. Paths ending in `/sse` use legacy GET plus same-origin POST. Repeat `--header` for additional headers. Avoid putting sensitive credentials in process arguments on shared machines.

The audit times initialization through the initialized notification, then follows advertised tool and resource lists, up to 100 pages each. It never calls tools or reads resource contents. The default deadline is five seconds per RPC. Keep stdout on stdio servers reserved for JSON-RPC.

### What counts toward the budget?

Each tool's full definition is serialized as compact, sorted JSON. The default deterministic estimate splits words, punctuation and whitespace into runs and approximates BPE merges by byte length. For reproducible comparisons, keep the estimator fixed across builds.

```sh
python -m pip install -e '.[tokens]'
mcp-probe audit "python my_server.py" --tiktoken --usd-per-million 2.50
```

The optional mode counts the same strings with `o200k_base`. First use may download encoding data. Cost assumes that every turn sends the full catalog once, at an illustrative default of $1 per million input tokens. Provider wrappers, caching, resource contents and tool results are excluded.

The linter flags missing tool and property descriptions, descriptions over 1,500 characters, untyped properties, untitled `anyOf` branches and objects missing `additionalProperties: false`. These are agent usability checks. Some findings are valid JSON Schema.

## Description and schema tokens

`DESC` counts the top-level description. `SCHEMA` counts the compact, sorted `inputSchema`, including property descriptions. Both use the same estimator as `TOKENS`. The full definition also includes the tool name, annotations and JSON syntax, so the columns needn’t add up. For example, shortening the description is the biggest opportunity for `bloated` at 630 of 683 tokens.

JSON includes `description_tokens` and `schema_tokens` on each tool, including ranked tools and budget violations.

## Per-tool token budgets

Use `--max-tool-tokens` on `audit`, `config-audit` or `fuzz` to limit each tool independently. The fixture fits the 1,200-token catalog budget but exits 1 because `bloated` exceeds 100 tokens. Timing varies.

```sh
mcp-probe audit "python3 tests/fixtures/mock_mcp_server.py" --max-tokens 1200 --max-tool-tokens 100
```

```text
server  init 20.52 ms  resources 1
TOOL     TOKENS  DESC  SCHEMA  ISSUES
echo         80     7      44       0
bloated     683   630      22       1
  - tool: description exceeds 1500 characters
trap         92     0      63       6
  - tool: missing description
  - inputSchema: missing additionalProperties:false
  - inputSchema.properties.query: missing description
  - inputSchema.properties.query: untyped property
  - inputSchema.properties.filter.items.anyOf[0]: anyOf branch missing title
  - inputSchema.properties.filter.items.anyOf[1]: anyOf branch missing title
slow         58     7      22       0
broken       59     7      22       0
write        47     7      22       0
healthy      59     7      22       0

TOP TOOLS
TOOL            TOKENS  DESC  SCHEMA    SHARE  BUDGET  STATUS
server/bloated     683   630      22   63.36%     100  OVER
server/trap         92     0      63    8.53%     100  ok
server/echo         80     7      44    7.42%     100  ok
server/broken       59     7      22    5.47%     100  ok
server/healthy      59     7      22    5.47%     100  ok

server/bloated (683 tokens) costs more than the other 6 tools combined (395 tokens)

Tool token budget exceeded for server/bloated (683 tokens > 100 allowed)
FAIL  1078 tokens  7 issues  $0.001078/turn
```

To allow an exception, save this as `budgets.json`. Limits are non-negative integers. Equality passes.

```json
{"default": 100, "tools": {"bloated": 683, "demo/echo": 80}}
```

```sh
mcp-probe audit "python3 tests/fixtures/mock_mcp_server.py" --tool-budgets budgets.json --json
```

For `config-audit`, a `server/tool` limit takes precedence over a tool name. A tool limit overrides the file default. A flat map like `{"bloated": 683}` also works. Without a file default, unmatched tools use `--max-tool-tokens` if supplied and otherwise have no limit.

With either flag, JSON adds `max_tool_tokens` (effective default or `null`), `tool_budget_violations` (all overages) and `top_tools` (up to five tools ranked by tokens, with catalog share, budget and overage status).

## Schema snapshots in CI

A one-character edit can invalidate a prompt cache even if the token count stays the same. Save a baseline locally, review it alongside your code, then compare against it in CI.

```sh
mcp-probe audit "python3 tests/fixtures/mock_mcp_server.py" --write-snapshot tools.json
mcp-probe audit "python3 tests/fixtures/mock_mcp_server.py" --snapshot tools.json
```

Snapshots store names and SHA-256 hashes of full tool definitions. Tool order and JSON key order don’t matter. Additions, removals and edits exit 1. With `config-audit`, the report also lists added and removed servers. If any server fails, the CLI leaves the baseline untouched.

Both flags work on `audit`, `config-audit` and `fuzz`. When you use both flags, the CLI writes only if the baseline is readable and the catalog is unchanged. To accept a reviewed change, run `--write-snapshot` alone. JSON reports the status, changes and overall fingerprint under `schema_snapshot`.

## Tool-count cap

```sh
mcp-probe config-audit servers.json --max-tools 20 --max-tokens 6000
```

`--max-tools` accepts a positive integer on all three commands. This example allows 20 tools across all servers and fails at 21, even if the catalog fits the token budget. JSON adds `tool_count` and `max_tools`. If a server fails, the count covers only successful audits.

## Probe read-only tools

```sh
mcp-probe fuzz "python tests/fixtures/mock_mcp_server.py" --safe-only --timeout 0.5
```

**Use trusted servers and test credentials.** Fuzzing makes real calls. Safety relies on server annotations. The CLI always requires `readOnlyHint: true` and skips tools marked destructive, even without `--safe-only`. A timeout cannot undo remote work.

Each eligible tool gets a fresh session. Cases include empty arguments and, when available, null and a mismatched container for the first property. An invalid-params response or tool-reported error counts as a handled rejection. A timeout or corrupt reply stops that tool's cases. The fixture deliberately fails both ways and exits 1.

## Check a whole configuration

```sh
mcp-probe config-audit ~/.claude.json --max-tokens 6000 --json
```

Supply JSON with a top-level `mcpServers` map. Only open trusted configurations because their commands execute locally with your environment. Relative paths resolve from your working directory.

```json
{
  "mcpServers": {
    "demo": {
      "command": "python",
      "args": ["tests/fixtures/mock_mcp_server.py", "--clean"],
      "env": {}
    },
    "remote": {"url": "https://mcp.example.com/mcp", "headers": {}}
  }
}
```

The budget applies to the sum across servers. A failed server makes the run fail even when the available results fit the budget.

## CI

Exit **0** means all enabled gates passed. Exit **1** means an error, failed probe, exceeded budget or tool cap, changed snapshot or strict schema finding. Equality with the budget passes. With `--json`, read `ok`, `tokens`, `issues`, `cost_usd_per_turn`, `failures` and `servers`. Individual server failures appear under `servers[].error`.

Add these GitHub Actions steps after checkout and Python setup. Replace the fixture command with your server.

```yaml
- run: python -m pip install -e .
- run: mcp-probe audit "python tests/fixtures/mock_mcp_server.py --clean" --max-tokens 100 --max-tool-tokens 80 --strict-schema --json
```

For development, install `python -m pip install -e '.[test]'` and run `pytest -q -W error`. Integration tests use loopback sockets. See the [full workflow](.github/workflows/ci.yml).

[LinkedIn](https://www.linkedin.com/in/adil-tajdar-521b91241) · [GitHub](https://github.com/AdilTajdar4) · [Kaggle](https://www.kaggle.com/adiltajdar)
