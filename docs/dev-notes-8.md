# Dev Notes 8 — Session Persistence and Conversation Branching

[Dev Notes 7](./dev-notes-7.md) introduced the interactive and headless CLI.
Stage 8 gives both modes a shared conversation history. The goal is to close
Harness, reopen it in the same workspace, and continue from any saved point
without repeating a tool execution.

## What survives a restart

The CLI creates a session on the first prompt in interactive, single-prompt,
and piped modes. Opening the TUI or using `/new` alone leaves the most recent
session intact. Both clients feed the same recorder. Library callers can
continue to use `Agent.run` entirely in memory.

| Action | Behavior |
| --- | --- |
| `harness --continue` or `/resume` | Load the most recently modified session in the resolved workspace. |
| `harness --session ID` or `/resume ID` | Load a full ID or an unambiguous prefix. |
| `/sessions` | List IDs, last activity time in UTC and model. The current session has a star. |
| `/tree` | Show entry IDs, message previews, tool names, model changes and run outcomes. |
| `/branch ID` | Append a branch marker under the selected entry and restore context through that point. |
| `/branches` and `/switch ID` | Find a leaf and persist the active selection. |
| `/export [path]` | Write only the selected ancestry, including metadata and tool records, to a new file. Relative paths start at the workspace. The default is `session-<id>.jsonl`. |
| `/new` | Clear the transcript, usage and temporary approvals. Keep the old session on disk. |

The session ID identifies a file. Entry IDs identify points inside it. The
root entry uses the session ID. For example, after an assistant proposes a fix,
run `/tree`, fork at the earlier user prompt and request another approach.
Switch back with the original tip from `/branches`. The original response
remains accessible. Both branches see the same working directory and edits.

## How branching works

The file records events in the order they happened. The model sees only the
messages on the selected path. A `branch` marker starts a new path at its
parent. A `switch` marker selects an existing tip without creating another
leaf. This distinction keeps repeated navigation from cluttering `/branches`.

### Try it without a provider

Run this example with `uv run python` from the repository root. It creates an
isolated session, forks after a user message, then reopens the store to check
that the selected branch survived the restart.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from harness.session import JsonlSessionStore, MessageEntry, Metadata
from harness.types import Message

with TemporaryDirectory() as directory:
    store = JsonlSessionStore(Path(directory))
    root = store.create(
        Metadata(workspace=directory, provider="openai", model="example")
    ).root
    question = MessageEntry(parent_id=root.id, data=Message.user("Pick a cache."))
    store.append(root.id, question)

    first = MessageEntry(parent_id=question.id, data=Message.assistant("Redis"))
    store.append(root.id, first)
    fork = store.branch(root.id, question.id)
    second = MessageEntry(parent_id=fork.active, data=Message.assistant("SQLite"))
    store.append(root.id, second)

    assert store.load(root.id).leaves == {first.id, second.id}
    store.switch(root.id, first.id)
    reopened = JsonlSessionStore(Path(directory))
    assert [m.text for m in reopened.resume(root.id).messages] == [
        "Pick a cache.", "Redis"
    ]
    assert reopened.resume(root.id, second.id).messages[-1].text == "SQLite"
