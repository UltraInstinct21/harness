<p>
  <img src="https://ultrainstinct21.github.io/rath-cli/brand/rath.png" width="160" alt="Rath">
</p>

**You steer. Intelligence drives.**

Rath (रथ) is an open-source, provider-agnostic coding agent harness built in Python. Run it interactively in your terminal (`rath`), automate tasks in headless JSONL mode, connect editors over ACP (`rath-acp`), or embed `rath_cli` directly as an async Python library.

[Documentation](https://ultrainstinct21.github.io/rath-cli/) · [CLI Reference](https://ultrainstinct21.github.io/rath-cli/#/reference) · [GitHub](https://github.com/UltraInstinct21/rath-cli) · [Changelog](https://github.com/UltraInstinct21/rath-cli/blob/main/CHANGELOG.md)

---

## Install & Quick Start

Requires Python 3.14+. Install globally with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install rath-cli
```

Launch `rath` inside any project directory — that directory becomes the default workspace for the session:

```bash
cd /path/to/your/project
rath
```

On first run without a configured provider, `rath` opens a setup wizard. Choose a provider, enter the requested connection details, and select a model. Rath sends a short test prompt and saves your settings after the test passes. Press Esc on the first screen to skip setup, or run `/connect` to return to it.

- **`/connect`** (`Ctrl+X k`) — manage provider API keys (stored privately with `0600` permissions in `~/.config/rath/auth.json`).
- **`/models`** (`Ctrl+X m`) — browse live provider models, filter by ID, or enter a custom ID.
- **`/settings`** (`Ctrl+X s`) — configure permission modes, compaction, budgets, retries, and `llama_cpp` base URL.

You can also target a directory explicitly or run headless prompts for scripting and CI:

```bash
rath /path/to/project
rath -p "Summarize this repository" --permission-mode read_only
echo "Find all TODOs" | rath --output jsonl --permission-mode read_only
```

## Features

- **Provider-agnostic streaming:** OpenAI, Anthropic, OpenRouter, OpenCode Zen (keyed & free), and local `llama.cpp` servers.
- **Interactive TUI & headless CLI:** Full-screen monochrome terminal interface with inline diff/approval review, task checklist, and scriptable `text` / `jsonl` modes.
- **Workspace-safe built-in tools:** `read_file`, `edit_file`, `write_file`, `list_dir`, `glob`, `grep`, `move_file`, `delete_file`, `shell`, `web_fetch`, `todo_write`, and `ask_user`, gated by `read_only`, `ask`, `workspace`, or `unrestricted` permission modes.
- **Branching sessions & compaction:** Persistent workspace-scoped JSONL sessions (`--continue`, `/sessions`, `/tree`, `/branch`, `/switch`) with percentage-based context compaction.
- **Extensible:** Markdown skills (`/skill` + `load_skill`), lifecycle hooks, stdio MCP servers (`/mcp`), and Agent Client Protocol support (`rath-acp`).
- **Library-first core:** Clean, UI-free async `rath_cli` package ready to embed in custom tools and workflows.

## Supported Providers

| Provider | ID | Configuration |
| --- | --- | --- |
| OpenAI | `openai` | `/connect` or `OPENAI_API_KEY` |
| Anthropic | `anthropic` | `/connect` or `ANTHROPIC_API_KEY` |
| OpenRouter | `openrouter` | `/connect` or `OPENROUTER_API_KEY` |
| OpenCode Zen | `opencode_zen` | `/connect` or `OPENCODE_ZEN_API_KEY` |
| OpenCode Zen (Free) | `opencode_zen_free` | Keyless (ready out of the box) |
| llama.cpp | `llama_cpp` | Local server via `/connect`, `/settings`, or `LLAMA_CPP_BASE_URL` (default `http://127.0.0.1:8000/v1`) |

## Essential TUI Commands

| Command | Shortcut | Action |
| --- | --- | --- |
| `/connect` | `Ctrl+X k` | Add or manage provider API keys and `llama_cpp` URL |
| `/models` | `Ctrl+X m` | Browse live catalogs and switch the active model |
| `/settings` | `Ctrl+X s` | Edit and save defaults to `~/.config/rath/config.toml` |
| `/permissions` | — | Switch permission mode (`read_only`, `ask`, `workspace`, `unrestricted`) |
| `/sessions` | `Ctrl+X l` | Browse, resume, or start workspace sessions |
| `/diff` | — | Review workspace git changes and session edits |
| `/mcp` | — | Inspect connected MCP servers and tools |
| `/help` | `Ctrl+P` | Search all commands and keybindings |

## Python Library Usage

```python
import asyncio
from contextlib import aclosing
from pathlib import Path
from pydantic import SecretStr
from rath_cli import (
    Agent, AgentConfig, AgentState, AgentTextDeltaEvent,
    LocalRuntime, PermissionPolicy, ProviderConfig,
    ToolRegistry, create_default_registry, register_builtin_tools,
)

async def main() -> None:
    runtime = LocalRuntime(Path.cwd())
    tools = register_builtin_tools(ToolRegistry(), runtime)
    provider = create_default_registry().create(
        ProviderConfig(provider="openai", api_key=SecretStr("..."))
    )
    agent = Agent(
        provider=provider,
        config=AgentConfig(model="gpt-4o"),
        tools=tools,
        permission_policy=PermissionPolicy(mode="workspace"),
    )

    async with provider:
        async with aclosing(agent.run("List the files here.", state=AgentState())) as events:
            async for event in events:
                if isinstance(event, AgentTextDeltaEvent):
                    print(event.text, end="", flush=True)

asyncio.run(main())
```

## License

[MIT](https://github.com/UltraInstinct21/rath-cli/blob/main/LICENSE)
