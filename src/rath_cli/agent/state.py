from dataclasses import dataclass, field
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator

from rath_cli.agent.events import RunMetrics
from rath_cli.tools.workflow import TodoItem, TodoWriteArgs
from rath_cli.types import FrozenModel, Message, ToolCallBlock, ToolResultBlock, Usage

RunStatus = Literal[
    "idle",
    "running",
    "completed",
    "budget_exceeded",
    "cancelled",
    "failed",
]


def _new_id() -> str:
    return uuid4().hex


def _zero_usage() -> Usage:
    return Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)


class ExecutionBudget(FrozenModel):
    """Optional hard limits that prevent runaway agent loops (unlimited by default)."""

    max_turns: int | None = Field(default=None, gt=0)
    max_tool_calls: int | None = Field(default=None, gt=0)
    max_duration_seconds: float | None = Field(default=None, gt=0)
    max_total_tokens: int | None = Field(default=None, gt=0)
    max_tool_output_chars: int = Field(default=16_000, gt=0)


class AgentConfig(FrozenModel):
    """Configuration for an Agent run."""

    model: str = Field(min_length=1)
    system: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)
    context_window: int | None = Field(default=None, ge=128)
    model_windows: dict[str, int] = Field(default_factory=dict)
    compact_threshold: float = Field(default=0.80, gt=0.0, lt=1.0)
    compact_target: float = Field(default=0.50, gt=0.0, lt=1.0)
    compact_mode: Literal["hybrid", "llm", "local"] = "hybrid"
    project_instructions: str | None = None
    skill_instructions: tuple[str, ...] = ()
    tool_timeout: float | None = Field(default=None, gt=0)
    max_provider_retries: int = Field(default=2, ge=0)
    max_retry_delay_seconds: float = Field(default=10.0, ge=0.0)
    retry_base_delay: float = Field(default=0.5, ge=0.0)
    retry_jitter: bool = True
    max_length_continuations: int = Field(default=3, ge=0)
    parallel_tool_execution: bool = True
    max_parallel_tools: int = Field(default=8, ge=1)
    budget: ExecutionBudget = Field(default_factory=ExecutionBudget)

    @model_validator(mode="after")
    def _validate_compaction_percentages(self) -> AgentConfig:
        if self.compact_target >= self.compact_threshold:
            raise ValueError("compact_target must be less than compact_threshold")
        return self


@dataclass
class AgentState:
    """Mutable execution state tracked across an agent run."""

    session_id: str = field(default_factory=_new_id)
    run_id: str = field(default_factory=_new_id)
    messages: list[Message] = field(default_factory=list)
    compacted_count: int = 0
    masked_until: int = 0
    summary: str = ""
    status: RunStatus = "idle"
    turns: int = 0
    tool_calls_executed: int = 0
    total_usage: Usage = field(default_factory=_zero_usage)
    todos: list[TodoItem] = field(default_factory=list)

    # Message indices are stable across compaction and branch replay.
    cancelled: set[int] = field(default_factory=set)
    summaries: dict[int, RunMetrics] = field(default_factory=dict)
    last_usage: Usage | None = None
    last_prompt_tokens: int | None = None
    last_prompt_msg_count: int = 0
    last_prompt_compacted_count: int = 0
    last_prompt_masked_until: int = 0
    learned_context_window: int | None = None

    def record_usage(self, usage: Usage | None) -> Usage:
        """Add one turn's token usage into ``total_usage`` and return the new total."""
        if usage is None:
            return self.total_usage

        self.last_usage = usage
        self.total_usage = self.total_usage.plus(usage)
        return self.total_usage

    def retain_completed(self, exchange: list[Message]) -> None:
        """Keep only calls with recorded results from an interrupted tool batch."""
        if len(exchange) < 2:
            return
        results = {
            b.tool_call_id: b
            for message in exchange[1:]
            for b in message.content
            if isinstance(b, ToolResultBlock)
        }
        calls = [
            b
            for b in exchange[0].content
            if isinstance(b, ToolCallBlock) and b.id in results
        ]
        if not calls:
            return
        self.messages.append(Message.assistant(calls))
        for call in calls:
            self.apply_result(call, results[call.id])
            self.messages.append(Message.tool_result(results[call.id]))

    def apply_result(self, call: ToolCallBlock, result: ToolResultBlock) -> None:
        if call.name == "todo_write" and not result.failed:
            try:
                self.todos = TodoWriteArgs.model_validate(call.arguments).todos
            except ValueError:
                # Legacy or redacted records may no longer validate.
                pass
