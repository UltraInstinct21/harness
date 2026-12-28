"""Lifecycle hooks for observing, transforming, and guarding agent execution."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

_logger = logging.getLogger("rath_cli.hooks")

HookEvent = Literal[
    "run_started",
    "run_completed",
    "before_model_request",
    "after_model_response",
    "before_tool_execution",
    "after_tool_execution",
    "before_context_compaction",
    "after_context_compaction",
]

VALID_HOOK_EVENTS: frozenset[str] = frozenset(
    {
        "run_started",
        "run_completed",
        "before_model_request",
        "after_model_response",
        "before_tool_execution",
        "after_tool_execution",
        "before_context_compaction",
        "after_context_compaction",
    }
)

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class HookDecision:
    """Result returned by an intercepting or transforming hook."""

    action: Literal["allow", "modify", "reject"] = "allow"
    value: Any = None
    reason: str = ""

    @classmethod
    def allow(cls) -> HookDecision:
        return cls(action="allow")

    @classmethod
    def modify(cls, value: Any) -> HookDecision:
        return cls(action="modify", value=value)

    @classmethod
    def reject(cls, reason: str) -> HookDecision:
        return cls(action="reject", reason=reason or "Rejected by hook.")


@dataclass(frozen=True, slots=True)
class HookContext:
    """Immutable context passed to lifecycle hook callbacks."""

    event: HookEvent
    session_id: str
    run_id: str
    turn: int = 0
    model: str | None = None
    payload: Any = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def with_payload(self, payload: Any) -> HookContext:
        return HookContext(
            event=self.event,
            session_id=self.session_id,
            run_id=self.run_id,
            turn=self.turn,
            model=self.model,
            payload=payload,
            metadata=self.metadata,
        )


HookCallback = Callable[[HookContext], Any | Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class HookHandle:
    """Opaque handle returned when registering a hook, used for unregistration."""

    event: HookEvent
    name: str
    priority: int
    seq: int


@dataclass(frozen=True, slots=True)
class _RegisteredHook:
    handle: HookHandle
    callback: HookCallback


async def _invoke_callback(callback: HookCallback, ctx: HookContext) -> Any:
    result = callback(ctx)
    if inspect.isawaitable(result):
        return await result
    return result


class HookRegistry:
    """Registry and deterministic dispatcher for agent lifecycle hooks.

    Semantics:
    - ``emit`` (observational): fail-open; exceptions are logged and do not
      abort execution.
    - ``intercept`` (guard/transform): fail-closed; returning
      ``HookDecision.reject(...)`` or raising an exception rejects execution.
    - ``transform`` (post-execution transform): chains ``HookDecision.modify``
      updates in priority order and fails open on callback errors so completed
      tool outputs are preserved.
    """

    def __init__(self) -> None:
        self._hooks: dict[HookEvent, list[_RegisteredHook]] = {}
        self._seq: int = 0

    def register(
        self,
        event: HookEvent,
        callback: HookCallback,
        *,
        name: str | None = None,
        priority: int = 0,
    ) -> HookHandle:
        if event not in VALID_HOOK_EVENTS:
            raise ValueError(f"Unknown hook event {event!r}.")
        self._seq += 1
        hook_name = name or getattr(callback, "__name__", f"hook_{self._seq}")
        handle = HookHandle(
            event=event,
            name=hook_name,
            priority=priority,
            seq=self._seq,
        )
        entries = self._hooks.setdefault(event, [])
        entries.append(_RegisteredHook(handle=handle, callback=callback))
        entries.sort(key=lambda entry: (entry.handle.priority, entry.handle.seq))
        return handle

    def on(
        self,
        event: HookEvent,
        *,
        name: str | None = None,
        priority: int = 0,
    ) -> Callable[[HookCallback], HookCallback]:
        """Decorator registering ``callback`` for ``event``."""

        def _decorator(callback: HookCallback) -> HookCallback:
            self.register(event, callback, name=name, priority=priority)
            return callback

        return _decorator

    def unregister(self, handle: HookHandle) -> bool:
        entries = self._hooks.get(handle.event)
        if not entries:
            return False
        for idx, entry in enumerate(entries):
            if entry.handle == handle:
                entries.pop(idx)
                return True
        return False

    def clear(self, event: HookEvent | None = None) -> None:
        if event is None:
            self._hooks.clear()
        else:
            self._hooks.pop(event, None)

    def has_hooks(self, event: HookEvent) -> bool:
        return bool(self._hooks.get(event))

    def list_hooks(self, event: HookEvent | None = None) -> list[str]:
        if event is not None:
            return [e.handle.name for e in self._hooks.get(event, ())]
        names: list[str] = []
        for ev in sorted(self._hooks):
            names.extend(f"{ev}:{e.handle.name}" for e in self._hooks[ev])
        return names

    async def emit(self, ctx: HookContext) -> None:
        """Dispatch an observational event (fail-open)."""
        entries = list(self._hooks.get(ctx.event, ()))
        for entry in entries:
            try:
                await _invoke_callback(entry.callback, ctx)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — observational hooks fail open
                _logger.warning(
                    "Observational hook '%s' failed for event '%s': %s",
                    entry.handle.name,
                    ctx.event,
                    exc,
                    extra={"event": "hook_error"},
                )

    async def intercept(
        self,
        ctx: HookContext,
        *,
        expected_type: type[T] | None = None,
    ) -> HookDecision:
        """Dispatch an intercepting/transforming event (fail-closed)."""
        entries = list(self._hooks.get(ctx.event, ()))
        current_payload = ctx.payload
        modified = False

        for entry in entries:
            try:
                outcome = await _invoke_callback(
                    entry.callback, ctx.with_payload(current_payload)
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — guard hooks fail closed
                _logger.warning(
                    "Intercept hook '%s' raised for event '%s': %s",
                    entry.handle.name,
                    ctx.event,
                    exc,
                    extra={"event": "hook_error"},
                )
                return HookDecision.reject(
                    f"Hook '{entry.handle.name}' failed: {exc}"
                )

            if outcome is None:
                continue
            if isinstance(outcome, HookDecision):
                if outcome.action == "reject":
                    return outcome
                if outcome.action == "modify":
                    if expected_type is not None and not isinstance(
                        outcome.value, expected_type
                    ):
                        return HookDecision.reject(
                            f"Hook '{entry.handle.name}' returned invalid payload type "
                            f"{type(outcome.value).__name__} (expected {expected_type.__name__})."
                        )
                    current_payload = outcome.value
                    modified = True
            elif expected_type is not None and isinstance(outcome, expected_type):
                current_payload = outcome
                modified = True
            else:
                return HookDecision.reject(
                    f"Hook '{entry.handle.name}' returned unsupported value of type "
                    f"{type(outcome).__name__}."
                )

        if modified:
            return HookDecision.modify(current_payload)
        return HookDecision.allow()

    async def transform(
        self,
        ctx: HookContext,
        *,
        expected_type: type[T] | None = None,
    ) -> Any:
        """Dispatch a post-execution transform event (fail-open, returns final payload)."""
        entries = list(self._hooks.get(ctx.event, ()))
        current_payload = ctx.payload

        for entry in entries:
            try:
                outcome = await _invoke_callback(
                    entry.callback, ctx.with_payload(current_payload)
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — post-execution transforms fail open
                _logger.warning(
                    "Transform hook '%s' failed for event '%s': %s",
                    entry.handle.name,
                    ctx.event,
                    exc,
                    extra={"event": "hook_error"},
                )
                continue

            if outcome is None:
                continue
            if isinstance(outcome, HookDecision):
                if outcome.action == "modify" and (
                    expected_type is None or isinstance(outcome.value, expected_type)
                ):
                    current_payload = outcome.value
            elif expected_type is not None and isinstance(outcome, expected_type):
                current_payload = outcome

        return current_payload
