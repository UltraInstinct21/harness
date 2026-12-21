# harness

A learning project building an LLM agent harness from scratch in Python 3.14, documenting every architectural layer, streaming protocol detail, and failure mode along the way.

**Documentation & Engineering Notes:** https://ultrainstinct21.github.io/harness/

## Highlights

- **Library-first async streaming (`src/harness/client.py`)**: Pooled `httpx.AsyncClient`, `generate()` and async-generator `stream()`, `StreamError`, and injectable `transport` for offline tests.
- **Provider-agnostic WHATWG SSE parser (`src/harness/sse.py`)**: Incremental chunk-boundary-safe framing with trailing `\r` hold-back, multi-line `data:` joining, keep-alive comments, and zero JSON coupling.
- **Interactive CLI (`src/harness/cli.py`)**: Multi-turn REPL with `contextlib.aclosing(...)` cleanup, `CancelledError` partial-output handling, and atomic turn rollback.
- **Deterministic async test suite (`tests/`)**: 27 offline tests using `httpx.MockTransport`, `TrackingByteStream`, and `asyncio.Event` gates.

## Quick Start

```bash
uv sync
uv run pytest
uv run harness
```

## Architecture

### Current Implementation Architecture (Stages 0–7)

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
        SESS["Session Store & Branching Tree (Planned - Stage 8)"]
        CTX["Context Builder & Compaction (Planned - Stage 9)"]
        CFG["Layered TOML Config & Logging (Planned - Stage 10)"]
        HOOKS["Hooks & Skills Loader (Planned - Stage 11)"]
        LOOP --> SESS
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
