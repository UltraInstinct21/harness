# Growing Package Layout Blueprint (`my-harness`)

Use this blueprint to guide the learner from an empty folder in Lesson 00 to a clean, installable Python CLI package in Lesson 18 — without ever doing a painful big-bang refactor.

---

## Target Directory Structure (End of Course)

```text
my-harness/
├── .gitignore                   # Lesson 00: ignores .venv/, .env, .rath-learning/, dist/
├── pyproject.toml               # Lesson 00 (basics) -> Lesson 18 ([project.scripts])
├── .rath-learning/              # Local progress.json + LEARNING.md (gitignored)
├── sandbox/                     # Isolated target repo the agent edits (Lesson 00)
│   ├── maths.py                 #   def add(a, b): return a - b
│   └── test_maths.py            #   assert add(2, 3) == 5
├── fixtures/                    # Offline wire fixtures copied by scaffold_sandbox.py
│   ├── openai_chat_sse.txt
│   ├── anthropic_messages_sse.txt
│   ├── tool_call_fragmented_sse.txt
│   ├── session_branches.jsonl
│   └── layered_config_case.json
├── src/
│   └── my_harness/
│       ├── __init__.py          # Lesson 00
│       ├── stream_demo.py       # Lesson 01 (first streaming prototype)
│       ├── chat_loop.py         # Lesson 02 (multi-turn memory + rollback)
│       ├── parser.py            # Lesson 03 (pure line parser)
│       ├── client.py            # Lesson 04 (UI-free async generator client)
│       ├── sse.py               # Lesson 05 (WHATWG SSEParser)
│       ├── events.py            # Lesson 06 (StreamEvent) & Lesson 10 (AgentEvent)
│       ├── providers/
│       │   ├── __init__.py
│       │   ├── base.py          # Lesson 06 (ModelProvider Protocol)
│       │   ├── openai.py        # Lesson 06 (OpenAINormalizer + optional httpx client)
│       │   └── anthropic.py     # Lesson 06 (AnthropicNormalizer + optional httpx client)
│       ├── tools/
│       │   ├── __init__.py
│       │   ├── accumulator.py   # Lesson 07 (StreamAccumulator)
│       │   └── registry.py      # Lesson 07 (ToolRegistry + schema validation)
│       ├── agent/
│       │   ├── __init__.py
│       │   ├── state.py         # Lesson 08 (AgentState, ExecutionBudget)
│       │   └── loop.py          # Lesson 08 (Agent loop) & Lesson 17 (parallel batching)
│       ├── permissions.py       # Lesson 09 (PermissionPolicy)
│       ├── runtime.py           # Lesson 09 (LocalRuntime + workspace path guard)
│       ├── cli/
│       │   ├── __init__.py
│       │   ├── app.py           # Lesson 10 & Lesson 18 (CLI entrypoint)
│       │   └── headless.py      # Lesson 10 (human + stdout JSONL renderers)
│       ├── session.py           # Lesson 11 (parent-linked JSONL + safe replay)
│       ├── context.py           # Lesson 12 (ContextBuilder + compaction)
│       ├── config.py            # Lesson 13 (trust-filtered layered config + RunTimer)
│       ├── hooks.py             # Lesson 14 (fail-closed HookRegistry + skills loader)
│       ├── mcp_bridge.py        # Lesson 15 (MCP namespacing + sanitized env)
│       ├── acp_bridge.py        # Lesson 16 (ACP session & permission adapter)
│       └── auth.py              # Lesson 18 (0600 AuthStore + env-first key resolution)
└── tests/                       # Offline pytest suite growing alongside every lesson
    ├── test_chat_loop.py        # Lesson 02
    ├── test_parser.py           # Lesson 03
    ├── test_client.py           # Lesson 04
    ├── test_sse.py              # Lesson 05
    ├── test_providers.py        # Lesson 06
    ├── test_tools.py            # Lesson 07
    ├── test_agent_loop.py       # Lesson 08
    ├── test_permissions.py      # Lesson 09
    ├── test_cli_modes.py        # Lesson 10
    ├── test_session.py          # Lesson 11
    ├── test_context.py          # Lesson 12
    ├── test_config.py           # Lesson 13
    ├── test_hooks.py            # Lesson 14
    ├── test_mcp.py              # Lesson 15
    ├── test_acp.py              # Lesson 16
    ├── test_parallel.py         # Lesson 17
    └── test_auth.py             # Lesson 18
```

---

## Minimal Starter `pyproject.toml` (Lesson 00)

If the learner uses `venv` + `pip` instead of `uv init --package`, this 16-line file gives them clean editable installs right away:

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "my-harness"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[project.optional-dependencies]
dev = ["pytest>=8.0"]

[tool.hatch.build.targets.wheel]
packages = ["src/my_harness"]
```

In **Lesson 18**, they simply add `[project.scripts]` (`my-harness = "my_harness.cli.app:main"`), run `uv build` (or `python -m build`), and install globally with `uv tool install .`!

---

## Just-in-Time Dependencies (Introduce Only When Earned)

| Dependency | First Needed | Why |
| :--- | :--- | :--- |
| `pytest` *(dev)* | Lesson 00 / 02 | Deterministic offline verification |
| `pydantic` | Lesson 07 | Single source of truth for tool JSON Schema + runtime argument validation |
| `httpx` | Optional Live Bridge (post-Lesson 06) | Async streaming HTTP transport (`AsyncClient.stream`) for real or local LLM calls |
| `tomli` / stdlib `tomllib` | Lesson 13 | Stdlib `tomllib` is built into Python 3.11+ — zero extra dependency needed! |
