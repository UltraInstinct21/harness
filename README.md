# Rath (रथ)

**You steer. Intelligence drives.**

Rath is an open-source, provider-agnostic coding agent harness built in Python. Run it interactively in your terminal (`rath`), drive it from scripts in headless JSONL mode, embed `rath_cli` as a Python library, or connect editors over ACP (`rath-acp`).

[Interactive course](https://ultrainstinct21.github.io/rath-cli/) · [CLI and tool reference](https://ultrainstinct21.github.io/rath-cli/#/reference) · [Architecture](https://ultrainstinct21.github.io/rath-cli/#/architecture) · [Development notes](docs/)

## Quick start

Install [uv](https://docs.astral.sh/uv/) (Python 3.14 or later), then install Rath as a global CLI tool (`rath-cli`) or clone for local development:

```bash
# Install globally via uv (exposes `rath`, `rath-acp`, and `rath-zen-proxy`)
uv tool install rath-cli

# Or clone for local development
git clone https://github.com/UltraInstinct21/rath-cli.git
cd rath-cli
uv sync
```

Provide API credentials via shell environment variables (`export OPENAI_API_KEY=...`), an explicit `--env-file`, or interactively inside the TUI via **`/connect`** (`Ctrl+X k`), which saves masked keys privately (`0600`) to `~/.config/rath/auth.json`. Generic defaults (provider, model, permissions, `llama_cpp` base URL, budgets, compaction, retries, and log level) can be edited and persisted directly inside the TUI via **`/settings`** (`Ctrl+X s`).

Start with a read-only question, then open the interactive terminal to review proposed changes.

```bash
rath --permission-mode read_only -p "Where are tool calls validated?"
rath --permission-mode ask
```

Use `--workspace PATH` to work in another project. For automation, pipe a prompt to stdin and read one event per line from stdout.

```bash
echo "Find the tests for session replay" | rath --output jsonl --permission-mode read_only --max-turns 6
```

## Providers

Set `PROVIDER` and `MODEL_ID` for defaults. Override either for a single run with `--provider` and `--model`. Choose a model that supports streaming and tool calls.

| Provider | ID | Configuration |
| --- | --- | --- |
| OpenAI | `openai` | `OPENAI_API_KEY` |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` |
| OpenCode Zen | `opencode_zen` | `OPENCODE_ZEN_API_KEY` and a Chat Completions model such as `qwen3.8-flash` |
| llama.cpp | `llama_cpp` | `LLAMA_CPP_BASE_URL` defaults to `http://127.0.0.1:8000/v1`. Set `LLAMA_CPP_API_KEY` if the server requires one. |

For local inference, start `llama-server` separately and use the model ID it serves. Use `--context-window` to specify the deployment limit explicitly.

## Built-in tools

Use `/tools` to inspect the active registry. The CLI includes 11 tools in headless mode and adds `ask_user` in the interactive terminal.

| Task | Tools | Behavior |
| --- | --- | --- |
| Explore | `list_dir`, `glob`, `grep` | Inspect directory structure, match paths, or search file contents by regex or literal text. |
| Read | `read_file` | Read a file or an inclusive, one-based range of lines. |
| Change | `write_file`, `edit_file` | Write complete files or apply ordered text replacements in a single write. |
| Organize | `move_file`, `delete_file` | Move or rename paths, or remove files and directories. Non-empty directories require explicit recursion. |
| Verify | `shell` | Run a command with a working directory and timeout. |
| Research | `web_fetch` | Fetch an HTTP(S) resource as Markdown, plain text, or raw content. |
| Coordinate | `todo_write`, `ask_user` | Replace the current checklist or pause for clarification. |

### Skills and extensions

Add instructions in `skills/<name>/SKILL.md` or `.rath/skills/<name>/SKILL.md` (or `~/.config/rath/skills/`). Use `/skills` to list available skills, `/skill review` to activate one and `/skill clear` to clear active skills. Pass `--skill review` at launch for interactive or headless runs. When skills are available, the read-only `load_skill` tool lets the model request their instructions on demand.

Use `@tool` and `agent.register_tool()` from `rath_cli` for custom actions. Lifecycle hooks can inspect, modify or reject calls before permission checks. Python extensions run with your process privileges. Enable only reviewed modules in trusted user configuration. See the [Stage 11 example](docs/dev-notes-11.md).

### MCP tools

Configure trusted stdio servers under `[mcp_servers.<name>]` in your user config (`~/.config/rath/config.toml`). Rath launches enabled commands at startup and ignores server definitions in project config. Run `/mcp` to inspect connections, tool names and startup errors. Calls such as `mcp__docs__search` go through the same permission policy as local tools. See the [Stage 12 configuration example](docs/dev-notes-12.md).

### Editor integration

Launch `rath-acp` from an Agent Client Protocol client to stream responses and tool progress, handle approvals, cancel prompts and reload saved sessions. Use `--permission-mode ask` to review edits in the editor. Standard output is reserved for JSON-RPC. See the [Stage 13 setup and example](docs/dev-notes-13.md).

### Permissions and limits

| `--permission-mode` | Explore, read and coordinate | Change and organize | Shell and web |
| --- | --- | --- | --- |
| `read_only` | Allow | Deny | Deny |
| `ask` | Allow | Ask | Ask |
| `workspace` (default) | Allow | Allow | Ask |
| `unrestricted` | Allow | Allow | Allow |

Headless runs deny calls that require approval. File tools stay inside the workspace by default. Shell commands run with your OS account’s permissions. Use an isolated environment for untrusted projects.

Run budgets are optional. Set `--max-turns`, `--max-tool-calls`, `--max-duration` (seconds), or `--max-total-tokens` to bound a run.

## Configuration and diagnostics

Use `--config PATH` or `RATH_CONFIG` to select a user TOML file (defaults to `~/.config/rath/config.toml` on Linux, `~/Library/Application Support/rath/config.toml` on macOS, or `%APPDATA%\rath\config.toml` on Windows). Rath applies built-in defaults, user settings, filtered project settings (`.rath.toml`), `RATH_*` environment variables, and explicit flags in that order. Keep credentials in environment variables or saved via `/connect` in `~/.config/rath/auth.json` (`0600`).

For example, a workspace can request approval for edits and cap a run at eight turns in `.rath.toml`.

```toml
[permissions]
mode = "ask"

[budget]
max_turns = 8
```

Project settings cannot loosen the user permission mode or redirect provider endpoints, logs, session files, extensions, or MCP servers. Use `--log-level INFO --log-file ~/.rath/run.jsonl` to trace retries and tool activity by session and run ID. Check `/usage` for reported tokens and estimated cost. Unknown prices appear as unavailable.

### Migrating from `harness`

If you used earlier development builds under the `harness` name:
- **User config & credentials:** Rath automatically falls back to reading `~/.config/harness/config.toml` (with a migration notice) and `~/.config/harness/auth.json` when the new `~/.config/rath/` files do not exist yet. Saving via `/settings` or `/connect` writes to `~/.config/rath/`.
- **Sessions:** `rath --continue` automatically detects existing sessions under `~/.harness/sessions/<workspace-hash>/` if `~/.rath/sessions/<workspace-hash>/` does not exist yet. To migrate permanently, move `~/.harness/sessions` to `~/.rath/sessions` (or set `RATH_SESSION_DIR`).
- **Environment variables:** Rename `HARNESS_*` variables (`HARNESS_CONFIG`, `HARNESS_AUTH_FILE`, `HARNESS_SESSION_DIR`, `HARNESS_SKILLS_DIR`, `HARNESS_LOG_LEVEL`, `HARNESS_LOG_FILE`, `HARNESS_CONTEXT_WINDOW`, `HARNESS_MAX_OUTPUT_TOKENS`) to `RATH_*` (legacy `HARNESS_*` vars remain supported with a deprecation warning). Third-party provider env vars (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, `LLAMA_CPP_BASE_URL`, etc.) are unchanged.
- **Workspace files & Python imports:** Rename `.harness.toml` → `.rath.toml`, `.harness/skills/` → `.rath/skills/`, and update Python imports from `harness` to `rath_cli`.

## Interactive workflow

Press **Ctrl+P** to search commands or type `/help` for the keyboard reference. Press **Ctrl+X**, then **m** for models, **l** for sessions or **y** to copy the selection or latest message.

When the model calls `todo_write`, a checklist appears above the input bar. The panel shows up to five tasks near the active one. **Ctrl+T** opens the complete list, which also updates while work continues. The markers show pending `[ ]`, in progress `[~]`, completed `[x]` and cancelled `[-]`. An empty list clears the panel. Switching sessions restores their own lists.

| Goal | Command |
| --- | --- |
| Edit and save generic config settings | `/settings` or **Ctrl+X** then **s** |
| Securely add, update, or remove API keys (and `llama_cpp` base URL) | `/connect` (or `/auth`) or **Ctrl+X** then **k** |
| Continue a conversation | `rath --continue` or `rath --session ID` |
| Browse saved sessions | `/sessions`, `/resume ID`, `/new` |
| Try another approach | `/tree`, `/branch ID`, `/branches`, `/switch ID` |
| Export the selected branch | `/export review.jsonl` |
| Open the full checklist | **Ctrl+T** or `/todos` |
| Expand a tool | **Ctrl+O** for the latest, **Alt+↑/↓** then **Enter** for a specific row, or **Ctrl+X** then **Shift+D** for all |
| Inspect the focused or latest tool | **Ctrl+F** for all retained output, **Ctrl+R** for raw arguments and output |
| Review staged and unstaged changes, untracked paths and recorded session edits | `/diff` |
| Scroll a review | **↑/↓**, **PgUp/PgDn**, **Home/End** or mouse wheel. **Esc** closes or denies |
| Cancel and optionally resubmit | **Ctrl+C**, then `/retry`. Completed actions remain in effect |
| Inspect the latest completed response | `/timing` |
| Check the next request or cumulative usage | `/context`, `/usage` |
| Summarize older messages | `/compact` locally or `/compact llm` through the provider, which may incur charges |

Approvals show the proposed change or full command before execution. Use **Ctrl+F** to resize the preview, then enter **y** for one call, **s** for all calls to this tool for the session, or **n** to deny. If the file changes while you review it, inspect the refreshed diff before approving again.

**Elapsed** covers the entire response, including waits. **Model avg** divides provider-reported completion tokens by the combined duration of successful model requests, including initial latency. Tokens can include reasoning and tool arguments. Approval, questions, tool execution and retries are timed separately. The rate is hidden when completion usage is incomplete. Use `/context` to compare the local next-request estimate with the last reported input count.

Saved branches share the same files. Switching branches restores conversation history without undoing edits or running tools again. Sessions live under `~/.rath/sessions/<workspace-hash>/`. Set `RATH_SESSION_DIR` to change the base directory. Logs and exports are plaintext and may contain sensitive tool output.

## Architecture

### Current implementation (Stages 0–15)

```mermaid
flowchart TD
    subgraph CLI["CLI layer (src/rath_cli/cli/)"]
        APP["Typer Entrypoint (cli/app.py)"]
        TUI["HarnessTUI (prompt_toolkit + Rich)"]
        HEADLESS["run_headless (text / jsonl)"]
        CONFIG["Layered TOML, environment and flags"] --> APP
        APP --> TUI
        APP --> HEADLESS
    end

    EDITOR["Editor"] <-->|"ACP over stdio"| ACPENTRY["rath-acp (acp/cli.py)"]
    ACPENTRY <--> ADAPTER["HarnessAcpAgent (acp/agent.py)"]
    ADAPTER <--> AGENT

    subgraph CORE["Core Agent Runtime (UI-free)"]
        AGENT["Agent.run() Loop (agent/loop.py)"]
        STATE["AgentState & ExecutionBudget (agent/state.py)"]
        ACC["StreamAccumulator (tools/accumulator.py)"]
        CTX["ContextBuilder (context.py)"]
        AGENT --> OBS["Run logs, timing and usage accounting"]
        AGENT <--> HOOKS["HookRegistry (hooks.py)"]
        SKILLS["Active Markdown skills"] --> CTX
        AGENT --> CTX
        CTX -- "History and summary" --> STATE
        AGENT <--> STATE
        AGENT --> ACC
    end

    subgraph MODEL["Model Layer"]
        PROTO["ModelProvider Protocol"]
        REG["ProviderRegistry"]
        OAI["OpenAICompatibleProvider + _StreamNormalizer<br/>OpenAI, OpenRouter, llama.cpp, OpenCode Zen"]
        ANT["AnthropicProvider + _AnthropicStreamNormalizer"]
        SSE["Generic WHATWG SSEParser (sse.py)"]
        HTTPX["httpx.AsyncClient (HTTP/TLS Pool)"]
        PROTO -.-> OAI
        PROTO -.-> ANT
        REG --> OAI
        REG --> ANT
        OAI --> SSE
        ANT --> SSE
        OAI --> HTTPX
        ANT --> HTTPX
    end

    subgraph TOOLS["Tool & Execution Layer"]
        TREG["ToolRegistry (Validation + Timeouts)"]
        PERM["PermissionPolicy (read_only/ask/workspace/unrestricted)"]
        BUILT["Built-in tool handlers"]
        FIND["list_dir, glob, grep, read_file"]
        EDIT["write_file, edit_file, move_file, delete_file"]
        CMD["shell"]
        FETCH["web_fetch (HTTP client)"]
        FLOW["todo_write and optional ask_user"]
        RPROTO["Runtime Protocol"]
        LOCAL["LocalRuntime (Path Guard, Atomic Writes, Process Groups)"]
        TREG --> PERM
        TREG <--> MCPC["McpManager (mcp/client.py)"]
        MCPC <-->|stdio| SERVERS["Trusted MCP servers"]
        PERM -- "Allowed" --> BUILT
        BUILT --> FIND
        BUILT --> EDIT
        BUILT --> CMD
        BUILT --> FETCH
        BUILT --> FLOW
        FIND --> RPROTO
        EDIT --> RPROTO
        CMD --> RPROTO
        RPROTO -.-> LOCAL
    end

    APP --> REG
    TUI --> HISTORY["Conversation recorder"]
    HEADLESS --> HISTORY
    HISTORY --> STORE["SessionStore protocol"]
    STORE -.-> JSONL["Workspace JSONL and branch tree"]
    TUI -- "async for AgentEvent" --> AGENT
    HEADLESS -- "async for AgentEvent" --> AGENT
    TUI -. "ApprovalHandler (asyncio.Future)" .-> PERM
    CTX -- "ModelRequest" --> PROTO
    PROTO -- "StreamEvent" --> ACC
    AGENT -- "ToolCallBlock → ToolResultBlock" --> TREG
```

The CLI reads project guidance from the workspace root’s `AGENTS.md`. Before each model turn, Harness budgets for instructions, tools and the reply. With a known window, it starts compacting above 85% of the input budget and targets 65% for recent exchanges and fixed overhead. Library callers can tune these ratios with `AgentConfig.compact_threshold` and `AgentConfig.compact_target`. If the window is unknown, automatic compaction pauses. The full branch stays on disk.

[Stage 9](docs/dev-notes-9.md) introduced context management. [Stage 10](docs/dev-notes-10.md) adds configuration, retry diagnostics and usage accounting. The [16-lesson course](https://ultrainstinct21.github.io/rath-cli/#/guide/chapter-0-first-stream) walks through the implementation from the first streamed reply.

### Intended architecture and cloud roadmap

```mermaid
flowchart TD
    subgraph APPS["Application Consumers"]
        CLI_I["Interactive TUI (Implemented)"]
        CLI_H["Headless JSONL CLI (Implemented)"]
        ACP["ACP Adapter (stdio)"]
        WEB["Cloud API + Web Frontend (Planned - Phase 2/3)"]
    end

    subgraph HARNESS["Core Agent Harness"]
        LOOP["Agent Loop + Budgets + Retries (Implemented)"]
        SESS["Session Store & Branching Tree (Implemented)"]
        CTX["Context Builder & Compaction (Implemented)"]
        CFG["Layered TOML Config & Logging (Implemented)"]
        HOOKS["Hooks & Skills Loader (Implemented)"]
        CLI_I --> SESS
        CLI_H --> SESS
        LOOP --> CTX
        LOOP --> CFG
        LOOP --> HOOKS
    end

    subgraph PROVIDERS["Model Layer"]
        P_CUR["OpenAI / OpenRouter / Anthropic<br/>llama.cpp / OpenCode Zen (Implemented)"]
        P_FUT["Ollama (Planned)"]
    end

    subgraph EXECUTION["Tool & Runtime Layer"]
        T_CUR["Built-in Coding Tools + Permissions (Implemented)"]
        MCP["MCP Client Tools (stdio)"]
        R_LOC["LocalRuntime (Implemented)"]
        R_CLD["Sandboxed Container / Remote Runtime (Planned - Phase 2)"]
        T_CUR --> R_LOC
        T_CUR --> R_CLD
    end

    CLI_I --> LOOP
    CLI_H --> LOOP
    ACP --> LOOP
    WEB --> LOOP
    SESS ~~~ P_CUR
    CTX ~~~ P_FUT
    CFG ~~~ T_CUR
    HOOKS ~~~ MCP
    LOOP --> P_CUR
    LOOP --> P_FUT
    LOOP --> T_CUR
    LOOP --> MCP
```

## Development & Contributing

Tests are organized into `tests/unit/`, `tests/integration/`, `tests/e2e/`, and `tests/fixtures/` and run completely offline without real LLM API keys.

```bash
uv run ruff check .
uv run ty check src tests
uv run pytest -q
uv build
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [CHANGELOG.md](CHANGELOG.md), [LICENSE](LICENSE), and the development notes ([Stage 14](docs/dev-notes-14.md), [Stage 15](docs/dev-notes-15.md)).

If you use the optional Harbor benchmark adapter, check it against the environment that runs Harbor. For a Harbor installation managed by uv, run `uv run ty check --python "$(uv tool dir)/harbor" bench`.

Run `npm run build` in `site/` to verify the production site. [GitHub Actions](.github/workflows/deploy-pages.yml) publishes it to GitHub Pages.
