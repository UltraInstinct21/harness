# Dev Notes 13 — ACP interoperability

[Stage 12](dev-notes-12.md) made Harness an MCP client talking downstream to
external tool servers. Stage 13 makes Harness an **Agent Client Protocol (ACP)**
agent talking upstream to editors, IDEs, and external clients over `stdio`
without going through the interactive TUI.

## Running Harness as an ACP agent

Start the stdio ACP server with `harness-acp` (for example from an ACP-capable
editor such as Zed or a custom client):

```bash
uv run harness-acp \
  --model openai/gpt-4o \
  --permission-mode workspace \
  --log-level INFO \
  --log-file ~/.harness/logs/acp.jsonl
```

In ACP mode, `stdout` is strictly reserved for newline-delimited JSON-RPC 2.0
frames. Structured logs go only to `--log-file` or `stderr`.

## Adapter architecture

All ACP code lives in [src/harness/acp/](../src/harness/acp/)—core modules
under `src/harness/` never import `acp` (enforced by
`test_core_agent_has_no_acp_dependencies` in
[tests/test_stage13.py](../tests/test_stage13.py)).

| Module | Responsibility |
| --- | --- |
| [mapping.py](../src/harness/acp/mapping.py) | Pure translation between Harness `AgentEvent`s, `StopReason`, `PermissionMode`, `ApprovalOutcome`, `TodoItem`s, and `acp.schema` models |
| [agent.py](../src/harness/acp/agent.py) | `HarnessAcpAgent(acp.Agent)` managing per-session state, streaming `session/update` notifications, remote `request_permission`, `load_session` replay, and cancellation |
| [cli.py](../src/harness/acp/cli.py) | `harness-acp` stdio entry point wiring layered config, logging, and provider lifecycle around `acp.run_agent(...)` |

## Session lifecycle, permissions, and cancellation

1. **Capability negotiation (`initialize`):** Advertises `load_session=True`
   and `prompt_capabilities.embedded_context=True` along with agent metadata
   (`name="harness"`).
2. **Per-session isolation (`session/new` & `session/load`):** Each ACP
   `session_id` owns its own `AgentState`, `LocalRuntime(cwd)`, `ToolRegistry`
   (including built-in tools and workspace `load_skill`), `PermissionPolicy`,
   persisted `Conversation`, `asyncio.Lock`, and active prompt `asyncio.Task`.
   Calling `load_session` restores the persisted `SessionTree` from
   [JsonlSessionStore](../src/harness/session/jsonl.py) and replays prior user,
   assistant, and tool history via `session/update` notifications.
3. **Streaming updates (`session/prompt`):**
   - `AgentTextDeltaEvent` → `AgentMessageChunk`
   - `ToolExecutionStartedEvent` → `ToolCallStart` (with `kind` classification: `read`, `edit`, `delete`, `move`, `search`, `execute`, `fetch`, `think`, `other`)
   - `ToolExecutionCompletedEvent` → `ToolCallProgress` (`completed` or `failed`)
   - `todo_write` updates → `AgentPlanUpdate`
4. **Remote permissions (`session/request_permission`):**
   [HarnessAcpAgent](../src/harness/acp/agent.py) passes an async
   `ApprovalHandler` into `PermissionPolicy`. When a tool requires approval,
   the agent invokes `conn.request_permission(...)` with `allow_once`,
   `allow_always` (mapped to `allow_session`), and `reject_once` (`deny`).
   Editors can also switch permission modes via `set_session_mode`
   (`read_only`, `ask`, `workspace`, `unrestricted`).
5. **Cancellation (`session/cancel`):** Cancels only that session's active
   `asyncio.Task`. `Agent.run` rolls back any dangling assistant tool calls via
   `retain_completed`, records the cancellation, and `prompt()` returns
   `PromptResponse(stop_reason="cancelled")` while keeping the session alive.

## Walk through ACP event and permission translation

Run this snippet from the repository root with `uv run python`:

```python
import acp
from acp import schema as acp_schema
from harness.acp import (
    event_to_session_updates,
    map_permission_outcome,
    map_stop_reason,
)
from harness.agent import AgentTextDeltaEvent, ToolExecutionStartedEvent
from harness.types import ToolCallBlock

chunk = event_to_session_updates(AgentTextDeltaEvent(run_id="r1", turn=1, text="Hello ACP"))[0]
tool_start = event_to_session_updates(
    ToolExecutionStartedEvent(
        run_id="r1",
        turn=1,
        tool_call=ToolCallBlock(id="t1", name="read_file", arguments={"path": "README.md"}),
    )
)[0]
outcome = map_permission_outcome(
    acp.RequestPermissionResponse(
        outcome=acp_schema.AllowedOutcome(outcome="selected", option_id="allow_always")
    )
)
print(chunk.session_update, "->", chunk.content.text)
print(tool_start.session_update, "->", tool_start.kind, tool_start.title)
print("permission:", outcome, "| stop:", map_stop_reason("completed"))
```

## Verification

Run the Stage 13 tests (including a real stdio subprocess wire test using
`acp.spawn_agent_process`) and full suite:

```bash
uv run pytest tests/test_stage13.py
uv run pytest
uv run ruff check .
```

[tests/test_stage13.py](../tests/test_stage13.py) verifies the zero-ACP-in-core
boundary, event/mode/permission mapping, streaming prompts and tool updates,
remote `request_permission` (`reject_once`, `allow_once`, `allow_always`),
`set_session_mode`, mid-tool `cancel` rollback, `load_session` replay across
restarts, and real stdio JSON-RPC interoperability.
