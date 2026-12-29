import asyncio
import logging
import random
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from uuid import uuid4

from rath_cli.accounting import estimate_cost_usd
from rath_cli.agent.events import (
    AgentEvent,
    AgentTextDeltaEvent,
    ContextCompactedEvent,
    MessageCompletedEvent,
    RetryScheduledEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
    RunMetrics,
    RunStartedEvent,
    StopReason,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
    TurnStartedEvent,
    UsageUpdatedEvent,
)
from rath_cli.agent.state import AgentConfig, AgentState, ExecutionBudget
from rath_cli.context import ContextBuilder, ContextError
from rath_cli.hooks import HookContext, HookRegistry
from rath_cli.observability import bind_correlation, classify_error
from rath_cli.permissions import PermissionPolicy
from rath_cli.provider.base import ContextLengthError, ModelProvider, ProviderError
from rath_cli.provider.catalog import parse_context_window_from_error
from rath_cli.tools.accumulator import AccumulatedResponse, StreamAccumulator
from rath_cli.tools.base import Tool, truncate_head_tail
from rath_cli.tools.registry import ToolRegistry
from rath_cli.types import (
    Message,
    ModelRequest,
    TextDeltaEvent,
    ToolCallBlock,
    ToolResultBlock,
    Usage,
)

_logger = logging.getLogger("rath_cli.agent")

SAFE_PARALLEL_TOOLS: frozenset[str] = frozenset(
    {"read_file", "list_dir", "glob", "grep", "web_fetch", "load_skill"}
)


def _truncate_tool_result(
    result: ToolResultBlock,
    max_chars: int,
) -> ToolResultBlock:
    """Preserve head and tail of huge tool outputs so errors/summaries survive."""
    if len(result.content) <= max_chars:
        return result
    truncated = truncate_head_tail(result.content, max_chars)
    return result.model_copy(update={"content": truncated})


def _is_parallel_safe(
    call: ToolCallBlock,
    tools: ToolRegistry,
    policy: PermissionPolicy | None,
) -> bool:
    """Return True only for concurrency-safe read-only calls that need no approval prompt."""
    tool_obj = tools.get(call.name)
    is_read_only = call.name in SAFE_PARALLEL_TOOLS or (
        tool_obj is not None and tool_obj.read_only
    )
    if not is_read_only:
        return False
    return policy is None or policy.resolve_action(call.name) == "allow"


def _check_pre_turn_budget(
    *,
    turns_used: int,
    started_at: float,
    total_tokens: int,
    budget: ExecutionBudget,
) -> StopReason | None:
    """Return a StopReason if any pre-turn budget is exhausted, else None."""
    if budget.max_turns is not None and turns_used >= budget.max_turns:
        return "max_turns"
    if (
        budget.max_duration_seconds is not None
        and (time.monotonic() - started_at) >= budget.max_duration_seconds
    ):
        return "max_duration"
    if budget.max_total_tokens is not None and total_tokens >= budget.max_total_tokens:
        return "max_tokens"
    return None


def _check_tool_budget(
    *,
    tool_calls_used: int,
    started_at: float,
    budget: ExecutionBudget,
) -> StopReason | None:
    """Check budgets right before running each individual tool call."""
    if budget.max_tool_calls is not None and tool_calls_used >= budget.max_tool_calls:
        return "max_tool_calls"
    if (
        budget.max_duration_seconds is not None
        and (time.monotonic() - started_at) >= budget.max_duration_seconds
    ):
        return "max_duration"
    return None


def compute_retry_delay(
    exc: ProviderError,
    attempt: int,
    *,
    base_delay: float,
    max_delay: float = 10.0,
    jitter: bool = True,
    rng: random.Random | None = None,
) -> float:
    """Honor Retry-After header if present, else bounded exponential backoff with equal jitter."""
    if exc.retry_after is not None:
        return max(0.0, exc.retry_after)
    exp = min(max(0.0, max_delay), max(0.0, base_delay) * (2**attempt))
    if not jitter or exp <= 0.0:
        return exp
    sample = rng.random() if rng is not None else random.random()
    return exp * (0.5 + 0.5 * sample)


