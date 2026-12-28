import inspect
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_type_hints
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, create_model

from rath_cli.types import ToolDetails, ToolSpec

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
    is_error: bool = False


class RawToolArgs(BaseModel):
    """Permissive pass-through argument model for external JSON-schema tools (e.g. MCP)."""

    model_config = ConfigDict(extra="allow")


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
    input_schema: dict[str, Any] | None = None
    read_only: bool = False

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
        """Build the provider-independent ToolSpec from input_schema or args_model."""
        schema = (
            dict(self.input_schema)
            if self.input_schema is not None
            else self.args_model.model_json_schema()
        )
        return ToolSpec(
            name=self.name,
            description=self.description,
            input_schema=schema,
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


def _build_args_model_from_callable(
    func: Callable[..., Any],
    model_name: str,
    *,
    localns: dict[str, Any] | None = None,
) -> tuple[type[BaseModel], bool]:
    """Infer ``(args_model, takes_model_instance)`` from a Python callable."""
    sig = inspect.signature(func)
    try:
        hints = get_type_hints(func, localns=localns)
    except (NameError, TypeError, AttributeError):
        hints = {}

    params = list(sig.parameters.values())
    if len(params) == 1:
        first = params[0]
        ann = hints.get(first.name, first.annotation)
        if isinstance(ann, type) and issubclass(ann, BaseModel):
            return ann, True

    fields: dict[str, Any] = {}
    for param in params:
        if param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            raise TypeError(
                f"@tool does not support *{param.name} or **{param.name} parameters; "
                "use explicit typed parameters or a Pydantic BaseModel."
            )
        ann = hints.get(param.name, param.annotation)
        if ann is inspect.Parameter.empty:
            ann = Any
        default = ... if param.default is inspect.Parameter.empty else param.default
        fields[param.name] = (ann, default)

    model = create_model(model_name, **fields)
    return model, False


def tool(
    *,
    name: str | None = None,
    description: str | None = None,
    args_model: type[BaseModel] | None = None,
    timeout: float | None = None,
    no_timeout: bool = False,
    read_only: bool = False,
) -> Callable[[Callable[..., Any]], Tool]:
    """Decorator turning a sync or async Python function into a ``Tool``.

    Supports both a single Pydantic ``BaseModel`` parameter and regular typed
    keyword parameters (converted automatically into a Pydantic schema).
    """

    def _decorator(func: Callable[..., Any]) -> Tool:
        tool_name = name or getattr(func, "__name__", "tool")
        tool_desc = (description or inspect.getdoc(func) or tool_name).strip()

        if args_model is not None:
            resolved_model = args_model
            takes_model = True
        else:
            caller_locals: dict[str, Any] | None = None
            frame = inspect.currentframe()
            try:
                if frame is not None and frame.f_back is not None:
                    caller_locals = dict(frame.f_back.f_locals)
            finally:
                del frame
            resolved_model, takes_model = _build_args_model_from_callable(
                func, f"{tool_name}_Args", localns=caller_locals
            )

        if takes_model:
            handler: Callable[[Any], Any] = func
        elif inspect.iscoroutinefunction(func):

            async def _async_wrapper(validated: BaseModel) -> Any:
                kwargs = {
                    field_name: getattr(validated, field_name)
                    for field_name in type(validated).model_fields
                }
                return await func(**kwargs)

            handler = _async_wrapper
        else:

            def _sync_wrapper(validated: BaseModel) -> Any:
                kwargs = {
                    field_name: getattr(validated, field_name)
                    for field_name in type(validated).model_fields
                }
                return func(**kwargs)

            handler = _sync_wrapper

        return Tool(
            name=tool_name,
            description=tool_desc,
            args_model=resolved_model,
            handler=handler,
            timeout=timeout,
            no_timeout=no_timeout,
            read_only=read_only,
        )

    return _decorator
