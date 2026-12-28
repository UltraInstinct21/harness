# Contributing to Rath (`rath-cli`)

Thank you for contributing to Rath!

## Architecture Rules

Before opening a PR, please respect these core invariants (enforced in CI):

1. **Library-first core:** Modules outside `src/rath_cli/cli/` must never import `typer`, `rich`, or `prompt_toolkit` (`test_core_library_has_no_ui_dependencies`).
2. **Protocol isolation:** Modules outside `src/rath_cli/acp/` must never import `acp` (`test_core_agent_has_no_acp_dependencies`).
3. **Security boundaries:** Untrusted repository files (`.rath.toml`, `AGENTS.md`, workspace `skills/`) must never weaken `PermissionPolicy`, redirect provider endpoints/sessions/logs, enable Python extensions, or spawn MCP servers. Never log API keys or raw prompts by default.

## Local Development Setup

Rath requires Python 3.14+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/UltraInstinct21/rath-cli.git
cd rath-cli
uv sync
```

## Running Checks

All checks run completely offline (no LLM API keys required):

```bash
# Lint & static type checking
uv run ruff check .
uv run ty check src tests

# Organized test suite (Stage 14.1)
uv run pytest tests/unit
uv run pytest tests/integration
uv run pytest tests/e2e
uv run pytest -q

# Build wheel and sdist
uv build
```

## Test Organization

- `tests/unit/` — Pure unit tests for SSE parsing, message types, providers, tools, permissions, context compaction, sessions, auth store, and config persistence.
- `tests/integration/` — Agent loop, CLI, TUI modals (`/settings`, `/connect`, `/model`, `/sessions`), hooks, skills, MCP stdio client, and ACP adapter tests.
- `tests/e2e/` — Full deterministic workflows against temporary repositories (inspect → edit → run tests → persist → resume).
- `tests/fixtures/` — Shared scripted providers and temporary repo builders.

## Submitting Changes

1. Keep PRs focused and include tests for every new behavior or bug fix.
2. Never commit `.env` files, personal API keys, or local session logs.
3. Update relevant documentation in `README.md` or `docs/dev-notes-*.md` when changing CLI flags, slash commands, or public Python APIs.
