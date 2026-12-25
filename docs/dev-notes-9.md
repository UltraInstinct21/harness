# Dev Notes 9 — Context management and compaction

[Stage 8](dev-notes-8.md) keeps the full conversation on disk. Stage 9 bounds
what the model receives on each turn. Compaction leaves the transcript and
original session entries intact.

## Using the CLI

- `/context` reports estimated input, the available input budget, reserved output,
  the context window and how many messages the current summary covers.
- `/usage` reports accumulated provider usage. A turn can process the same
  history again, so cumulative usage can exceed the context window.
- `/compact` extracts local excerpts from older messages without an API call.
- `/compact llm` sends older context to the active provider for a potentially
  billable summary. Tools are disabled. The summary request must itself fit.
  Empty, truncated or oversized summaries leave the old context in place.
  Reported usage still counts even if the summary is rejected.

For a deployment configured with an 8,192-token window, try
`uv run harness --continue --context-window 8192 --max-output-tokens 1024`.
This leaves 7,168 estimated input tokens including instructions and tools.

## How a request is built

1. [ContextBuilder](../src/harness/context.py) resolves the window from an
   explicit override, optional provider metadata, the library's
   `AgentConfig.model_windows` mapping, then a 32,768-token fallback. The
   fallback is an assumption. Set the actual deployment limit explicitly
   when metadata is unavailable, especially for local inference.
2. Output defaults to one quarter of the window capped at 4,096 tokens.
   The builder forwards this limit to the provider. Input estimates use
   roughly one token per three UTF-8 bytes of serialized content plus
   framing allowances. Tokenizers and provider accounting differ.
3. The CLI reads only the resolved workspace root's regular `AGENTS.md` at
   startup. It skips symlinks, ancestors and nested instruction files, reads
   up to 8,192 bytes of UTF-8 and marks truncation. The guidance is a
   user-level message before history. Application system instructions and
   the current task take precedence. Tool permission checks remain in force.
4. Above 85% of the input budget, the builder aims to retain recent exchanges
   within 65% and summarizes the older prefix. It keeps tool calls with their
   results. Large tool results get head and tail excerpts in the request,
   preserving IDs and error flags. Earlier runtime output limits still apply.
5. The local summary combines previous excerpts with newly covered messages.
   It can omit details in the middle. The builder checks the resulting size
   before committing. If the latest exchange or fixed overhead cannot fit,
   the agent emits a failure before sending an oversized request.
6. The session recorder appends a compaction record with the summary and the
   number of covered messages. Replay uses the selected branch's records.
   Branching before a compaction restores the earlier view.

## Walk through automatic compaction

Run this example with `uv run python` from the repository root. It builds a
request in memory without opening a session file or contacting a provider.

```python
from harness.agent import AgentConfig, AgentState
from harness.context import ContextBuilder
from harness.types import Message

builder = ContextBuilder.create(
    AgentConfig(model="example", context_window=1024, max_tokens=256),
    provider=None,
    tools=[],
)
history = [
    Message.user("Keep the public API stable."),
    Message.assistant("Inspection log " + "result " * 400),
    Message.user("Which tests should I run?"),
]
state = AgentState(messages=history.copy())
print(builder.report(state))
request = builder.request(state)
print(builder.report(state))

assert state.messages == history
assert state.compacted_count == 2
assert "Keep the public API stable." in request.messages[0].text
assert request.messages[-1] == history[-1]
assert request.max_tokens == 256
```

The 1,024-token window leaves 768 tokens for input. The inspection log alone
exceeds that budget. Calling `request()` replaces the first two messages in
the outgoing request with one summary and keeps the latest question verbatim.
The three original messages remain in `state.messages`.

### Following the state through a restart

- [AgentState](../src/harness/agent/state.py) keeps the summary and
  `compacted_count`. That count measures original messages covered by the
  summary. It does not count tokens, turns or JSONL lines.
- [The agent loop](../src/harness/agent/loop.py) builds the request before
  starting a model turn. A local overflow therefore consumes no provider call.
- [The CLI recorder](../src/harness/cli/sessions.py) saves the new summary
  when the turn starts. Manual compaction saves it immediately.
- [SessionTree.resume](../src/harness/session/models.py) restores the summary
  on the selected path. To inspect an omitted detail, use `/tree` to locate
  the original exchange or `/export` to read the full active branch.

## Small comparison

The four-message fixture in [test_context.py](../tests/test_context.py) puts
a constraint and decision in the first pair and a new task in the second.
These estimated input counts include framing, with no tools or project file.

| Strategy | Estimated tokens | Retained information |
| --- | ---: | --- |
| Full history | 512 | All three facts |
| Keep first pair | 461 | Constraint and decision |
| Sliding window of last pair | 59 | New task |
| Local excerpts | 385 | All three facts |
| Scripted summary plus last pair | 105 | All three facts |

The final row uses a supplied summary containing both older facts. It
illustrates the request size achievable with that text. It excludes the
summary call's cost and does not measure a live model's accuracy. Verify
important details against the full transcript before relying on a summary.

## Verification

Run `uv run pytest tests/test_context.py` for instruction discovery, window
selection, repeated compaction, tool pairing, overflow, failed summaries,
branch recovery and interactive commands. The tests use a scripted provider.

## When compaction cannot help

If the newest prompt alone exceeds the available input budget, split it into
smaller tasks. If fixed instructions and tool definitions consume the budget,
shorten the instructions or reduce the output reservation. Raise the context
window only after checking the deployment's actual limit.

If `/compact llm` cannot fit its own request, use `/compact`. Check the
result with `/context` and restate any critical constraint that the excerpts
missed before asking the agent to modify files.
