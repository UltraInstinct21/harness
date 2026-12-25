from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SSEEvent:
    data: str
    event: str | None = None
    id: str | None = None
    retry: int | None = None


class SSEParser:
    def __init__(self) -> None:
        self._buffer = ""
        self._data_lines: list[str] = []
        self._event: str | None = None
        self._id: str | None = None
        self._retry: int | None = None

    def feed(self, chunk: str) -> list[SSEEvent]:
        """Feed an arbitrary text chunk and return all completed events."""
        self._buffer += chunk
        events: list[SSEEvent] = []

        while True:
            nl_idx = self._buffer.find("\n")
            cr_idx = self._buffer.find("\r")

            if cr_idx != -1 and (nl_idx == -1 or cr_idx < nl_idx):
                # Hold back a trailing '\r' in case the next chunk starts with '\n'.
                if cr_idx == len(self._buffer) - 1:
                    break
                line = self._buffer[:cr_idx]
                if self._buffer[cr_idx + 1] == "\n":
                    self._buffer = self._buffer[cr_idx + 2 :]
                else:
                    self._buffer = self._buffer[cr_idx + 1 :]
            elif nl_idx != -1:
                line = self._buffer[:nl_idx]
                self._buffer = self._buffer[nl_idx + 1 :]
            else:
                break

            event = self.feed_line(line)
            if event is not None:
                events.append(event)

        return events

    def feed_line(self, line: str) -> SSEEvent | None:
        """Process a single line (without line ending) and dispatch on blank lines."""
        if line == "":
            return self._dispatch()

        if line.startswith(":"):
            return None

        field, sep, value = line.partition(":")
        if sep:
            value = value.removeprefix(" ")

        if field == "data":
            self._data_lines.append(value)
        elif field == "event":
            self._event = value
        elif field == "id":
            if "\0" not in value:
                self._id = value
        elif field == "retry" and value.isdigit():
            self._retry = int(value)

        return None

    def flush(self) -> SSEEvent | None:
        """Dispatch any pending event at EOF, where no blank line follows it."""
        if self._buffer:
            line, self._buffer = self._buffer, ""
            event = self.feed_line(line.removesuffix("\r"))
            if event is not None:
                return event
        return self._dispatch()

    def _dispatch(self) -> SSEEvent | None:
        if not self._data_lines:
            self._reset_event()
            return None

        event = SSEEvent(
            data="\n".join(self._data_lines),
            event=self._event,
            id=self._id,
            retry=self._retry,
        )
        self._reset_event()
        return event

    def _reset_event(self) -> None:
        self._data_lines.clear()
        self._event = None
        self._id = None
        self._retry = None


async def iter_sse_events(chunks: AsyncIterator[str]) -> AsyncGenerator[SSEEvent]:
    """Yield SSEEvents incrementally from an async iterator of text chunks."""
    parser = SSEParser()
    try:
        async for chunk in chunks:
            for event in parser.feed(chunk):
                yield event
        if (event := parser.flush()) is not None:
            yield event
    finally:
        aclose = getattr(chunks, "aclose", None)
        if aclose is not None:
            await aclose()
