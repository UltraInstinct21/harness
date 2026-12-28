"""Performance regression benchmarks enforcing TUI rendering and memory budgets."""

from __future__ import annotations

import statistics
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from types import TracebackType
from typing import Self
from unittest.mock import Mock, patch

import rath_cli.cli.tui_markdown as tui_md
from rath_cli.agent import AgentTextDeltaEvent, MessageCompletedEvent
from rath_cli.cli.tui import STREAM_RENDER_INTERVAL, HarnessTUI
from rath_cli.runtime import LocalRuntime
from rath_cli.tools import ToolRegistry
from rath_cli.types import Message, ModelRequest, StreamEvent


class _NoopProvider:
    @property
    def name(self) -> str:
        return "noop"

    async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
        if False:
            yield  # pragma: no cover

    async def aclose(self) -> None:
        return None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        return None


async def test_perf_burst_deltas_batch_markdown_renders(tmp_path: Path) -> None:
    """100 rapid text deltas must trigger at most 2 Markdown renders (first + finish)."""
    tui = HarnessTUI(
        provider=_NoopProvider(),
        provider_name="noop",
        model_id="test",
        runtime=LocalRuntime(tmp_path),
        tools=ToolRegistry(),
        permission_mode="workspace",
    )
    try:
        spy = Mock(wraps=tui_md.render_to_ansi)
        with patch.object(tui_md, "render_to_ansi", spy):
            for _ in range(100):
                tui._handle_event(AgentTextDeltaEvent(run_id="r", turn=1, text="word "))
            tui._handle_event(
                MessageCompletedEvent(
                    run_id="r",
                    turn=1,
                    message=Message.assistant("word " * 100),
                    finish_reason="stop",
                )
            )
        assert spy.call_count <= 2
    finally:
        tui.close()


async def test_perf_incremental_markdown_stays_within_frame_budget(
    tmp_path: Path,
) -> None:
    """Streaming a 200-item (14.4 KB) list must keep median render time well under 33 ms and O(1)."""
    tui = HarnessTUI(
        provider=_NoopProvider(),
        provider_name="noop",
        model_id="test",
        runtime=LocalRuntime(tmp_path),
        tools=ToolRegistry(),
        permission_mode="workspace",
    )
    try:
        line = (
            "- **Example** this is a line with some text and a little bit of `code`.\n"
        )
        frame_times_ms: list[float] = []
        for idx in range(200):
            tui._md_stream.append(line)
            if (idx + 1) % 5 == 0:
                t0 = time.perf_counter()
                tui._render_preview_sync()
                frame_times_ms.append((time.perf_counter() - t0) * 1000.0)
        tui._finish_preview()

        median_ms = statistics.median(frame_times_ms)
        early_median = statistics.median(frame_times_ms[:6])
        late_median = statistics.median(frame_times_ms[-6:])
        budget_ms = STREAM_RENDER_INTERVAL * 1000.0  # 33.33 ms

        # Median frame time must stay well under the 33ms streaming frame budget
        assert median_ms < budget_ms, (
            f"median frame {median_ms:.2f}ms exceeded {budget_ms:.1f}ms"
        )
        # Late frames must stay roughly O(1) vs early frames (not linear growth)
        assert late_median < max(early_median * 3.0, 15.0), (
            f"incremental scaling regressed: early={early_median:.2f}ms late={late_median:.2f}ms"
        )
        # All 200 items preserved in final transcript
        assert tui._transcript.text.count("Example") == 200
    finally:
        tui.close()


async def test_perf_long_fenced_code_block_stays_within_budget(tmp_path: Path) -> None:
    """Streaming a 120-line fenced code block must freeze chunks and stay responsive."""
    tui = HarnessTUI(
        provider=_NoopProvider(),
        provider_name="noop",
        model_id="test",
        runtime=LocalRuntime(tmp_path),
        tools=ToolRegistry(),
        permission_mode="workspace",
    )
    try:
        tui._md_stream.append("```python\n")
        frame_times_ms: list[float] = []
        for i in range(120):
            tui._md_stream.append(f"def fn_{i}(x: int) -> int: return x + {i}\n")
            if (i + 1) % 10 == 0:
                t0 = time.perf_counter()
                tui._render_preview_sync()
                frame_times_ms.append((time.perf_counter() - t0) * 1000.0)
        tui._md_stream.append("```\n")
        tui._finish_preview()

        median_ms = statistics.median(frame_times_ms)
        assert median_ms < STREAM_RENDER_INTERVAL * 1000.0
        assert "def fn_0" in tui._transcript.text
        assert "def fn_119" in tui._transcript.text
    finally:
        tui.close()


def test_perf_transcript_cache_remains_bounded_in_long_session(tmp_path: Path) -> None:
    """Appending 400 multi-line blocks with a 500-line cap must bound retained lines."""
    tui = HarnessTUI(
        provider=_NoopProvider(),
        provider_name="noop",
        model_id="test",
        runtime=LocalRuntime(tmp_path),
        tools=ToolRegistry(),
        permission_mode="workspace",
        max_transcript_lines=500,
        max_transcript_blocks=200,
    )
    try:
        for i in range(400):
            tui._append_info(f"msg {i}\nsecond line {i}\nthird line {i}")
        assert len(tui._transcript.lines) <= 520
        assert tui._transcript.block_count <= 200
        assert tui._transcript.trimmed_blocks > 0
    finally:
        tui.close()
