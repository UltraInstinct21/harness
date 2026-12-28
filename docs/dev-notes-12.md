# Dev Notes 12 — MCP integration

[Stage 11](dev-notes-11.md) added hooks, custom Python tools, and Markdown
skills. Stage 12 integrates the **Model Context Protocol (MCP)** over `stdio`
using the official `mcp` Python SDK so Harness can discover and invoke tools
from external server processes through the exact same `ToolRegistry` and
`PermissionPolicy` pipeline as built-in tools.

## Configuring MCP servers

Define stdio MCP servers under `[mcp_servers.<name>]` in your trusted user
config (`~/.config/harness/config.toml` on Linux,
`~/Library/Application Support/harness/config.toml` on macOS, or
`%APPDATA%\harness\config.toml` on Windows):

```toml
[mcp_servers.docs]
command = "uvx"
args = ["some-docs-mcp-server"]
env = { DOCS_TOKEN = "optional-token" }
timeout = 30.0
enabled = true

[permissions.tool_overrides]
# Optional: allow a specific read-only MCP tool without prompting in workspace mode
"mcp__docs__search" = "allow"
```

In interactive mode, run `/mcp` to inspect connected servers, their discovered
namespaced tools, and any startup errors.

## Architecture and separation of layers

1. **LLM tool calling vs. `ToolRegistry` vs. MCP:** The model never speaks
   MCP directly. [McpManager](../src/harness/mcp/client.py) spawns configured
   servers, runs the JSON-RPC `initialize` handshake and paginated `tools/list`,
   and wraps each remote tool as a regular `Tool` inside `ToolRegistry`.
2. **Raw JSON Schema pass-through:** [Tool](../src/harness/tools/base.py)
   accepts an optional `input_schema` alongside `RawToolArgs` so an MCP
   server's JSON Schema reaches the LLM verbatim while `ToolRegistry.execute`
   still enforces permissions, hooks, timeouts, output truncation, and error
   normalization.
3. **Result normalization:** `normalize_mcp_result` converts MCP v2 content
   blocks (`TextContent`, `ImageContent`, `AudioContent`, `ResourceLink`,
   `EmbeddedResource`, and `structured_content`) into `ToolOutput` and maps
   both `is_error=True` tool responses and JSON-RPC `MCPError` / transport
   failures into recoverable `ToolResultBlock(is_error=True)` results.
4. **Process & stderr isolation:** Each server runs inside its own
   `AsyncExitStack`. Child `stderr` is redirected away from the terminal by
   default so server logs never corrupt the full-screen TUI or fill a pipe
   buffer. Failing servers are recorded without preventing other servers or the
   CLI from starting, and `await mcp_manager.aclose()` closes every subprocess
   cleanly on exit.

## Deterministic tool namespacing

`namespace_mcp_tool(server_name, tool_name)` in
[src/harness/mcp/client.py](../src/harness/mcp/client.py) prevents collisions
with built-in tools (such as `read_file`) and across multiple MCP servers while
respecting OpenAI and Anthropic's `^[a-zA-Z0-9_-]{1,64}$` constraint:

- Clean names map to `mcp__<server>__<tool>` (e.g. `mcp__github__create_issue`).
- Names requiring character sanitization or exceeding 64 characters are
  truncated and suffixed with an 8-character SHA-256 digest of
  `"<server>\0<tool>"` so names stay deterministic across restarts and safe to
  reference in `[permissions.tool_overrides]`.

## Security boundaries

- **Untrusted repositories cannot spawn servers:** `mcp_servers` is blocked in
  `<workspace>/.harness.toml` by [config.py](../src/harness/config.py) with an
  explicit warning.
- **No permission bypass:** MCP tools are never added to
  `DEFAULT_READ_ONLY_TOOLS` or `DEFAULT_WORKSPACE_WRITE_TOOLS`. They are denied
  in `read_only` mode and require user approval in `ask`/`workspace` modes
  unless explicitly allowed in trusted user configuration.
- **Subprocess environment hygiene:** `sanitize_mcp_env` passes only a minimal
  baseline environment (`PATH`, `HOME`, `LANG`, etc.) plus the server's
  explicit `env` table—host provider keys (`OPENAI_API_KEY`,
  `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, etc.) are never inherited by
  default.

## Walk through namespacing and env isolation

Run this snippet from the repository root with `uv run python`:

```python
from harness import namespace_mcp_tool, sanitize_mcp_env

print(namespace_mcp_tool("github", "create_issue"))
print(namespace_mcp_tool("my.server", "a/b"), "vs", namespace_mcp_tool("my.server", "a:b"))

env = sanitize_mcp_env(
    {"CUSTOM_TOKEN": "scoped-secret"},
    base_env={"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-host-secret"},
)
assert "OPENAI_API_KEY" not in env
assert env["CUSTOM_TOKEN"] == "scoped-secret"
print("Sanitized env keys:", sorted(env.keys()))
```

## Verification

Run the Stage 12 tests (including a real stdio `MCPServer` subprocess test) and
full repository checks:

```bash
uv run pytest tests/test_stage12.py
uv run pytest
uv run ruff check .
```

[tests/test_stage12.py](../tests/test_stage12.py) verifies deterministic
namespacing and collision prevention, host secret stripping, blocking
`mcp_servers` in untrusted `.harness.toml`, MCP content-block normalization,
real stdio server discovery/invocation/error handling, `PermissionPolicy`
enforcement on MCP tools, `/mcp` output, broken-server isolation, and CLI
end-to-end execution.
