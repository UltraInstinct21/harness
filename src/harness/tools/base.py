import inspect
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from harness.types import ToolDetails, ToolSpec

# Both OpenAI and Anthropic restrict tool names to [a-zA-Z0-9_-], max 64 chars.
_TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
DEFAULT_MAX_OUTPUT_CHARS = 16_000


def truncate_head_tail(
    text: str,
    max_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    *,
    spill_dir: Path | None = None,
    label: str = "output",
) -> str:
    """Keep the head (~60%) and tail (~40%) of oversized output with a clear marker.

    When ``spill_dir`` is provided and truncation occurs, the full untruncated
    text is written to a file inside ``spill_dir`` and its path is included in
    the truncation marker.
    """
    if len(text) <= max_chars:
        return text

    saved_note = ""
    if spill_dir is not None:
        spill_dir.mkdir(parents=True, exist_ok=True)
        spill_path = spill_dir / f"{label}-{uuid4().hex[:8]}.txt"
        spill_path.write_text(text, encoding="utf-8")
        saved_note = f"; full output saved to {spill_path}"

    head_chars = int(max_chars * 0.6)
    tail_chars = max_chars - head_chars
    omitted = len(text) - max_chars
    marker = f"\n... [truncated {omitted} chars{saved_note}] ...\n"

    if tail_chars <= 0:
        return text[:max_chars] + marker
    return text[:head_chars] + marker + text[-tail_chars:]


@dataclass(frozen=True, slots=True)
class ToolOutput:
    content: str
    details: ToolDetails


def _normalize_output(value: object) -> str:
    """Convert a tool handler's return value into a string for ToolResultBlock."""
    if isinstance(value, ToolOutput):
        return value.content
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


@dataclass(frozen=True, slots=True)
class Tool:
    """Executable tool wrapping a Pydantic argument schema and a sync/async handler."""

    name: str
    description: str
    args_model: type[BaseModel]
    handler: Callable[[Any], Any | Awaitable[Any]]
    timeout: float | None = None
    no_timeout: bool = False

    def __post_init__(self) -> None:
        # Validate invariants early at construction time, not mid-agent-run
        if not _TOOL_NAME_RE.match(self.name):
            raise ValueError(
                f"Invalid tool name {self.name!r}: must match ^[a-zA-Z0-9_-]{{1,64}}$"
            )
        if not (
            isinstance(self.args_model, type) and issubclass(self.args_model, BaseModel)
        ):
            raise TypeError("args_model must be a Pydantic BaseModel subclass")
        if self.timeout is not None and self.timeout <= 0:
            raise ValueError("timeout must be greater than 0")
        if self.no_timeout and self.timeout is not None:
            raise ValueError("Cannot set both timeout and no_timeout")

    @property
    def spec(self) -> ToolSpec:
        """Build the provider-independent ToolSpec from args_model's JSON schema."""
        return ToolSpec(
            name=self.name,
            description=self.description,
            input_schema=self.args_model.model_json_schema(),
        )

    async def invoke(self, raw_args: dict[str, object]) -> str:
        """Validate raw_args against args_model, execute handler, and return str output."""
        # 1. Validate raw dict -> typed Pydantic model instance
        #    (raises pydantic.ValidationError on missing/invalid fields)
        validated = self.args_model.model_validate(raw_args)

        # 2. Call handler (works for both sync `def` and async `async def`)
        result = self.handler(validated)
        if inspect.isawaitable(result):
            result = await result

        # 3. Normalize return value to str
        return _normalize_output(result)
