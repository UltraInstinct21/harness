import asyncio
import difflib
import inspect
import time

from pydantic import BaseModel, ValidationError

from rath_cli.permissions import PermissionPolicy
from rath_cli.runtime.base import reviewed_write
from rath_cli.tools.base import Tool, ToolOutput, _normalize_output
from rath_cli.types import ToolCallBlock, ToolDetails, ToolResultBlock, ToolSpec


def _format_validation_error(
    tool_name: str,
    exc: ValidationError,
    args_model: type[BaseModel] | None = None,
) -> str:
    """Turn a Pydantic ValidationError into a short, model-friendly error string."""
    details = "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
        for err in exc.errors()
    )
    hint = ""
    if args_model is not None and args_model.model_fields:
        fields = ", ".join(args_model.model_fields.keys())
        hint = f" Expected fields: {fields}."
    return f"Invalid arguments for tool '{tool_name}': {details}.{hint}"


async def _invoke_with_timeout(
    tool: Tool,
    raw_args: dict[str, object],
    timeout: float | None,
) -> ToolOutput:
    """Validate args and run tool (sync or async), enforcing timeout if set."""
    # Validate first (fast, deterministic, raises ValidationError)
    validated = tool.args_model.model_validate(raw_args)

    async def _run() -> ToolOutput:
        if inspect.iscoroutinefunction(tool.handler):
            result = await tool.handler(validated)
        else:
            # Offload sync handler to a thread so blocking calls don't freeze the
            # event loop and asyncio.wait_for() can actually time them out.
            result = await asyncio.to_thread(tool.handler, validated)
            # Edge case: a sync wrapper function that returns an awaitable/coroutine
            if inspect.isawaitable(result):
                result = await result
        if isinstance(result, ToolOutput):
            return result
        return ToolOutput(_normalize_output(result), ToolDetails())

    if timeout is None:
        return await _run()
    return await asyncio.wait_for(_run(), timeout=timeout)


class ToolRegistry:
    """Stores executable Tools and safely executes ToolCallBlocks."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool, *, overwrite: bool = False) -> None:
        if tool.name in self._tools and not overwrite:
            raise ValueError(
                f"Tool {tool.name!r} is already registered. "
                "Pass overwrite=True to replace it."
            )
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def unregister(self, name: str) -> bool:
        return self._tools.pop(name, None) is not None

    def list_tools(self) -> list[str]:
        return sorted(self._tools.keys())

    def to_specs(self) -> list[ToolSpec]:
        """Return ToolSpecs in deterministic sorted order for ModelRequest.tools."""
        return [self._tools[name].spec for name in self.list_tools()]

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    async def execute(
        self,
        call: ToolCallBlock,
        *,
        default_timeout: float | None = None,
        permission_policy: PermissionPolicy | None = None,
    ) -> ToolResultBlock:
        """Execute a ToolCallBlock, normalizing all recoverable errors into ToolResultBlock."""
        with reviewed_write.set(None):
            return await self._execute(call, default_timeout, permission_policy)

    async def _execute(
        self,
        call: ToolCallBlock,
        default_timeout: float | None,
        permission_policy: PermissionPolicy | None,
    ) -> ToolResultBlock:
        if default_timeout is not None and default_timeout <= 0:
            raise ValueError("default_timeout must be greater than 0")

        # 1. Lookup tool
        tool = self._tools.get(call.name)
        if tool is None:
            tool_names = self.list_tools()
            available = ", ".join(tool_names) or "<none>"
            suggestions = difflib.get_close_matches(call.name, tool_names, n=2, cutoff=0.5)
            hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
            return ToolResultBlock(
                tool_call_id=call.id,
                content=f"Unknown tool '{call.name}'.{hint} Available tools: {available}",
                is_error=True,
            )

        # 2. Enforce permission policy before running any tool code
        approval_ms = None
        if permission_policy is not None:
            asked = permission_policy.resolve_action(call.name) == "ask"
            before = time.monotonic()
            decision = await permission_policy.authorize(call)
            if asked:
                approval_ms = (time.monotonic() - before) * 1000
            if not decision.allowed:
                return ToolResultBlock(
                    tool_call_id=call.id,
                    content=f"Permission denied: {decision.reason}",
                    details=ToolDetails(approval_ms=approval_ms),
                    is_error=True,
                )

        # 3. Effective timeout: no_timeout disables timeout; tool-specific wins over default
        effective_timeout = (
            None
            if tool.no_timeout
            else (tool.timeout if tool.timeout is not None else default_timeout)
        )

        # 3. Execute and normalize failures (CancelledError is NOT an Exception, so it propagates!)
        started = time.monotonic()

        def timed(details: ToolDetails) -> ToolDetails:
            return details.model_copy(
                update={
                    "duration_ms": (time.monotonic() - started) * 1000,
                    "approval_ms": approval_ms,
                }
            )

        try:
            output = await _invoke_with_timeout(tool, call.arguments, effective_timeout)
            return ToolResultBlock(
                tool_call_id=call.id,
                content=output.content,
                details=timed(output.details),
                is_error=output.is_error,
            )
        except ValidationError as exc:
            return ToolResultBlock(
                tool_call_id=call.id,
                details=timed(ToolDetails()),
                content=_format_validation_error(tool.name, exc, tool.args_model),
                is_error=True,
            )
        except TimeoutError:
            return ToolResultBlock(
                tool_call_id=call.id,
                details=timed(ToolDetails(timed_out=True)),
                content=f"Tool '{tool.name}' timed out after {effective_timeout}s.",
                is_error=True,
            )
        except Exception as exc:  # noqa: BLE001 — normalize any tool crash for the model
            return ToolResultBlock(
                tool_call_id=call.id,
                details=timed(ToolDetails()),
                content=f"Tool '{tool.name}' failed ({type(exc).__name__}): {exc}",
                is_error=True,
            )
