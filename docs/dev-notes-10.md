# Dev Notes 10 — Configuration, reliability, observability and usage accounting

[Stage 9](dev-notes-9.md) bounded what goes into each model request. Stage 10
adds layered TOML configuration with untrusted-repository guardrails, jittered
retry semantics with stable error classification, structured JSONL logging with
correlation IDs, and reported-vs-estimated cost accounting.

## Using the CLI

- `--config <path>` loads a specific user TOML file instead of the platform
  default (`$HARNESS_CONFIG`, `$XDG_CONFIG_HOME/harness/config.toml` on Linux,
  `~/Library/Application Support/harness/config.toml` on macOS, or
  `%APPDATA%\harness\config.toml` on Windows).
- `<workspace>/.harness.toml` overrides safe project defaults (model, context
  ratios, budgets, log level) and may tighten permissions, never loosen them.
- `--log-level <DEBUG|INFO|WARNING|ERROR>` and `--log-file <path>` write
  single-line UTC JSONL execution logs. Interactive TUI mode never writes logs
  to `stderr`, keeping the full-screen terminal layout clean.
- `/usage` reports provider-reported token counts (including cached input and
  reasoning output when reported), an estimated USD cost for cataloged models
  (`n/a (unlisted model)` for local or unlisted slugs), and aggregate elapsed,
  model, and tool timings.

Example headless invocation with a config file and private log output:

```bash
uv run harness \
  --config ~/.config/harness/config.toml \
  --log-level INFO \
  --log-file ~/.harness/logs/harness.jsonl \
  -p "Summarize the repository layout"
```

## 10.1 Layered configuration and security boundaries

[src/harness/config.py](../src/harness/config.py) merges five layers from
lowest to highest precedence and validates the final result with Pydantic v2
(`HarnessConfig`):

```text
Built-in defaults
  < User TOML config
  < Project <workspace>/.harness.toml (security-filtered)
  < Environment variables (PROVIDER, MODEL_ID, PERMISSION_MODE, PROVIDER_TIMEOUT,
    LLAMA_CPP_BASE_URL, LLAMA_CPP_TIMEOUT, HARNESS_CONTEXT_WINDOW,
    HARNESS_MAX_OUTPUT_TOKENS, HARNESS_SESSION_DIR, HARNESS_LOG_LEVEL,
    HARNESS_LOG_FILE)
  < Explicit CLI overrides
```

Untrusted repository guardrails:

1. **Credentials stay out of TOML.** `api_key`, `api_keys`, and
   `providers.<name>.api_key` are stripped from both user and project TOML
   files with explicit warnings; API keys are always resolved from trusted
   environment variables.
2. **Project config cannot weaken security.** `<workspace>/.harness.toml` is
   skipped if it is a symlink. Top-level `providers`, `sessions`, `extensions`,
   and `logging.file` are ignored with warnings so a cloned repository cannot
   redirect API traffic, session files, logs, or extensions.
3. **Permissions can only tighten.** A project file may narrow
   `permissions.mode` (for example `workspace` → `ask` or `read_only`) and add
   `deny` or `ask` entries to `permissions.tool_overrides`, but cannot escalate
   `permissions.mode` or set any tool override to `allow`. Active
   `tool_overrides` are preserved across `/new`, `/resume`, and `/permissions`.

## 10.2 Reliability and error classification

- **Jittered backoff:** `compute_retry_delay` in
  [src/harness/agent/loop.py](../src/harness/agent/loop.py) honors an explicit
  provider `Retry-After` header verbatim; otherwise it computes bounded
  exponential backoff with equal jitter in `[0.5 * exp, exp]` where
  `exp = min(max_delay, base_delay * 2**attempt)`. An optional `rng` parameter
  keeps retry tests deterministic.
- **No unsafe retries:** Provider retries stop immediately if any text delta
  has already been yielded to the caller, if `delay > max_retry_delay_seconds`,
  or if sleeping would exceed `budget.max_duration_seconds`. Tool executions
  run outside the provider retry loop, so side-effecting tool calls are never
  automatically re-run.
