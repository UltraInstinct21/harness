from dataclasses import dataclass, field
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator

from harness.tools.workflow import TodoItem
from harness.types import FrozenModel, Message, Usage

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
    compact_threshold: float = Field(default=0.85, gt=0.0, lt=1.0)
    compact_target: float = Field(default=0.65, gt=0.0, lt=1.0)
    project_instructions: str | None = None
    tool_timeout: float | None = Field(default=30.0, gt=0)
    max_provider_retries: int = Field(default=2, ge=0)
    max_retry_delay_seconds: float = Field(default=10.0, ge=0.0)
    retry_base_delay: float = Field(default=0.5, ge=0.0)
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
    summary: str = ""
    status: RunStatus = "idle"
    turns: int = 0
    tool_calls_executed: int = 0
    total_usage: Usage = field(default_factory=_zero_usage)
    todos: list[TodoItem] = field(default_factory=list)

    def record_usage(self, usage: Usage | None) -> Usage:
        """Add one turn's token usage into ``total_usage`` and return the new total."""
        if usage is None:
            return self.total_usage

        prompt = (self.total_usage.prompt_tokens or 0) + (usage.prompt_tokens or 0)
        completion = (self.total_usage.completion_tokens or 0) + (
            usage.completion_tokens or 0
        )
        added_total = usage.total_tokens
        if added_total is None:
            added_total = (usage.prompt_tokens or 0) + (usage.completion_tokens or 0)
        total = (self.total_usage.total_tokens or 0) + added_total

        self.total_usage = Usage(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total,
        )
        return self.total_usage