class Agent:
    """Provider-agnostic, event-driven agent loop."""

    def __init__(
        self,
        provider: ModelProvider,
        config: AgentConfig,
        *,
        tools: ToolRegistry | None = None,
        permission_policy: PermissionPolicy | None = None,
        hooks: HookRegistry | None = None,
    ) -> None:
        self._provider = provider
        self._config = config
        # Empty registry by default -> works cleanly as a pure chat agent too
        self._tools = tools if tools is not None else ToolRegistry()
        self._permission_policy = permission_policy
        self._hooks = hooks if hooks is not None else HookRegistry()

    @property
    def tools(self) -> ToolRegistry:
        return self._tools

    @property
    def hooks(self) -> HookRegistry:
        return self._hooks

    def register_tool(self, tool: Tool, *, overwrite: bool = False) -> None:
        """Register an external/custom ``Tool`` on this agent without editing core."""
        self._tools.register(tool, overwrite=overwrite)

    def unregister_tool(self, name: str) -> bool:
        """Remove a registered tool by name."""
        return self._tools.unregister(name)

    async def run(
        self,
        prompt: str,
        *,
        state: AgentState | None = None,
    ) -> AsyncGenerator[AgentEvent]:
        # 1. Setup run state
        state = state if state is not None else AgentState()
        run_id = uuid4().hex
        state.run_id = run_id
        state.status = "running"

        started_at = time.monotonic()
        model_time = approval_time = question_time = tool_time = retry_time = 0.0
        first_activity = first_text = first_tool = None
        run_usage = Usage()
        complete = True
        prompt_index = len(state.messages)

        def metrics() -> RunMetrics:
            result = RunMetrics(
                elapsed=time.monotonic() - started_at,
                model=model_time,
                approval=approval_time,
                question=question_time,
                tools=tool_time,
                retry=retry_time,
                first_activity=first_activity,
                first_text=first_text,
                first_tool=first_tool,
                usage=run_usage,
                complete=complete and run_turns > 0,
            )
            state.summaries[len(state.messages)] = result
            return result

        budget = self._config.budget
        run_turns = 0
        run_tool_calls = 0
        consecutive_length_continuations = 0
        last_message: Message | None = None

        # Tracks where an in-progress tool-calling turn began so we can roll back
        # dangling assistant ToolCallBlocks if cancelled or stopped mid-turn.
        incomplete_turn_start: int | None = None

        state.messages.append(Message.user(prompt))
        final_stop_reason: StopReason | None = None
        with bind_correlation(session_id=state.session_id, run_id=run_id):
            _logger.info(
                "Agent run started",
                extra={"event": "run_started", "model": self._config.model},
            )
            await self._hooks.emit(
                HookContext(
                    event="run_started",
                    session_id=state.session_id,
                    run_id=run_id,
                    model=self._config.model,
                    payload={"prompt": prompt},
                )
            )
            yield RunStartedEvent(
                run_id=run_id,
                session_id=state.session_id,
                model=self._config.model,
            )

            try:
                while True:
                    # 2. Pre-turn budget check
                    total_tokens = state.total_usage.total_tokens or 0
                    stop_reason = _check_pre_turn_budget(
                        turns_used=run_turns,
                        started_at=started_at,
                        total_tokens=total_tokens,
                        budget=budget,
                    )
                    if stop_reason is not None:
                        final_stop_reason = stop_reason
                        state.status = "budget_exceeded"
                        run_metrics = metrics()
                        _logger.info(
                            "Agent run completed",
                            extra={
                                "event": "run_completed",
                                "model": self._config.model,
                                "stop_reason": stop_reason,
                                "turn": run_turns,
                                "tool_calls": run_tool_calls,
                                "duration_ms": round(run_metrics.elapsed * 1000, 1),
                                "input_tokens": run_usage.prompt_tokens,
                                "output_tokens": run_usage.completion_tokens,
                                "cached_tokens": run_usage.cached_tokens,
                                "reasoning_tokens": run_usage.reasoning_tokens,
                                "total_tokens": run_usage.total_tokens,
                                "estimated_cost_usd": estimate_cost_usd(
                                    self._config.model, run_usage
                                ),
                            },
                        )
                        yield RunCompletedEvent(
                            metrics=run_metrics,
                            run_id=run_id,
                            final_message=last_message,
                            stop_reason=stop_reason,
                            turns=run_turns,
                            total_usage=state.total_usage,
                        )
                        return

                    # Build a bounded view before recording or charging a model turn.
                    prior_compacted = state.compacted_count
                    prior_masked = state.masked_until
                    builder = ContextBuilder.create(
                        self._config,
                        self._provider,
                        self._tools.to_specs(),
                        learned_window=state.learned_context_window,
                    )
                    try:
                        if builder.needs_compaction(state):
                            compact_decision = await self._hooks.intercept(
                                HookContext(
                                    event="before_context_compaction",
                                    session_id=state.session_id,
                                    run_id=run_id,
                                    turn=run_turns + 1,
                                    model=self._config.model,
                                    payload=state,
                                )
                            )
                            if compact_decision.action != "reject":
                                await builder.manage_async(state, self._provider)
                        request = builder.build_request(state)
                    except ContextError as exc:
                        category = classify_error(exc)
                        state.status = "failed"
                        _logger.error(
                            "Agent run failed",
                            extra={
                                "event": "run_failed",
                                "turn": run_turns,
                                "error_category": category,
                            },
                        )
                        yield RunFailedEvent(
                            run_id=run_id,
                            error=str(exc),
                            retryable=False,
                            error_category=category,
                        )
                        return
                    if state.masked_until > prior_masked and state.compacted_count == prior_compacted:
                        _logger.info(
                            "Older tool outputs masked to preserve context headroom",
                            extra={
                                "event": "observations_masked",
                                "turn": run_turns,
                                "masked_until": state.masked_until,
                            },
                        )
                    if state.compacted_count > prior_compacted:
                        _logger.info(
                            "Context compacted",
                            extra={
                                "event": "context_compacted",
                                "turn": run_turns,
                                "compacted_count": state.compacted_count,
                            },
                        )
                        await self._hooks.emit(
                            HookContext(
                                event="after_context_compaction",
                                session_id=state.session_id,
                                run_id=run_id,
                                turn=run_turns + 1,
                                model=self._config.model,
                                payload={
                                    "compacted_count": state.compacted_count,
                                    "total_messages": len(state.messages),
                                },
                            )
                        )
                        yield ContextCompactedEvent(
                            run_id=run_id,
                            compacted_count=state.compacted_count,
                            total_messages=len(state.messages),
                        )

                    req_decision = await self._hooks.intercept(
                        HookContext(
                            event="before_model_request",
                            session_id=state.session_id,
                            run_id=run_id,
                            turn=run_turns + 1,
                            model=self._config.model,
                            payload=request,
                        ),
                        expected_type=ModelRequest,
                    )
                    if req_decision.action == "reject":
                        state.status = "failed"
                        _logger.error(
                            "Model request rejected by hook",
                            extra={
                                "event": "run_failed",
                                "turn": run_turns + 1,
                                "error_category": "hook_rejected",
                            },
                        )
                        yield RunFailedEvent(
                            run_id=run_id,
                            error=req_decision.reason,
                            retryable=False,
                            error_category="hook_rejected",
                        )
                        return
                    if req_decision.action == "modify":
                        request = req_decision.value

                    run_turns += 1
                    state.turns += 1
                    _logger.debug(
                        "Turn started",
                        extra={
                            "event": "turn_started",
                            "turn": run_turns,
                            "model": self._config.model,
                        },
                    )
                    yield TurnStartedEvent(run_id=run_id, turn=run_turns)

                    # 4. Stream from provider with safe retries
                    response: AccumulatedResponse | None = None
                    overflow_compacted = False
                    attempt = 0
                    while True:
                        acc = StreamAccumulator()
                        yielded_text = False
                        attempt_start = time.monotonic()
                        try:
                            async with aclosing(
                                self._provider.stream(request)
                            ) as events:
                                async for event in events:
                                    if first_activity is None:
                                        first_activity = time.monotonic() - started_at
                                    acc.feed(event)
                                    if isinstance(event, TextDeltaEvent) and event.text:
                                        if first_text is None:
                                            first_text = time.monotonic() - started_at
                                        yielded_text = True
                                        yield AgentTextDeltaEvent(
                                            run_id=run_id,
                                            turn=run_turns,
                                            text=event.text,
                                        )
                            model_time += time.monotonic() - attempt_start
                            response = acc.build()
                            break  # stream succeeded!
                        except ProviderError as exc:
                            # Reactive recovery: if the server rejects our prompt for
                            # exceeding context length (e.g. token-dense code/JSON),
                            # force-compact older history once and retry immediately.
                            if (
                                isinstance(exc, ContextLengthError)
                                and not yielded_text
                                and not overflow_compacted
                            ):
                                overflow_compacted = True
                                parsed_limit = parse_context_window_from_error(exc.message)
                                if parsed_limit is not None:
                                    state.learned_context_window = (
                                        parsed_limit
                                        if state.learned_context_window is None
                                        else min(state.learned_context_window, parsed_limit)
                                    )
                                    builder = ContextBuilder.create(
                                        self._config,
                                        self._provider,
                                        self._tools.to_specs(),
                                        learned_window=state.learned_context_window,
                                    )
                                prior_overflow_compacted = state.compacted_count
                                prior_overflow_masked = state.masked_until
                                try:
                                    compacted_now = builder.compact(state, force=True)
                                except ContextError:
                                    compacted_now = False
                                masked_now = False
                                if not compacted_now or state.compacted_count <= prior_overflow_compacted:
                                    masked_now = (
                                        builder.mask_observations(state, emergency=True)
                                        > 0
                                        and state.masked_until > prior_overflow_masked
                                    )
                                if (
                                    compacted_now
                                    and state.compacted_count > prior_overflow_compacted
                                ) or masked_now:
                                    request = builder.build_request(state)
                                    _logger.warning(
                                        "Context length rejected by provider; reduced context and retrying",
                                        extra={
                                            "event": "context_compacted",
                                            "turn": run_turns,
                                            "compacted_count": state.compacted_count,
                                            "masked_until": state.masked_until,
                                        },
                                    )
                                    yield ContextCompactedEvent(
                                        run_id=run_id,
                                        compacted_count=state.compacted_count,
                                        total_messages=len(state.messages),
                                    )
                                    continue

                            category = classify_error(exc)
                            can_retry = (
                                exc.retryable
                                and not yielded_text
                                and attempt < self._config.max_provider_retries
                            )
                            error = exc.message
                            if can_retry:
                                delay = compute_retry_delay(
                                    exc,
                                    attempt,
                                    base_delay=self._config.retry_base_delay,
                                    max_delay=self._config.max_retry_delay_seconds,
                                    jitter=self._config.retry_jitter,
                                )
                                elapsed = time.monotonic() - started_at
                                if delay > self._config.max_retry_delay_seconds or (
                                    budget.max_duration_seconds is not None
                                    and elapsed + delay >= budget.max_duration_seconds
                                ):
                                    error += (
                                        " Automatic retry skipped "
                                        f"(delay: {delay:g} seconds)."
                                    )
                                else:
                                    attempt += 1
                                    _logger.warning(
                                        "Provider retry scheduled",
                                        extra={
                                            "event": "retry_scheduled",
                                            "turn": run_turns,
                                            "attempt": attempt,
                                            "delay_seconds": round(delay, 3),
                                            "error_category": category,
                                        },
                                    )
                                    yield RetryScheduledEvent(
                                        run_id=run_id,
                                        turn=run_turns,
                                        attempt=attempt,
                                        delay_seconds=delay,
                                        error=exc.message,
                                    )
                                    if delay > 0:
                                        await asyncio.sleep(delay)
                                    retry_time += time.monotonic() - attempt_start
                                    continue

                            # Fatal error or retries exhausted
                            state.status = "failed"
                            _logger.error(
                                "Agent run failed",
                                extra={
                                    "event": "run_failed",
                                    "turn": run_turns,
                                    "error_category": category,
                                },
                            )
                            yield RunFailedEvent(
                                run_id=run_id,
                                error=error,
                                retryable=exc.retryable,
                                error_category=category,
                            )
                            return

                    assert response is not None
                    await self._hooks.emit(
                        HookContext(
                            event="after_model_response",
                            session_id=state.session_id,
                            run_id=run_id,
                            turn=run_turns,
                            model=self._config.model,
                            payload=response,
                        )
                    )

                    # 5. Handle mid-stream ProviderErrorEvent
                    if response.error is not None:
                        state.status = "failed"
                        _logger.error(
                            "Agent run failed mid-stream",
                            extra={
                                "event": "run_failed",
                                "turn": run_turns,
                                "error_category": "provider_error",
                            },
                        )
                        yield RunFailedEvent(
                            run_id=run_id,
                            error=response.error.message,
                            retryable=False,
                            error_category="provider_error",
                        )
                        return

                    # 6. Record usage
                    if response.usage is None or response.usage.completion_tokens is None:
                        complete = False
                    if response.usage is not None:
                        if response.usage.prompt_tokens is not None:
                            state.last_prompt_tokens = response.usage.prompt_tokens
                            state.last_prompt_msg_count = len(state.messages)
                            state.last_prompt_compacted_count = state.compacted_count
                            state.last_prompt_masked_until = state.masked_until
                        run_usage = run_usage.plus(response.usage)
                        total = state.record_usage(response.usage)
                        yield UsageUpdatedEvent(
                            run_id=run_id,
                            turn=run_turns,
                            turn_usage=response.usage,
                            total_usage=total,
                        )

                    # 7. Append assistant message & notify listeners
                    has_tools = bool(
                        response.tool_calls or response.malformed_tool_calls
                    )
                    if has_tools:
                        # Remember index BEFORE appending assistant message w/ tool calls
                        incomplete_turn_start = len(state.messages)

                    is_length_truncated = (
                        not has_tools
                        and response.finish_reason == "length"
                        and consecutive_length_continuations
                        < self._config.max_length_continuations
                    )
                    if is_length_truncated and not response.message.content:
                        # Thinking models can exhaust max_tokens inside reasoning
                        # without emitting text or tool calls; record a non-empty
                        # placeholder to preserve role alternation for all providers.
                        recorded_message = Message.assistant(
                            "[Output truncated at token limit before emitting a response or tool call.]"
                        )
                    else:
                        recorded_message = response.message

                    state.messages.append(recorded_message)
                    last_message = recorded_message
                    yield MessageCompletedEvent(
                        run_id=run_id,
                        turn=run_turns,
                        message=response.message,
                        finish_reason=response.finish_reason,
                    )

                    # 8. Recover from output-length truncation instead of exiting early
                    if is_length_truncated:
                        consecutive_length_continuations += 1
                        if not response.message.content:
                            nudge = (
                                "Your previous response hit the output token limit "
                                "before emitting a tool call or final answer. Keep "
                                "your reasoning concise and directly emit your next "
                                "tool call or final answer."
                            )
                        else:
                            nudge = (
                                "Your previous response was truncated by the output "
                                "token limit. Continue concisely from where you left "
                                "off and complete any remaining tool calls or answer."
                            )
                        state.messages.append(Message.user(nudge))
                        _logger.warning(
                            "Response truncated at output token limit; continuing",
                            extra={
                                "event": "length_continuation",
                                "turn": run_turns,
                                "attempt": consecutive_length_continuations,
                                "empty_content": not response.message.content,
                            },
                        )
                        continue

                    consecutive_length_continuations = 0

                    # 8b. Stop condition: no tool calls -> we're done!
                    if not has_tools:
                        final_stop_reason = "completed"
                        state.status = "completed"
                        run_metrics = metrics()
                        _logger.info(
                            "Agent run completed",
                            extra={
                                "event": "run_completed",
                                "model": self._config.model,
                                "stop_reason": "completed",
                                "turn": run_turns,
                                "tool_calls": run_tool_calls,
                                "duration_ms": round(run_metrics.elapsed * 1000, 1),
                                "input_tokens": run_usage.prompt_tokens,
                                "output_tokens": run_usage.completion_tokens,
                                "cached_tokens": run_usage.cached_tokens,
                                "reasoning_tokens": run_usage.reasoning_tokens,
                                "total_tokens": run_usage.total_tokens,
                                "estimated_cost_usd": estimate_cost_usd(
                                    self._config.model, run_usage
                                ),
                            },
                        )
                        yield RunCompletedEvent(
                            metrics=run_metrics,
                            run_id=run_id,
                            final_message=response.message,
                            stop_reason="completed",
                            turns=run_turns,
                            total_usage=state.total_usage,
                        )
                        return

                    # 9. Execute valid tool calls (parallelizing contiguous safe read-only batches)
                    calls = response.tool_calls
                    call_idx = 0
                    while call_idx < len(calls):
                        tool_stop = _check_tool_budget(
                            tool_calls_used=run_tool_calls,
                            started_at=started_at,
                            budget=budget,
                        )
                        if tool_stop is not None:
                            # Roll back incomplete tool turn so history has no dangling tool_call_ids
                            if incomplete_turn_start is not None:
                                del state.messages[incomplete_turn_start:]
                                incomplete_turn_start = None
                            final_stop_reason = tool_stop
                            state.status = "budget_exceeded"
                            run_metrics = metrics()
                            _logger.info(
                                "Agent run completed",
                                extra={
                                    "event": "run_completed",
                                    "model": self._config.model,
                                    "stop_reason": tool_stop,
                                    "turn": run_turns,
                                    "tool_calls": run_tool_calls,
                                    "duration_ms": round(run_metrics.elapsed * 1000, 1),
                                    "input_tokens": run_usage.prompt_tokens,
                                    "output_tokens": run_usage.completion_tokens,
                                    "cached_tokens": run_usage.cached_tokens,
                                    "reasoning_tokens": run_usage.reasoning_tokens,
                                    "total_tokens": run_usage.total_tokens,
                                    "estimated_cost_usd": estimate_cost_usd(
                                        self._config.model, run_usage
                                    ),
                                },
                            )
                            yield RunCompletedEvent(
                                metrics=run_metrics,
                                run_id=run_id,
                                final_message=last_message,
                                stop_reason=tool_stop,
                                turns=run_turns,
                                total_usage=state.total_usage,
                            )
                            return

                        # Check if a contiguous parallel-safe read-only batch starts here.
                        parallel_batch: list[ToolCallBlock] = []
                        if self._config.parallel_tool_execution and _is_parallel_safe(
                            calls[call_idx], self._tools, self._permission_policy
                        ):
                            max_batch = (
                                budget.max_tool_calls - run_tool_calls
                                if budget.max_tool_calls is not None
                                else len(calls) - call_idx
                            )
                            end_idx = call_idx
                            while (
                                end_idx < len(calls)
                                and (end_idx - call_idx) < max_batch
                                and _is_parallel_safe(
                                    calls[end_idx],
                                    self._tools,
                                    self._permission_policy,
                                )
                            ):
                                end_idx += 1
                            if end_idx - call_idx >= 2:
                                parallel_batch = calls[call_idx:end_idx]

                        if parallel_batch:
                            prepared: list[tuple[ToolCallBlock, str | None]] = []
                            for raw_call in parallel_batch:
                                active_call = raw_call
                                tool_decision = await self._hooks.intercept(
                                    HookContext(
                                        event="before_tool_execution",
                                        session_id=state.session_id,
                                        run_id=run_id,
                                        turn=run_turns,
                                        model=self._config.model,
                                        payload=active_call,
                                    ),
                                    expected_type=ToolCallBlock,
                                )
                                if tool_decision.action == "modify":
                                    active_call = tool_decision.value
                                if first_tool is None:
                                    first_tool = time.monotonic() - started_at
                                yield ToolExecutionStartedEvent(
                                    run_id=run_id,
                                    turn=run_turns,
                                    tool_call=active_call,
                                )
                                reject_reason = (
                                    tool_decision.reason
                                    if tool_decision.action == "reject"
                                    else None
                                )
                                prepared.append((active_call, reject_reason))

                            sem = asyncio.Semaphore(self._config.max_parallel_tools)

                            async def _run_one(
                                target_call: ToolCallBlock,
                                rejected: str | None,
                                semaphore: asyncio.Semaphore,
                            ) -> ToolResultBlock:
                                if rejected is not None:
                                    return ToolResultBlock(
                                        tool_call_id=target_call.id,
                                        content=rejected,
                                        is_error=True,
                                    )
                                async with semaphore:
                                    return await self._tools.execute(
                                        target_call,
                                        default_timeout=self._config.tool_timeout,
                                        permission_policy=self._permission_policy,
                                    )

                            batch_started = time.monotonic()
                            tasks = [
                                asyncio.create_task(_run_one(ac, rr, sem))
                                for ac, rr in prepared
                            ]
                            try:
                                raw_results = await asyncio.gather(*tasks)
                            except asyncio.CancelledError:
                                for t in tasks:
                                    if not t.done():
                                        t.cancel()
                                await asyncio.gather(*tasks, return_exceptions=True)
                                raise
                            tool_time += time.monotonic() - batch_started

                            for (active_call, _), result in zip(
                                prepared, raw_results, strict=True
                            ):
                                result = _truncate_tool_result(
                                    result, budget.max_tool_output_chars
                                )
                                result = await self._hooks.transform(
                                    HookContext(
                                        event="after_tool_execution",
                                        session_id=state.session_id,
                                        run_id=run_id,
                                        turn=run_turns,
                                        model=self._config.model,
                                        payload=result,
                                        metadata={"tool_call": active_call},
                                    ),
                                    expected_type=ToolResultBlock,
                                )
                                state.apply_result(active_call, result)
                                duration_ms = (
                                    result.details.duration_ms
                                    if result.details
                                    else None
                                )
                                run_tool_calls += 1
                                state.tool_calls_executed += 1
                                state.messages.append(Message.tool_result(result))

                                _logger.info(
                                    "Tool completed",
                                    extra={
                                        "event": "tool_completed",
                                        "turn": run_turns,
                                        "tool": active_call.name,
                                        "duration_ms": duration_ms,
                                        "is_error": result.failed,
                                    },
                                )
                                yield ToolExecutionCompletedEvent(
                                    run_id=run_id,
                                    turn=run_turns,
                                    tool_name=active_call.name,
                                    result=result,
                                )

                            call_idx += len(parallel_batch)
                            continue

                        # Sequential execution for single calls, mutating tools, or approval-gated tools.
                        active_call = calls[call_idx]
                        tool_decision = await self._hooks.intercept(
                            HookContext(
                                event="before_tool_execution",
                                session_id=state.session_id,
                                run_id=run_id,
                                turn=run_turns,
                                model=self._config.model,
                                payload=active_call,
                            ),
                            expected_type=ToolCallBlock,
                        )
                        if tool_decision.action == "modify":
                            active_call = tool_decision.value

                        if first_tool is None:
                            first_tool = time.monotonic() - started_at
                        yield ToolExecutionStartedEvent(
                            run_id=run_id,
                            turn=run_turns,
                            tool_call=active_call,
                        )

                        if tool_decision.action == "reject":
                            result = ToolResultBlock(
                                tool_call_id=active_call.id,
                                content=tool_decision.reason,
                                is_error=True,
                            )
                        else:
                            result = await self._tools.execute(
                                active_call,
                                default_timeout=self._config.tool_timeout,
                                permission_policy=self._permission_policy,
                            )
                        result = _truncate_tool_result(
                            result, budget.max_tool_output_chars
                        )
                        result = await self._hooks.transform(
                            HookContext(
                                event="after_tool_execution",
                                session_id=state.session_id,
                                run_id=run_id,
                                turn=run_turns,
                                model=self._config.model,
                                payload=result,
                                metadata={"tool_call": active_call},
                            ),
                            expected_type=ToolResultBlock,
                        )

                        state.apply_result(active_call, result)
                        duration_ms: float | None = None
                        if result.details:
                            approval_time += (result.details.approval_ms or 0) / 1000
                            duration_ms = result.details.duration_ms
                            seconds = (duration_ms or 0) / 1000
                            if active_call.name == "ask_user":
                                question_time += seconds
                            else:
                                tool_time += seconds
                        run_tool_calls += 1
                        state.tool_calls_executed += 1
                        state.messages.append(Message.tool_result(result))

                        _logger.info(
                            "Tool completed",
                            extra={
                                "event": "tool_completed",
                                "turn": run_turns,
                                "tool": active_call.name,
                                "duration_ms": duration_ms,
                                "is_error": result.failed,
                            },
                        )

                        yield ToolExecutionCompletedEvent(
                            run_id=run_id,
                            turn=run_turns,
                            tool_name=active_call.name,
                            result=result,
                        )
                        call_idx += 1

                    # 10. Keep valid results adjacent to their assistant calls before
                    # reporting malformed calls as user feedback.
                    # Malformed calls were not placed as ToolCallBlocks in the
                    # assistant message, so sending a role="tool" message with an
                    # unmatched tool_call_id would be rejected by OpenAI/Anthropic.
                    # Feed the error back as a user message while still emitting
                    # ToolExecutionCompletedEvent for listeners.
                    for malformed in response.malformed_tool_calls:
                        error_result = _truncate_tool_result(
                            malformed.to_tool_result(),
                            budget.max_tool_output_chars,
                        )
                        state.messages.append(Message.user(error_result.content))
                        _logger.warning(
                            "Malformed tool call rejected",
                            extra={
                                "event": "tool_completed",
                                "turn": run_turns,
                                "tool": malformed.name,
                                "is_error": True,
                            },
                        )
                        yield ToolExecutionCompletedEvent(
                            run_id=run_id,
                            turn=run_turns,
                            tool_name=malformed.name,
                            result=error_result,
                        )

                    # Every tool call in this turn now has a matching ToolResultBlock!
                    incomplete_turn_start = None

            except asyncio.CancelledError:
                # Clean up dangling assistant tool calls before leaving state behind
                if incomplete_turn_start is not None:
                    interrupted = state.messages[incomplete_turn_start:]
                    del state.messages[incomplete_turn_start:]
                    state.retain_completed(interrupted)
                state.cancelled.add(prompt_index)
                state.status = "cancelled"
                _logger.warning(
                    "Agent run cancelled",
                    extra={
                        "event": "run_cancelled",
                        "turn": run_turns,
                        "error_category": "cancelled",
                    },
                )
                yield RunCancelledEvent(
                    run_id=run_id,
                    turns=run_turns,
                    total_usage=state.total_usage,
                )
                raise
            finally:
                await self._hooks.emit(
                    HookContext(
                        event="run_completed",
                        session_id=state.session_id,
                        run_id=run_id,
                        turn=run_turns,
                        model=self._config.model,
                        payload={
                            "status": state.status,
                            "stop_reason": final_stop_reason,
                            "turns": run_turns,
                            "tool_calls": run_tool_calls,
                            "total_usage": state.total_usage,
                        },
                    )
                )
