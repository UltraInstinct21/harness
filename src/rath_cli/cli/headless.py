"""Non-interactive headless runner with text and JSONL output modes."""

import asyncio
import sys
from contextlib import aclosing
from typing import Literal, TextIO

from rath_cli.agent import (
    Agent,
    AgentState,
    AgentTextDeltaEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
)
from rath_cli.cli.sessions import Conversation

OutputFormat = Literal["text", "jsonl"]

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BUDGET = 2
EXIT_CANCELLED = 130


async def run_headless(
    agent: Agent,
    prompt: str,
    *,
    output_format: OutputFormat = "text",
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    state: AgentState | None = None,
    conversation: Conversation | None = None,
) -> int:
    """Execute one agent run non-interactively and return a POSIX exit code.

    - In ``text`` mode: writes assistant text to ``stdout`` and diagnostics to ``stderr``.
    - In ``jsonl`` mode: writes one JSON-serialized ``AgentEvent`` per line to ``stdout``.
    """
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr

    exit_code = EXIT_OK
    wrote_text = False
    ends_with_newline = True

    try:
        async with aclosing(agent.run(prompt, state=state)) as events:
            async for event in events:
                if conversation is not None and state is not None:
                    conversation.record(event, state)
                if output_format == "jsonl":
                    out.write(event.model_dump_json() + "\n")
                    out.flush()

                match event:
                    case AgentTextDeltaEvent(text=text):
                        if output_format == "text" and text:
                            out.write(text)
                            out.flush()
                            wrote_text = True
                            ends_with_newline = text.endswith("\n")

                    case ToolExecutionStartedEvent(tool_call=call):
                        if output_format == "text":
                            err.write(f"[tool] {call.name}\n")
                            err.flush()

                    case ToolExecutionCompletedEvent(tool_name=name, result=res):
                        if output_format == "text" and res.is_error:
                            err.write(f"[tool error] {name}: {res.content}\n")
                            err.flush()

                    case RunCompletedEvent(stop_reason=reason):
                        if reason != "completed":
                            exit_code = EXIT_BUDGET
                            if output_format == "text":
                                err.write(f"[stopped] {reason}\n")
                                err.flush()

                    case RunFailedEvent(error=message):
                        exit_code = EXIT_ERROR
                        if output_format == "text":
                            err.write(f"[error] {message}\n")
                            err.flush()

                    case RunCancelledEvent():
                        exit_code = EXIT_CANCELLED
                        if output_format == "text":
                            err.write("[cancelled]\n")
                            err.flush()

    except asyncio.CancelledError:
        exit_code = EXIT_CANCELLED
        if output_format == "text":
            err.write("[cancelled]\n")
            err.flush()

    if output_format == "text" and wrote_text and not ends_with_newline:
        out.write("\n")
        out.flush()

    return exit_code
