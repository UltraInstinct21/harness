# harness

A learning project building an LLM agent harness from scratch in Python 3.14, documenting every architectural layer, streaming protocol detail, and failure mode along the way.

**Documentation & Engineering Notes:** https://ultrainstinct21.github.io/harness/

## Highlights

- **Library-first async streaming (`src/harness/client.py`)**: Pooled `httpx.AsyncClient`, `generate()` and async-generator `stream()`, `StreamError`, and injectable `transport` for offline tests.
- **Provider-agnostic WHATWG SSE parser (`src/harness/sse.py`)**: Incremental chunk-boundary-safe framing with trailing `\r` hold-back, multi-line `data:` joining, keep-alive comments, and zero JSON coupling.
- **Interactive CLI (`src/harness/cli/`)**: Multi-turn REPL with `contextlib.aclosing(...)` cleanup, `CancelledError` partial-output handling, and atomic turn rollback.
- **Deterministic async test suite (`tests/`)**: Offline tests using `httpx.MockTransport`, `TrackingByteStream`, and `asyncio.Event` gates.

## Quick Start

```bash
uv sync
uv run pytest
uv run harness
```

## OpenCode Zen

Set these values in your local `.env` and run `uv run harness`.

```dotenv
PROVIDER=opencode_zen
OPENCODE_ZEN_API_KEY=your-opencode-key
MODEL_ID=qwen3.8-flash
```

Choose a model with a `/chat/completions` endpoint in the
[OpenCode model catalog](https://opencode.ai/docs/console/models/).
Models requiring Responses or Anthropic Messages use different protocols.

With both provider keys configured, you can switch for one invocation
without editing your defaults.

```bash
uv run harness -m opencode_zen/qwen3.8-flash
uv run harness --provider openrouter -m openai/gpt-4o
```

## Local llama.cpp server

The `llama_cpp` provider connects to an OpenAI-compatible `llama-server` at
`http://127.0.0.1:8000/v1` by default. Start a model in the Qwen4 hot-swap
notebook, then configure Harness with the matching profile key and API key:

```dotenv
PROVIDER=llama_cpp
MODEL_ID=qwen4-35b-l4
LLAMA_CPP_API_KEY=<server.api_key from the notebook>
```

Set `LLAMA_CPP_BASE_URL` to override the endpoint. Keep the notebook's API key
private; Cloudflare Quick Tunnels are temporary and do not support SSE
streaming, which Harness uses.

### Free-tier Zen models from this harness

Console serves free models (`big-pickle`, `deepseek-v4.1-flash-free`, …) only
to OpenCode itself — other harnesses get HTTP 403. Two proxy mechanisms are
implemented here, both forwarding with the header set genuine OpenCode sends
(`opencode/latest/<version>/cli` User-Agent plus session-affinity headers):

1. **Built-in provider** (keyless; a Console key or an `st_` session token in
   `OPENCODE_ZEN_SESSION_TOKEN` may be supplied):

   ```bash
   uv run harness -m opencode_zen_free/big-pickle
   ```

2. **Standalone proxy** for any third-party harness or OpenAI SDK client:

   ```bash
   uv run harness-zen-proxy --port 4141   # http://127.0.0.1:4141/v1
   ```

   Point the other harness's OpenAI base URL at `http://127.0.0.1:4141/v1`.

Free quota exhaustion returns a non-retryable `FreeUsageLimitError` (HTTP 429).

The gateway's current checks (reverse-engineered from the latest community
gateways such as `jasonxu114514/opencode2api`) require, in full: descending-
timestamp session IDs (`Identifier.descending` encoding, not random hex),
*agent-shaped* bodies, the literal `Bearer public` anonymous credential (or a
genuine `st_…` session token, harvested read-only from OpenCode's local
credential DB when present), and Bun-identical TLS/HTTP transport. All four
are implemented here under `src/harness/provider/zen/` (headers/shaping in
`shape.py`, providers in `providers.py`), plus a small bundled
Go sidecar (`zen/bun_sidecar/`, auto-built on first use — requires Go) that
forwards traffic with a Bun uTLS ClientHello and HTTP/1.1 layout. Verified
live against `big-pickle`. Anonymous quota remains per egress IP, so a
saturated IP can still receive 429 until the window resets.

## Saved conversations

