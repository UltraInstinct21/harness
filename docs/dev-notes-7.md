# Dev Notes 7 — Monochrome Interactive TUI, Slash Commands & Headless CLI

Building on [Dev Notes 6](./dev-notes-6.md), Stage 7 turns the bare `input()` loop into a full terminal application built with Typer, Rich, and Prompt Toolkit—featuring a strict monochrome dark-mode TUI with a permanently pinned bottom chat bar, context-aware slash-command autocomplete and inline auto-suggestions, live Markdown rendering, and a clean headless mode (`text` and `jsonl`) while keeping all UI dependencies strictly out of the core harness library.

## Goal of This Milestone

Deliver a clean, usable interactive terminal experience and an automation-ready headless CLI (`harness -p ... --output jsonl` and piped stdin) without coupling `Agent`, `ModelProvider`, `ToolRegistry`, or `LocalRuntime` to any UI library.

## What's Done

### 1. Monochrome Dark-Mode Theme & Terminal Sanitization (`src/harness/cli/theme.py`)
- Defined `MONOCHROME_THEME`, `PROMPT_STYLE`, and `MONOCHROME_CODE_THEME` (a custom dark `#161616` Pygments style) using only shades of black, grey, and white—overriding Rich's default bright Markdown and syntax colors.
- Added `sanitize_terminal_text()` to strip ANSI CSI, OSC, and unsafe control sequences from untrusted model and tool output before rendering.

### 2. Markdown & Event Renderer (`src/harness/cli/render.py`)
- Implemented `build_markdown()`, `render_to_ansi()`, and `TerminalRenderer` consuming `AgentEvent`s.
- Renders assistant responses as monochrome Rich Markdown (headings, emphasis, lists, inline code, fenced dark-mode code blocks), compact tool summaries (`▸` / `✓` / `×`), monochrome unified diff panels for `edit_file`, approval boxes, usage footers, and hairline tables (`box.SIMPLE`).

### 3. Slash Commands, Autocomplete & Inline Auto-Suggestions (`src/harness/cli/commands.py`)
- Implemented `SessionContext` and all 7 slash commands: `/help`, `/model [name]`, `/new`, `/tools`, `/usage`, `/permissions [mode]`, and `/exit`.
- Added `SlashCommandCompleter` (floating dropdown with descriptions for commands, `/permissions` modes `read_only`/`ask`/`workspace`/`unrestricted`, and `/model` candidates) and `SlashAutoSuggest` (grey inline ghost text accepted via `Tab` or `Right Arrow`).

### 4. Pinned-Bar Monochrome TUI (`src/harness/cli/tui.py`)
- Built `HarnessTUI` on `prompt_toolkit.Application(full_screen=True, mouse_support=True)` with a fixed layout: 1-line header → scrollable Rich-ANSI transcript → hairline divider → **pinned bottom chat bar** (expands up to 6 lines for multiline prompts via `Alt+Enter` / `Ctrl+J`) → 1-line status bar.
- Renders live streaming Markdown in the transcript, supports `PageUp`/`PageDown` and mouse-wheel scrolling with automatic stick-to-bottom, handles inline `[y/s/n]` tool approvals directly from the bottom bar via an `asyncio.Future`, cancels only the active turn on `Ctrl+C`, and exits cleanly on `Ctrl+D` or `/exit`.

### 5. Typer CLI & Headless Mode (`src/harness/cli/app.py`, `headless.py`)
- Wired `harness` (`--prompt`/`-p`, `--model`/`-m`, `--provider`, `--workspace`/`-w`, `--permission-mode`, `--output`/`-o`, `--system`, `--max-turns`), `resolve_provider_and_model()` (supporting `provider/model` while preserving OpenRouter slugs), and automatic piped stdin detection (`echo "..." | harness`).
- Implemented `run_headless()` with strict `stdout`/`stderr` separation (`text` and `jsonl` modes), `approval_handler=None` (never blocks), and POSIX exit codes: `0` (completed), `1` (error), `2` (budget exceeded), `130` (cancelled).

### 6. Tests (`tests/test_cli.py`, `247 passed`)
- Added 10 tests covering escape sanitization, `provider/model` resolution, slash commands, `SlashCommandCompleter` & `SlashAutoSuggest`, monochrome Markdown ANSI output, `HarnessTUI` live Markdown streaming & slash commands, headless `text`/`jsonl` modes and exit codes, Typer CLI flags, and an automated boundary test asserting zero `typer`/`rich`/`prompt_toolkit` imports anywhere outside `src/harness/cli/`.

## Key Takeaways

- **Pygments `"bw"` is light-mode**: Rich's built-in `"bw"` code theme emits bright white backgrounds (`48;2;255;255;255`); defining a small custom `PygmentsStyle` subclass keeps fenced code blocks truly dark monochrome (`#161616`).
- **Keeping the chat bar pinned**: Using `prompt_toolkit.Application` with a `FloatContainer` + `HSplit` keeps the input bar docked permanently at the bottom while automatically positioning the completion menu above the cursor—without adding Textual as a dependency.
- **Library-first enforced by tests**: A 10-line AST/text scan test in `tests/test_cli.py` guarantees UI libraries never creep into `agent/`, `provider/`, `tools/`, `runtime/`, or `permissions.py`.

## Next Steps

- Stage 8: Session persistence (append-only JSONL storage with UUIDs and UTC timestamps), resuming prior sessions, and conversation branching.
