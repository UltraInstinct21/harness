# Dev Notes 11 — Extensibility: hooks, custom tools, skills and trust boundaries

[Stage 10](dev-notes-10.md) made configuration, retries, logging and usage
accounting predictable. Stage 11 makes the harness extensible so developers can
observe or customize agent execution, add custom tools and load Markdown skills
without modifying [the agent loop](../src/harness/agent/loop.py).

## Using the CLI

- `/skill` (or `/skills`) lists discovered Markdown skills from the user skills
  directory (`$HARNESS_SKILLS_DIR`, `$XDG_CONFIG_HOME/harness/skills`,
  `~/Library/Application Support/harness/skills` on macOS, or
  `%APPDATA%\harness\skills` on Windows) and workspace `skills/` or
  `.harness/skills/` folders.
- `/skill <name>` activates a skill for the current conversation; `/skill off <name>`
  or `/skill clear` deactivates it. Tab completion and inline suggestions include
  discovered skill names.
- `--skill <name>` (repeatable) activates one or more skills from the command
  line in either headless or TUI mode; `--skills-dir <path>` adds an extra
  discovery directory.
- When at least one skill is discovered, the CLI registers a read-only
  `load_skill` tool so the model can dynamically fetch a skill's full
  instructions only when relevant—never dumping all installed skills into every
  request.

## 11.1 Lifecycle hooks

[src/harness/hooks.py](../src/harness/hooks.py) provides `HookRegistry`,
`HookContext`, `HookDecision`, and `HookHandle` supporting both synchronous and
asynchronous callbacks registered with `hooks.register(...)` or `@hooks.on(...)`.
Hooks execute in deterministic `(priority, registration_order)` sequence and
follow three distinct failure policies:

| Hook event | Kind | Behavior & failure policy |
| --- | --- | --- |
| `run_started` | Observational | Fail-open: logs errors and continues |
| `before_context_compaction` | Intercept | Fail-closed: `HookDecision.reject(...)` skips compaction |
| `after_context_compaction` | Observational | Fail-open: observes compaction counts |
| `before_model_request` | Intercept / transform | Fail-closed: may return modified `ModelRequest` or reject the turn (`error_category="hook_rejected"`) |
| `after_model_response` | Observational | Fail-open: observes accumulated response |
| `before_tool_execution` | Intercept / transform | Fail-closed: may rewrite `ToolCallBlock` or reject execution; never bypasses `PermissionPolicy` |
| `after_tool_execution` | Transform | Fail-open: may modify or scrub `ToolResultBlock` before it enters history |
| `run_completed` | Observational | Fail-open: always fires on run exit (completed, budget exceeded, failed or cancelled) |

## 11.2 Custom tools

- `@tool(...)` in [src/harness/tools/base.py](../src/harness/tools/base.py)
  wraps either a single-Pydantic-model handler or a plain typed Python function
  (sync or async) into a `Tool`, automatically deriving its JSON schema.
- `Agent.register_tool(custom_tool, overwrite=...)` and
  `Agent.unregister_tool(name)` expose tool registration directly on `Agent`.
- Custom tools are not pre-classified as read-only or workspace-write tools, so
  `PermissionPolicy` safely prompts in `workspace`/`ask` modes and denies in
  `read_only` mode unless explicitly overridden.

## 11.3 Markdown-based skills

[src/harness/skills.py](../src/harness/skills.py) implements two-phase
progressive disclosure:

1. **Discovery (metadata only):** `SkillRegistry.discover(...)` scans direct
   `<skill-name>/SKILL.md` subdirectories, skips symlinks, parses optional YAML
   frontmatter (`name`, `description`), and records relative supporting resource
   paths inside each skill directory. Full instruction bodies are not loaded
   into context during discovery.
2. **On-demand loading:** `SkillRegistry.load(name)` reads `SKILL.md` on demand
   up to 16,384 bytes (marking truncation cleanly) and wraps the body with a
   source/trust framing header. Both users (`/skill <name>`, `--skill`) and
   models (`load_skill`, permitted in `DEFAULT_READ_ONLY_TOOLS`) use the same
   bounded loader.

## 11.4 Extension trust model

[src/harness/extensions.py](../src/harness/extensions.py) separates extensions
into four privilege tiers (`ExtensionKind`: `data`, `markdown`, `python`,
`process`):

- **Data-only** (TOML config values) and **Markdown instructions** (`AGENTS.md`,
  `SKILL.md`) cannot execute arbitrary code directly and cannot weaken
  `PermissionPolicy`.
- **Executable Python extensions** run in-process with full OS user privileges
  and access to environment secrets. `ExtensionManager.load_python_extension`
  raises `ExtensionTrustError` unless `trusted=True` is passed explicitly.
- In the CLI, `[extensions].enabled` is stripped from untrusted
  `<workspace>/.harness.toml` by [config.py](../src/harness/config.py) and is
  only loaded from trusted user configuration. Registered sync/async teardown
  callbacks run in reverse order via `await extension_manager.aclose()`.

## Walk through hooks and custom tools

Run this snippet from the repository root with `uv run python`:

```python
import asyncio
from harness import Agent, AgentConfig, HookContext, HookDecision, HookRegistry, PermissionPolicy, tool
from harness.types import (
    MessageEndEvent,
    ModelRequest,
    TextDeltaEvent,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)

class ScriptedProvider:
    name = "demo"
    def __init__(self):
        self.turn = 0
    async def stream(self, request: ModelRequest):
        self.turn += 1
        if self.turn == 1:
            yield ToolCallStartEvent(id="c1", name="double")
            yield ToolCallDeltaEvent(id="c1", arguments_delta='{"x": 21}')
            yield ToolCallEndEvent(id="c1")
            yield MessageEndEvent(finish_reason="tool_use")
        else:
            yield TextDeltaEvent(text="The answer is 42.")
            yield MessageEndEvent(finish_reason="stop")

@tool(description="Double an integer")
def double(x: int) -> str:
    return str(x * 2)

hooks = HookRegistry()

@hooks.on("before_tool_execution")
def audit_tool(ctx: HookContext) -> HookDecision:
    print(f"[hook] about to run tool: {ctx.payload.name}({ctx.payload.arguments})")
    return HookDecision.allow()

async def main() -> None:
    agent = Agent(
        ScriptedProvider(),
        AgentConfig(model="demo"),
        permission_policy=PermissionPolicy(mode="unrestricted"),
        hooks=hooks,
    )
    agent.register_tool(double)
    async for event in agent.run("Double 21"):
        if event.type == "run_completed" and event.final_message:
            print(event.final_message.text)

asyncio.run(main())
```

## Verification

Run the Stage 11 tests and full suite:

```bash
uv run pytest tests/test_stage11.py
uv run pytest
uv run ruff check .
```

[tests/test_stage11.py](../tests/test_stage11.py) verifies hook ordering,
fail-open vs. fail-closed error semantics, permission enforcement alongside
hooks, `@tool` + `agent.register_tool`, Markdown skill discovery/truncation,
`/skill` and `load_skill` progressive disclosure, `ExtensionTrustError` gating,
extension cleanup ordering, and CLI `--skill` / trusted-extension wiring.
