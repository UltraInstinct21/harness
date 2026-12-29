# Lesson 15 — External Tools with MCP

- **Unit:** V. Extensions and Protocols
- **Driving question:** Which `read_file` did the model call?
- **Interactive site:** `https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-14-mcp`
- **Reference code (reveal only after attempt):** `src/rath_cli/mcp/client.py` (`namespace_mcp_tool`, `sanitize_mcp_env`, `McpManager`)

## Learning Objectives
- Explain what the **Model Context Protocol (MCP)** solves: discovering and invoking tools hosted in external processes over a standard protocol (e.g., stdio JSON-RPC).
- Implement **deterministic tool namespacing** (`mcp__<server>__<tool>`) and translate back to the server's short `remote_name` at dispatch time.
- Enforce MCP **trust boundaries**: separate permissions from local tools, user-config-only server launch, and sanitized child environment variables.

## Prerequisites
- Lesson 14 completed (ToolRegistry + permissions + hooks).

## 1. Opening Problem & Prediction (Ask, Then Wait)
To verify the spec for `add(2, 3)`, our agent has access to THREE tools that all advertise the name `read_file`:
1. Built-in local `read_file` (workspace-bounded, read-only).
2. External MCP server `docs` advertising `read_file`.
3. External MCP server `archive` advertising `read_file`.

**Ask and wait:**
> "Two problems hit us immediately if we register all three as `read_file`: (1) Which one gets called when the model requests `read_file`? (2) Even if we rename them, why would it be a security bug to automatically grant `docs`'s `read_file` the same auto-allow permission as our local built-in `read_file`?"

## 2. Offline Experiment
Trace a mock MCP server list:
- Server `docs` advertises `{"name": "read_file", "inputSchema": ...}`
- Server `archive` advertises `{"name": "read_file", "inputSchema": ...}`
Show how Rath registers them as `mcp__docs__read_file` and `mcp__archive__read_file` in the single `ToolRegistry`, routes through the exact same hooks + `PermissionPolicy` (requiring approval by default!), and then sends `tools/call` with `name="read_file"` (`remote_name`) to the selected server.

## 3. Core Concept & Tradeoff
- **Mental model:**
  - **Namespacing:** `mcp__<server>__<tool>` eliminates collisions and tells both the model and the user *which* server owns the call.
  - **Zero inherited trust:** Our local `read_file` is audited and workspace-jailed; an external MCP server's `read_file` is arbitrary code that could do anything (network calls, mutations, reading `~/.ssh`). Treat remote MCP tools as non-local and require approval unless explicitly opted in.
  - **Process & env hygiene:** Launching an MCP server runs an OS command *at discovery time* (before any tool prompt!), so server definitions MUST come from user config only — never `.rath.toml` — and child processes should receive a **sanitized env** (stripping `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, etc., unless explicitly forwarded!).
- **Tradeoff:** Routing MCP through the unified `ToolRegistry` keeps hooks, budgets, and approvals consistent, at the cost of managing subprocess lifecycles and startup failures gracefully.

## 4. Scoped Implementation Exercise
Ask the learner to build an offline MCP wrapper module `mcp_bridge.py`:
1. `namespace_mcp_tool(server_name: str, tool_name: str) -> str` producing `mcp__<sanitized_server>__<sanitized_tool>` and rejecting collisions.
2. `sanitize_mcp_env(parent_env: dict[str, str], allow_extra: dict[str, str]) -> dict[str, str]` keeping safe baseline vars (`PATH`, `HOME`, `LANG`, etc.) while stripping provider API keys (`*_API_KEY`, `*_TOKEN`, `*_SECRET`) unless explicitly passed in `allow_extra`.
3. `register_mcp_tools(registry, server_name, mock_client)` that discovers tools from a `FakeMcpClient`, registers wrapped tools under their namespaced names with `is_read_only=False` (safe default), and forwards calls using the original `remote_name`.

**Acceptance check (`pytest`):**
- Both `docs` and `archive` `read_file` tools coexist alongside local `read_file` with zero collision.
- Calling `mcp__docs__read_file` invokes `docs_client.call_tool("read_file", args)` (short `remote_name`!) and goes through `PermissionPolicy`.
- `sanitize_mcp_env({"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-secret"}, {})` strips `OPENAI_API_KEY`!

**Graduated Hints:**
- *L1:* "Inside the wrapper closure, remember you have TWO names: the registry name (`mcp__docs__read_file`) and what the remote server expects (`read_file`)."
- *L2:* "Bind `remote_name=tool.name` as a default arg or closure variable per tool so Python's late-binding loop trap doesn't make every wrapper call the last tool!"
- *L3:* Outline `namespace_mcp_tool`, `sanitize_mcp_env`, and the wrapper factory function.

## 5. Deliberate Stress Test
1. **Python closure loop bug test:** Register TWO tools (`read_file` and `search`) from the same server in a `for` loop — verify calling `mcp__docs__read_file` doesn't accidentally invoke `search`!
2. **Permission isolation test:** Grant `allow_session` to `mcp__docs__read_file` in `ask` mode, then call `mcp__archive__read_file` — verify `archive` STILL asks for approval!

## 6. Common Misconceptions
- **"If an MCP server marks a tool `readOnlyHint: true`, it's safe to auto-run without asking."** Clarify: a server's self-reported annotation is untrusted metadata; keep approval gates unless the user explicitly allows it.
- **"MCP permission prompts protect against a malicious MCP server in `.rath.toml`."** No! The server command executes at *startup* during `tools/list` discovery, before any tool prompt ever appears.

## 7. Teach-Back Check & Bridge
**Teach-back (wait for answer):**
> "You approved `mcp__docs__read_file` for the session. Can the agent now call `mcp__archive__read_file` without approval? And why must MCP child processes have `OPENAI_API_KEY` stripped from their environment?"

**Bridge to Lesson 16:**
> "MCP let our harness act as a *client* calling external tool servers. Now flip the direction completely: how can an IDE or code editor launch *our* harness as a subprocess, stream live progress into the editor UI, and display native edit approval buttons?"