```

Only one copy of the question is stored. `SessionTree.path()` follows parent
IDs from the chosen tip to the root, then reverses the sequence. Once the
file is loaded, this walk visits one branch and uses no recursion.

## Implementation audit

| Source | Responsibility |
| --- | --- |
| `session/models.py` | Typed schema v1 records, parent validation, iterative ancestry traversal, model selection, message and usage reconstruction. |
| `session/base.py` and `session/__init__.py` | Public storage protocol and exports under `harness.session`. |
| `session/jsonl.py` | Workspace partitioning, file permissions, read/write locks, tail repair and append validation. |
| `session/redaction.py` | Shared filtering for saved content and new prompt history entries. |
| `cli/sessions.py` | Convert agent events to records, track each writer's tip, resolve prefixes, render tree lines and export the active path. |
| `cli/app.py` and `cli/headless.py` | Select the session before model resolution and keep durable records separate from stdout events. |
| `cli/commands.py`, `cli/tui.py` and `cli/render.py` | Commands, help, completion names, saved Markdown transcript, tool status, provider selection and error handling. |
| `agent/loop.py` | Place valid tool results immediately after the assistant calls before reporting malformed calls as user feedback. This keeps mixed responses replayable. |

### Record lifecycle

Each line has a UUID in hex, parent ID, UTC timestamp, schema version, type
and data. A session starts with workspace, provider and model. A run records
the user prompt, a marker per model turn, per-turn usage when available,
completed assistant messages and actual tool results. Model changes and run
outcomes have their own entries. A run outcome includes the run ID and stop
reason. Partial streaming text and raw provider errors are excluded.
Compaction records can round-trip. Using summaries to replace context belongs
to Stage 9.

The recorder uses the message the agent actually added. This matters for
malformed calls, whose feedback is a user message. Replay buffers each
assistant tool exchange until every call ID has a matching result. An
interrupted exchange remains visible in the log but is omitted from model
history, including any partial results. Observed tool executions still count
toward historical usage. Resuming does not execute anything. A tool may already
have modified files before interruption. Inspect those files before retrying.

The current path determines model, messages, turns, tool count and token totals.
A fresh run receives fresh per-run turn and tool budgets. Explicit CLI model
and provider options can override saved defaults. Credentials come from the
current environment. Supply any needed system instruction again. Permission
mode comes from the current launch or TUI. Navigation clears session approvals.

### Storage and failure behavior

- Default storage is `~/.harness/sessions/<sha256-of-resolved-workspace>/<id>.jsonl`.
  `HARNESS_SESSION_DIR` replaces the base above the hash. Moving a workspace
  changes its partition. New session directories use mode 0700. Logs and
  exports use 0600. Export refuses existing files.
- Readers take shared POSIX locks. Writers hold an exclusive lock through
  validation, append, flush and fsync. Each writer links to its own last
  entry. Concurrent continuations can create siblings. The last committed
  selection or append determines the default tip on restart.
- An in-memory ID index avoids rereading the entire log on each local append.
  A changed file identity, size or modification metadata invalidates it.
  Loading and listing session details still scan complete logs. Lock waits,
  fsync and large transcript rendering can pause the TUI on slow storage.
- A newline commits a record. Readers ignore an unterminated tail. The next
  writer removes that tail before appending. Invalid complete records, unknown
  versions, duplicate IDs and missing parents produce errors. Preserve a copy
  before manually repairing corruption. A session without a complete root
  cannot be restored.
- A TUI write failure stops the turn and requires recovery via `/resume` or
  `/new`. Headless storage failures exit with code 1. Exports contain the
  selected history and may include records from interrupted turns.
- Session files are plaintext. The recorder excludes provider configuration,
  system prompts, authorization settings and raw errors. It filters configured
  API key values, common credential fields and recognizable header patterns in
  content. Arbitrary secrets in source files, prompts or tool output can still
  survive. Existing shell and prompt histories are untouched. Review exports
  before sharing. This implementation targets local POSIX filesystems.

## Verification

`tests/test_sessions.py` exercises empty sessions, ID validation, invalid
records, unsupported versions, interrupted writes, 40 concurrent appends,
branch-specific usage, export isolation, credential filtering, incomplete
tools and a 1,100-message chain. `tests/test_cli.py` covers CLI restart,
workspace isolation, provider and model restoration, mixed tool calls, TUI
navigation, prompt history filtering and a simulated full disk.

A separate smoke test launched two Python processes with a scripted provider
and a temporary session directory. The second process received the original
prompt and answer followed by the new prompt. Neither process used a live API.


## Key takeaways

- **Two JSONL formats serve different readers.** Headless `--output jsonl`
  streams agent events to automation. The session file contains versioned
  entries linked by parent ID. Use `/export` for a saved conversation.
- **Recovery depends on two boundaries.** A newline establishes a complete
  record. Matching results for every tool call establish a complete exchange.
  A file can pass the first check while the last exchange is still pending.
- **Storage growth and model context are separate concerns.** Stage 9 will
  decide which messages and summaries fit into a model request while keeping
  the original branch available for inspection.
