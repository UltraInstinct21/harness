# Harness

A Python coding agent you can run in a terminal, drive from a script, or embed in an application. Harness streams model replies, executes tools under a permission policy, and saves conversations you can resume or branch.

[Interactive course](https://ultrainstinct21.github.io/harness/) · [CLI and tool reference](https://ultrainstinct21.github.io/harness/#/reference) · [Architecture](https://ultrainstinct21.github.io/harness/#/architecture) · [Development notes](docs/)

## Quick start

Install [uv](https://docs.astral.sh/uv/), then clone the repository. Harness requires Python 3.14 or later.

```bash
git clone https://github.com/UltraInstinct21/harness.git
cd harness
uv sync
```

Choose a provider and set its credentials in your environment or a local `.env` file. This example uses OpenRouter.

```dotenv
PROVIDER=openrouter
MODEL_ID=openai/gpt-4o
OPENROUTER_API_KEY=your-key
```

Start with a read-only question, then open the interactive terminal to review proposed changes.

```bash
uv run harness --permission-mode read_only -p "Where are tool calls validated?"
uv run harness --permission-mode ask
```

Use `--workspace PATH` to work in another project. For automation, pipe a prompt to stdin and read one event per line from stdout.

```bash
echo "Find the tests for session replay" | uv run harness --output jsonl --permission-mode read_only --max-turns 6
```

## Providers

Set `PROVIDER` and `MODEL_ID` for defaults. Override either for a single run with `--provider` and `--model`. Choose a model that supports streaming and tool calls.

| Provider | ID | Configuration |
| --- | --- | --- |
| OpenAI | `openai` | `OPENAI_API_KEY` |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` |
| OpenCode Zen | `opencode_zen` | `OPENCODE_ZEN_API_KEY` and a Chat Completions model such as `qwen3.8-flash` |
| llama.cpp | `llama_cpp` | `LLAMA_CPP_BASE_URL` defaults to `http://127.0.0.1:8000/v1`. Set `LLAMA_CPP_API_KEY` if the server requires one. |

For local inference, start `llama-server` separately and use the model ID it serves. Use `--context-window` to specify the deployment limit explicitly.

## Built-in tools

Use `/tools` to inspect the active registry. The CLI includes 11 tools in headless mode and adds `ask_user` in the interactive terminal.

| Task | Tools | Behavior |
| --- | --- | --- |
| Explore | `list_dir`, `glob`, `grep` | Inspect directory structure, match paths, or search file contents by regex or literal text. |
| Read | `read_file` | Read a file or an inclusive, one-based range of lines. |
| Change | `write_file`, `edit_file` | Write complete files or apply ordered text replacements in a single write. |
| Organize | `move_file`, `delete_file` | Move or rename paths, or remove files and directories. Non-empty directories require explicit recursion. |
| Verify | `shell` | Run a command with a working directory and timeout. |
| Research | `web_fetch` | Fetch an HTTP(S) resource as Markdown, plain text, or raw content. |
| Coordinate | `todo_write`, `ask_user` | Replace the current checklist or pause for clarification. |

### Permissions and limits

| `--permission-mode` | Explore, read and coordinate | Change and organize | Shell and web |
| --- | --- | --- | --- |
| `read_only` | Allow | Deny | Deny |
| `ask` | Allow | Ask | Ask |
| `workspace` (default) | Allow | Allow | Ask |
| `unrestricted` | Allow | Allow | Allow |

Headless runs deny calls that require approval. File tools stay inside the workspace by default. Shell commands run with your OS account’s permissions. Use an isolated environment for untrusted projects.

Run budgets are optional. Set `--max-turns`, `--max-tool-calls`, `--max-duration` (seconds), or `--max-total-tokens` to bound a run.

## Interactive workflow

Press **Ctrl+X**, then `m` for models, `l` for sessions, `y` to copy the selection or latest message, or `d` to expand the latest tool call. Use `/help` for available commands.

| Goal | Command |
| --- | --- |
| Continue a conversation | `uv run harness --continue` or `uv run harness --session ID` |
| Browse saved sessions | `/sessions`, `/resume ID`, `/new` |
| Try another approach | `/tree`, `/branch ID`, `/branches`, `/switch ID` |
| Export the selected branch | `/export review.jsonl` |
| Check the next request or cumulative usage | `/context`, `/usage` |
| Summarize older messages | `/compact` locally or `/compact llm` through the provider, which may incur charges |

Saved branches share the same files. Switching branches restores conversation history without undoing edits or running tools again. Sessions live under `~/.harness/sessions/<workspace-hash>/`. Set `HARNESS_SESSION_DIR` to change the base directory. Logs and exports are plaintext and may contain sensitive tool output.

## How it works

```mermaid
flowchart LR
    CLI["Terminal / headless CLI"] --> Agent["Agent loop"]
    CLI <--> Store["JSONL sessions"]
    Agent --> Context["Context builder"]
    Context --> Provider["Model provider"]
    Provider -->|Streamed events| Agent
    Agent -->|Tool request| Policy["Permission policy"]
    Policy -->|Approved| Tools["Tool registry"]
    Tools -->|Result| Agent
```

The CLI reads project guidance from the workspace root’s `AGENTS.md`. Before each model turn, Harness budgets for instructions, tools and the reply. With a known window, it starts compacting above 85% of the input budget and targets 65% for recent exchanges and fixed overhead. Library callers can tune these ratios with `AgentConfig.compact_threshold` and `AgentConfig.compact_target`. If the window is unknown, automatic compaction pauses. The full branch stays on disk.

[Stage 9](docs/dev-notes-9.md) introduced context management. Recent updates expanded the tool registry, added searchable terminal pickers and made run budgets optional. The [12-lesson course](https://ultrainstinct21.github.io/harness/#/guide/chapter-0-first-stream) walks through the implementation from the first streamed reply.

## Development

```bash
uv run pytest -q
uv run ruff check
cd site
npm ci
npm run dev
```

Run `npm run build` in `site/` to verify the production site. [GitHub Actions](.github/workflows/deploy-pages.yml) publishes it to GitHub Pages.
