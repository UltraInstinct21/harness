from typing import Annotated, Literal

from pydantic import Field

from rath_cli.types import (
    FrozenModel,
    Message,
    ToolCallBlock,
    ToolResultBlock,
    Usage,
)

StopReason = Literal[
    "completed",
    "max_turns",
    "max_tool_calls",
    "max_duration",
    "max_tokens",
]


class RunStartedEvent(FrozenModel):
    type: Literal["run_started"] = "run_started"
    run_id: str
    session_id: str
    model: str


class TurnStartedEvent(FrozenModel):
    type: Literal["turn_started"] = "turn_started"
    run_id: str
    turn: int


class RetryScheduledEvent(FrozenModel):
    type: Literal["retry_scheduled"] = "retry_scheduled"
    run_id: str
    turn: int
    attempt: int
    delay_seconds: float
    error: str


class ContextCompactedEvent(FrozenModel):
    type: Literal["context_compacted"] = "context_compacted"
    run_id: str
    compacted_count: int
    total_messages: int


class AgentTextDeltaEvent(FrozenModel):
    type: Literal["text_delta"] = "text_delta"
    run_id: str
    turn: int
    text: str


class MessageCompletedEvent(FrozenModel):
    type: Literal["message_completed"] = "message_completed"
    run_id: str
    turn: int
    message: Message
    finish_reason: str | None = None


class ToolExecutionStartedEvent(FrozenModel):
    type: Literal["tool_execution_started"] = "tool_execution_started"
    run_id: str
    turn: int
    tool_call: ToolCallBlock


class ToolExecutionCompletedEvent(FrozenModel):
    type: Literal["tool_execution_completed"] = "tool_execution_completed"
    run_id: str
    turn: int
    tool_name: str
    result: ToolResultBlock


class UsageUpdatedEvent(FrozenModel):
    type: Literal["usage_updated"] = "usage_updated"
    run_id: str
    turn: int
    turn_usage: Usage
    total_usage: Usage


class RunMetrics(FrozenModel):
    """Durations in seconds for one submitted prompt."""

    elapsed: float
    model: float
    approval: float = 0
    question: float = 0
    tools: float = 0
    retry: float = 0
    first_activity: float | None = None
    first_text: float | None = None
    first_tool: float | None = None
    usage: Usage
    complete: bool

    @property
    def rate(self) -> float | None:
        if not self.complete or self.model <= 0 or self.usage.completion_tokens is None:
            return None
        return self.usage.completion_tokens / self.model


class RunCompletedEvent(FrozenModel):
    metrics: RunMetrics | None = None
    type: Literal["run_completed"] = "run_completed"
    run_id: str
    final_message: Message | None = None
    stop_reason: StopReason = "completed"
    turns: int = 0
    total_usage: Usage = Field(
        default_factory=lambda: Usage(
            prompt_tokens=0, completion_tokens=0, total_tokens=0
        )
    )


class RunCancelledEvent(FrozenModel):
    type: Literal["run_cancelled"] = "run_cancelled"
    run_id: str
    turns: int = 0
    total_usage: Usage = Field(
        default_factory=lambda: Usage(
            prompt_tokens=0, completion_tokens=0, total_tokens=0
        )
    )


class RunFailedEvent(FrozenModel):
    type: Literal["run_failed"] = "run_failed"
    run_id: str
    error: str
    retryable: bool = False
    error_category: str | None = None


AgentEvent = Annotated[
    RunStartedEvent
    | TurnStartedEvent
    | RetryScheduledEvent
    | ContextCompactedEvent
    | AgentTextDeltaEvent
    | MessageCompletedEvent
    | ToolExecutionStartedEvent
    | ToolExecutionCompletedEvent
    | UsageUpdatedEvent
    | RunCompletedEvent
    | RunCancelledEvent
    | RunFailedEvent,
    Field(discriminator="type"),
]
