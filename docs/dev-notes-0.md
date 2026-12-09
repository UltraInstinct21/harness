# Dev Notes 0 — Project Setup & First Streaming LLM Client

This is the starting point for building an agent harness from scratch in Python, documenting each step along the way.

## Goal of This Milestone

Set up a clean Python project from first principles and get token-by-token streaming working directly against an LLM HTTP API—without relying on high-level agent frameworks or provider SDKs.

## What's Done

### 1. Project Scaffolding & Tooling
- Initialized the `harness` package with a `src/` layout (`src/harness/`) using `uv` and the `uv_build` backend (`pyproject.toml`, `uv.lock`).
- Targeted Python `3.14` (`.python-version`).
- Added a placeholder CLI entry point (`harness = "harness:main"` in `pyproject.toml`, backed by `src/harness/__init__.py`).
- Installed core dependencies:
  - `httpx` — async HTTP client with streaming support for talking directly to LLM APIs.
  - `pydantic` — installed upfront for typed data models (messages, tool schemas, structured responses) in upcoming steps.
  - `dotenv` (`python-dotenv`) — loads API credentials and model selection from a local `.env` file.
- Added dev dependencies (`[dependency-groups].dev`): `pytest` and `ruff`.

### 2. Async Streaming Warm-up (`src/harness/main.py`)
- Built a minimal async generator (`stream()`) that yields words with `await asyncio.sleep(0.5)` and consumes them via `async for` with `print(chunk, end="", flush=True)`.
- Verified the core Python async iteration pattern needed for real-time token streaming before introducing HTTP and SSE parsing.

### 3. Direct OpenRouter SSE Streaming Client (`src/harness/client.py`)
- Implemented an async streaming chat completion request to OpenRouter (`https://openrouter.ai/api/v1/chat/completions`) using `httpx.AsyncClient` and `client.stream("POST", ...)` with `"stream": True` and a 60s timeout.
- Configured authentication and model selection via environment variables (`OPENROUTER_API_KEY`, `MODEL_ID`) loaded with `load_dotenv()`.
- Parsed Server-Sent Events (SSE) manually using `response.aiter_lines()`:
  - Ignores lines not starting with `data: `.
  - Strips the `data: ` prefix and terminates on `[DONE]`.
  - Decodes each JSON payload and prints `choices[0]["delta"].get("content")` immediately with `flush=True`.

### 4. Repository & Documentation Setup
- Updated `.gitignore` to exclude `.env` files so API keys stay out of version control.
- Created the `docs/` directory and started this dev log (`docs/dev-notes-0.md`).
- Published the repository to GitHub as `harness`.

## Current Structure

```text
harness/
├── docs/
│   └── dev-notes-0.md
├── src/
│   └── harness/
│       ├── __init__.py   # Package entry point placeholder
│       ├── main.py       # Async generator streaming warm-up
│       └── client.py     # Direct OpenRouter SSE streaming prototype
├── .gitignore
├── .python-version
├── pyproject.toml
├── README.md
└── uv.lock
```

## Next Steps

- Wrap the raw streaming HTTP call into a reusable LLM client abstraction (taking messages, model config, and yielding typed chunks/events).
- Introduce Pydantic models for messages, streaming deltas, and responses.
- Add multi-turn conversation state and basic error/retry handling.
- Lay the groundwork for tool calling and the core agent loop.
