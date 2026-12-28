# Dev Notes 15 — Packaging, interactive credential management, and release

[Stage 14](dev-notes-14.md) organized the test architecture and optimized the
agent loop. Stage 15 finishes packaging Harness as a standalone installable
Python tool and library with interactive TUI configuration and CI verification.

## Packaged configuration & secure API keys

Once installed globally (e.g. `uv tool install .` or `pip install dist/*.whl`),
Harness never relies on a `.env` bundled inside the wheel or copied into every
project repository:

- **Generic settings** live in the platform user TOML config
  (`~/.config/rath/config.toml` on Linux, `~/Library/Application Support/rath/config.toml`
  on macOS, `%APPDATA%\rath\config.toml` on Windows) and can be edited
  interactively inside the TUI via **`/settings`** (`Ctrl+X s`).
  [save_user_config_updates](../src/rath_cli/config.py) validates changes against
  `HarnessConfig`, strips any accidental API keys, preserves unrelated sections
  like `[mcp_servers]`, and writes atomically.
- **API keys** live in a dedicated user-private **`auth.json`** (`0600` file,
  `0700` parent directory, symlink-safe) managed by [AuthStore](../src/rath_cli/auth.py)
  and edited interactively via **`/connect`** (`Ctrl+X k`) using a masked
  `PasswordProcessor` input dialog that wipes its buffer immediately after
  saving and hot-enables the provider in `/model`.
- **`llama_cpp` base URL** can be configured directly from either `/settings`
  or `/connect → llama_cpp` and persisted to `[providers.llama_cpp] base_url`.
- **Credential precedence:** Shell environment variables (`OPENAI_API_KEY`,
  `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, `LLAMA_CPP_BASE_URL`, etc.) always
  take precedence over saved values in `auth.json` / `config.toml`, keeping CI
  and containerized runs predictable. An optional `--env-file <path>` flag is
  also supported when explicitly loading a `.env` file.

## Distribution, CI, and release checklist

- **Metadata & license:** [pyproject.toml](../pyproject.toml) declares MIT
  license metadata, keywords, classifiers, project URLs, and console scripts
  (`rath`, `rath-acp`, `rath-zen-proxy`) alongside [LICENSE](../LICENSE),
  [CONTRIBUTING.md](../CONTRIBUTING.md), and [CHANGELOG.md](../CHANGELOG.md).
- **CI workflow:** [.github/workflows/ci.yml](../.github/workflows/ci.yml) runs
  Ruff linting, `ty` static type checking, unit/integration/E2E pytest suites,
  `uv build`, and a clean virtual-environment wheel install smoke test without
  requiring any LLM API keys.

## Build and clean-install verification

```bash
rm -rf dist
uv build
uv venv /tmp/rath-smoke
uv pip install --python /tmp/rath-smoke/bin/python dist/*.whl
/tmp/rath-smoke/bin/rath --help
/tmp/rath-smoke/bin/rath-acp --help
```
