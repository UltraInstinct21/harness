# Dev Notes 14 — Testing architecture and harness optimizations

[Stage 13](dev-notes-13.md) exposed Harness over ACP. Stage 14 consolidates
the automated test suite into clear unit/integration/E2E layers (Stage 14.1)
and applies high-leverage harness optimizations (Stage 14.4).

## 14.1 Testing architecture

```text
tests/
  fixtures/      Shared ScriptedProvider, StubProvider, and temporary repo builders
  unit/          Isolated component tests (SSE, types, providers, tools, permissions,
                 context compaction, sessions, runtime, auth store, TOML persistence)
  integration/   Agent loop, built-in tools, CLI, TUI dialogs, hooks, skills, MCP, ACP
  e2e/           Full temporary-repo workflows (inspect -> edit -> run tests -> persist -> resume)
```

Every test runs offline with deterministic scripted providers and isolated
temporary directories—no real LLM API credentials required.

## 14.4 Harness optimizations

1. **Safe parallel execution for read-only tool batches:**
   [Agent.run](../src/rath_cli/agent/loop.py) detects contiguous batches of ≥2
   concurrency-safe read-only calls (`SAFE_PARALLEL_TOOLS`: `read_file`,
   `list_dir`, `glob`, `grep`, `web_fetch`, `load_skill`, or custom tools marked
   `@tool(read_only=True)`) that require no interactive approval prompt and runs
   them concurrently via `asyncio.gather` bounded by `AgentConfig.max_parallel_tools`.
   Mutating and approval-gated tools remain strictly sequential, and results are
   committed to `state.messages` and emitted in exact original call order.
2. **Head-tail tool-output truncation in the agent loop:**
   `_truncate_tool_result` in [loop.py](../src/rath_cli/agent/loop.py) now uses
   `truncate_head_tail` (60% head / 40% tail) instead of head-only slicing so
   pytest summaries, compiler errors, and final Python traceback lines survive
   truncation.
3. **Actionable error recovery hints:**
   [ToolRegistry](../src/rath_cli/tools/registry.py) suggests close tool-name
   matches (`Did you mean: ...?` via `difflib.get_close_matches`) on unknown
   tool calls and appends `Expected fields: ...` to schema validation errors.
4. **Compaction deduplication & coding system prompt:**
   `summarize()` in [context.py](../src/rath_cli/context.py) collapses
   consecutive identical lines (such as repeated tool errors) to save summary
   budget, and [prompts.py](../src/rath_cli/agent/prompts.py) provides a concise
   `DEFAULT_CODING_SYSTEM_PROMPT`.

## Verification

```bash
uv run pytest tests/unit
uv run pytest tests/integration
uv run pytest tests/e2e
uv run ruff check .
uv run ty check src tests
```