- **Canonical error categories:** `classify_error` in
  [src/harness/observability.py](../src/harness/observability.py) maps
  exceptions to stable low-cardinality labels (`auth`, `rate_limit`,
  `context_length`, `unsupported_capability`, `invalid_request`,
  `provider_unavailable`, `connection`, `provider_error`, `context_overflow`,
  `session`, `timeout`, `permission`, `cancelled`, `internal`) and populates
  `RunFailedEvent.error_category`.

## 10.3 Structured JSONL logging

[src/harness/observability.py](../src/harness/observability.py) uses Python's
standard `logging` module with zero external dependencies:

- The `"harness"` logger attaches a `NullHandler` by default so library
  consumers see no unsolicited output.
- `bind_correlation(session_id=..., run_id=...)` stores correlation IDs in
  `ContextVar`s and `CorrelationFilter` injects them into every `LogRecord`.
- `JsonLogFormatter` emits single-line UTC ISO-8601 JSON objects and applies
  `redact_text` to messages and string fields so secrets, bearer tokens, and
  `sk-...` keys are replaced with `[redacted]`.
- `configure_logging` creates log parent directories with `0o700` and log files
  with `0o600`, removes previously attached harness-managed handlers to prevent
  duplicate lines, and suppresses `stderr` handlers in TUI mode.
- The agent loop logs lifecycle metadata (`run_started`, `turn_started`,
  `context_compacted`, `retry_scheduled`, `tool_completed`, `run_completed`,
  `run_cancelled`, `run_failed`) with timing, token counts, and estimated USD
  cost without logging raw user prompts, tool arguments, or tool outputs.

## 10.4 Usage accounting

[src/harness/accounting.py](../src/harness/accounting.py) separates
provider-reported counts from local estimates:

- `lookup_pricing(model, custom_pricing=...)` matches normalized model slugs
  against a built-in reference table (Claude 3.5/4, GPT-4o/4.1/5, o3/o4-mini,
  Gemini 2.5, DeepSeek), returns `$0.0` for `-free` / `:free` slugs, and
  returns `None` for unlisted or local models rather than fabricating a cost.
- `estimate_cost_usd(model, usage)` accounts for prompt caching by subtracting
  `usage.cached_tokens` from `usage.prompt_tokens` (matching both OpenAI and
  Anthropic normalizers where `prompt_tokens` includes cached reads) and
  billing cached reads at `cache_read_per_million`.

## Walk through layered config and cost estimation

Run this snippet from the repository root with `uv run python`:

```python
from pathlib import Path
import tempfile

from harness import estimate_cost_usd, load_config
from harness.types import Usage

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / ".harness.toml").write_text(
        '[permissions]\nmode = "unrestricted"\n[budget]\nmax_turns = 8\n',
        encoding="utf-8",
    )
    loaded = load_config(workspace=root, user_config_path=root / "none.toml", env={})
    assert loaded.config.permissions.mode == "workspace"
    assert loaded.config.budget.max_turns == 8
    assert any("cannot loosen permission mode" in w for w in loaded.warnings)

usage = Usage(prompt_tokens=1_000_000, cached_tokens=800_000, completion_tokens=100_000)
print(f"Estimated Claude Sonnet 4 cost: ${estimate_cost_usd('anthropic/claude-sonnet-4', usage):.2f}")
```

## Verification

Run the Stage 10 test suite and full checks:

```bash
uv run pytest tests/test_stage10.py
uv run pytest
uv run ruff check .
```

[tests/test_stage10.py](../tests/test_stage10.py) verifies platform config
paths, five-layer precedence, untrusted `.harness.toml` security filtering,
symlink rejection, equal-jitter retry backoff, error classification, no-retry
after partial output or tool execution, `0o600` JSONL log files with
correlation IDs and secret redaction, cached-token cost estimation, `/usage`
formatting, and `--config` / `--log-file` CLI wiring.