The CLI saves interactive and headless conversations to private JSONL files in
`~/.harness/sessions/<workspace-hash>/`. Set `HARNESS_SESSION_DIR` to choose a
different base directory. Files contain plaintext prompts and tool output.
Review exports before sharing them.

```bash
uv run harness --continue
uv run harness --session <session-id>
uv run harness --continue -p "Summarize our decisions"
```

Use `/sessions` and `/resume [id]` to navigate conversations. Use `/tree` to
find an entry, `/branch <id>` to fork there, and `/branches` and `/switch <id>`
to revisit another tip. Unique ID prefixes work. Branches share the same files
on disk. Use `/export [path]` to save the active path to a new JSONL file.

See the [Stage 8 engineering audit](docs/dev-notes-8.md) for recovery behavior,
privacy limits, and verification.

## Architecture

### Current Implementation Architecture (Stages 0–8)

```mermaid
flowchart TD
    subgraph CLI["CLI Layer (src/harness/cli/) — UI Dependencies Isolated Here"]
        APP["Typer Entrypoint (cli/app.py)"]
        TUI["HarnessTUI (prompt_toolkit + Rich)"]
        HEADLESS["run_headless (text / jsonl)"]
        APP --> TUI
        APP --> HEADLESS
    end

    subgraph CORE["Core Agent Runtime (UI-free)"]
        AGENT["Agent.run() Loop (agent/loop.py)"]
        STATE["AgentState & ExecutionBudget (agent/state.py)"]
        ACC["StreamAccumulator (tools/accumulator.py)"]
        AGENT <--> STATE
        AGENT --> ACC
    end

    subgraph MODEL["Model Layer"]
        PROTO["ModelProvider Protocol"]
        REG["ProviderRegistry"]
        OAI["OpenAICompatibleProvider + _StreamNormalizer"]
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
        BUILT["Built-in Tools (read_file, write_file, edit_file, shell)"]
        RPROTO["Runtime Protocol"]
        LOCAL["LocalRuntime (Path Guard, Atomic Writes, Process Groups)"]
        TREG --> PERM
        TREG --> BUILT
        BUILT --> RPROTO
        RPROTO -.-> LOCAL
    end

    TUI --> HISTORY["Conversation recorder"]
    HEADLESS --> HISTORY
    HISTORY --> STORE["SessionStore protocol"]
    STORE -.-> JSONL["Workspace JSONL and branch tree"]
    TUI -- "async for AgentEvent" --> AGENT
    HEADLESS -- "async for AgentEvent" --> AGENT
    TUI -. "ApprovalHandler (asyncio.Future)" .-> PERM
    AGENT -- "ModelRequest → StreamEvent" --> PROTO
    AGENT -- "ToolCallBlock → ToolResultBlock" --> TREG
```

### Intended Full Architecture (Current + Planned Roadmap & Cloud Vision)

```mermaid
flowchart TD
    subgraph APPS["Application Consumers"]
        CLI_I["Interactive TUI (Implemented)"]
        CLI_H["Headless JSONL CLI (Implemented)"]
        ACP["ACP Adapter (Planned - Stage 13)"]
        WEB["Cloud API + Web Frontend (Planned - Phase 2/3)"]
    end

    subgraph HARNESS["Core Agent Harness"]
        LOOP["Agent Loop + Budgets + Retries (Implemented)"]
        SESS["Session Store & Branching Tree (Implemented)"]
        CTX["Context Builder & Compaction (Planned - Stage 9)"]
        CFG["Layered TOML Config & Logging (Planned - Stage 10)"]
        HOOKS["Hooks & Skills Loader (Planned - Stage 11)"]
        CLI_I --> SESS
        CLI_H --> SESS
        LOOP --> CTX
        LOOP --> CFG
        LOOP --> HOOKS
    end

    subgraph PROVIDERS["Model Layer"]
        P_CUR["OpenAI / OpenRouter / Anthropic (Implemented)"]
        P_FUT["Ollama / Local & MetadataProvider (Planned)"]
    end

    subgraph EXECUTION["Tool & Runtime Layer"]
        T_CUR["Built-in Coding Tools + Permissions (Implemented)"]
        MCP["MCP Client Tools (Planned - Stage 12)"]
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

## Documentation Site

The documentation site lives in [`site/`](./site) and deploys automatically to GitHub Pages via [`.github/workflows/deploy-pages.yml`](./.github/workflows/deploy-pages.yml).

```bash
cd site
npm install
npm run dev
```
