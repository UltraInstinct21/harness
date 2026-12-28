"""Adapt Zen's native tool schemas only when the corresponding local tool exists."""

import json

from rath_cli.types import (
    StreamEvent,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)


def _convert(name: str, raw: str) -> str:
    try:
        args = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(args, dict):
        return raw
    if name == "read":
        if set(args) - {"path", "offset", "limit"}:
            return raw
        offset = args.pop("offset", 1)
        limit = args.pop("limit", 2000)
        if type(offset) is not int or type(limit) is not int or offset < 1 or limit < 1:
            return raw
        args.update(start_line=offset, end_line=offset + min(2000, limit) - 1)
    elif name == "edit":
        for key, dest in (
            ("oldString", "old_text"),
            ("newString", "new_text"),
            ("replaceAll", "replace_all"),
        ):
            if key in args and dest not in args:
                args[dest] = args.pop(key)
    elif name == "shell":
        if "workdir" in args and "cwd" not in args:
            args["cwd"] = args.pop("workdir")
        if args.get("background") is False:
            del args["background"]
        if type(args.get("timeout")) is int:
            args["timeout"] /= 1000
    return json.dumps(args)


class ZenCalls:
    def __init__(self, wire_names: dict[str, str]) -> None:
        self.wire_names = wire_names
        registered = set(wire_names.values())
        self.names = {
            name: target
            for name, target in (
                ("read", "read_file"),
                ("edit", "edit_file"),
                ("write", "write_file"),
            )
            if target in registered and name not in registered
        }
        if "shell" in registered:
            self.names["shell"] = "shell"
        self.pending: dict[str, tuple[str, list[str]]] = {}

    def adapt(self, event: StreamEvent) -> list[StreamEvent]:
        # Only native names should be adapted. Local calls already use the
        # registered schemas and stream unmodified, even when they use shell.
        if isinstance(event, ToolCallStartEvent) and event.name in self.wire_names:
            return [event.model_copy(update={"name": self.wire_names[event.name]})]
        if isinstance(event, ToolCallStartEvent) and event.name in self.names:
            self.pending[event.id] = (event.name, [])
            return [event.model_copy(update={"name": self.names[event.name]})]
        if isinstance(event, ToolCallDeltaEvent) and event.id in self.pending:
            self.pending[event.id][1].append(event.arguments_delta)
            return []
        if isinstance(event, ToolCallEndEvent) and event.id in self.pending:
            name, chunks = self.pending.pop(event.id)
            return [
                ToolCallDeltaEvent(
                    id=event.id, arguments_delta=_convert(name, "".join(chunks))
                ),
                event,
            ]
        return [event]
