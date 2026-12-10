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

## Documentation Site

The documentation site lives in [`site/`](./site) and deploys automatically to GitHub Pages via [`.github/workflows/deploy-pages.yml`](./.github/workflows/deploy-pages.yml).

```bash
cd site
npm install
npm run dev
```
