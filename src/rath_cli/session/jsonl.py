"""Local POSIX JSONL store. A newline commits a record."""

import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
from typing import BinaryIO

from pydantic import ValidationError

from rath_cli.agent import AgentState
from rath_cli.session.models import (
    Marker,
    Metadata,
    Root,
    SessionEntry,
    SessionError,
    SessionTree,
    adapter,
)
from rath_cli.session.redaction import redact, redact_text
from rath_cli.types import Message

_ID = re.compile("[0-9a-f]{32}")


class JsonlSessionStore:
    def __init__(self, directory: Path, *, secrets: tuple[str, ...] = ()):
        self.directory = directory
        self.secrets = secrets
        # Cache only the last writer's index, never a tree exposed to callers.
        self._index: tuple[tuple[int, ...], dict[str, str]] | None = None

    @staticmethod
    def _stamp(file: BinaryIO) -> tuple[int, ...]:
        stat = os.fstat(file.fileno())
        return (
            stat.st_dev,
            stat.st_ino,
            stat.st_size,
            stat.st_mtime_ns,
            stat.st_ctime_ns,
        )

    @classmethod
    def for_workspace(
        cls,
        workspace: Path,
        *,
        secrets: tuple[str, ...] = (),
        base_dir: Path | None = None,
    ):
        key = hashlib.sha256(os.fsencode(workspace.resolve())).hexdigest()
        if base_dir is not None:
            return cls(base_dir.expanduser() / key, secrets=secrets)
        env_dir = (
            os.environ.get("RATH_SESSION_DIR", "").strip()
            or os.environ.get("HARNESS_SESSION_DIR", "").strip()
        )
        if env_dir:
            return cls(Path(env_dir).expanduser() / key, secrets=secrets)
        primary = Path.home() / ".rath" / "sessions" / key
        legacy = Path.home() / ".harness" / "sessions" / key
        if not primary.exists() and legacy.is_dir() and not legacy.is_symlink():
            return cls(legacy, secrets=secrets)
        return cls(primary, secrets=secrets)

    def _path(self, session_id: str) -> Path:
        if not _ID.fullmatch(session_id):
            raise SessionError("Invalid session ID.")
        return self.directory / f"{session_id}.jsonl"

    def list_sessions(self) -> list[str]:
        files = [
            p
            for p in self.directory.glob("*.jsonl")
            if _ID.fullmatch(p.stem)
            and not p.is_symlink()
            and p.is_file()
            and p.stat().st_size
        ]
        return [
            p.stem
            for p in sorted(
                files, key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True
            )
        ]

    def _encode(self, entry: SessionEntry) -> bytes:
        obj = entry.model_dump(mode="json")
        if entry.type == "message":
            for block in obj["data"]["content"]:
                for key in ("text", "content", "arguments", "details"):
                    if key in block:
                        block[key] = redact(block[key], self.secrets)
        elif entry.type in ("session", "model"):
            obj["data"]["model"] = redact_text(obj["data"]["model"], self.secrets)
        elif entry.type == "compaction":
            obj["data"] = redact_text(obj["data"], self.secrets)
        try:
            return adapter.validate_python(obj).model_dump_json().encode() + b"\n"
        except ValidationError as exc:
            raise SessionError("Cannot serialize session record.") from exc

    def create(self, metadata: Metadata) -> SessionTree:
        root = Root(data=metadata)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.fdopen(
            os.open(self._path(root.id), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
            "wb",
        ) as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            file.write(self._encode(root))
            file.flush()
            os.fsync(file.fileno())
        return self.load(root.id)

    @staticmethod
    def _read(file: BinaryIO, session_id: str, *, repair: bool = False) -> SessionTree:
        tree = None
        for number, line in enumerate(file, 1):
            if not line.endswith(b"\n"):
                if repair:
                    file.truncate(file.tell() - len(line))
                break
            try:
                obj = json.loads(line)
                if (
                    not isinstance(obj, dict)
                    or not {"schema_version", "timestamp", "id", "parent_id", "data"}
                    <= obj.keys()
                ):
                    raise SessionError(f"Invalid session record on line {number}.")
                if obj["schema_version"] != 1:
                    raise SessionError(f"Unsupported schema version on line {number}.")
                entry = adapter.validate_python(obj)
            except (ValidationError, json.JSONDecodeError, UnicodeError) as exc:
                raise SessionError(f"Invalid session record on line {number}.") from exc
            if tree is None:
                if not isinstance(entry, Root) or entry.id != session_id:
                    raise SessionError("Invalid session root.")
                tree = SessionTree(entry)
            else:
                tree.add(entry)
        if tree is None:
            raise SessionError("Session has no complete metadata record.")
        return tree

    def _open(self, session_id: str, *, write: bool = False) -> BinaryIO:
        try:
            fd = os.open(
                self._path(session_id),
                os.O_NOFOLLOW | (os.O_RDWR if write else os.O_RDONLY),
            )
        except FileNotFoundError as exc:
            raise SessionError("Session not found in this workspace.") from exc
        return os.fdopen(fd, "r+b" if write else "rb")

    def load(self, session_id: str) -> SessionTree:
        with self._open(session_id) as file:
            fcntl.flock(file, fcntl.LOCK_SH)
            return self._read(file, session_id)

    def append(self, session_id: str, entry: SessionEntry) -> None:
        line = self._encode(entry)
        with self._open(session_id, write=True) as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            index: dict[str, str]
            cached = self._index
            if cached and cached[0] == self._stamp(file):
                index = cached[1]
            else:
                tree = self._read(file, session_id, repair=True)
                index = {key: item.type for key, item in tree.entries.items()}
            if entry.id in index or entry.parent_id not in index:
                raise SessionError("Duplicate entry or missing parent.")
            if index[entry.parent_id] == "switch":
                raise SessionError("A switch is not a conversation entry.")
            file.seek(0, os.SEEK_END)
            file.write(line)
            file.flush()
            os.fsync(file.fileno())
            index[entry.id] = entry.type
            self._index = self._stamp(file), index

    def branch(self, session_id: str, parent: str) -> SessionTree:
        marker = Marker(type="branch", parent_id=parent)
        self.append(session_id, marker)
        tree = self.load(session_id)
        tree.active = marker.id
        return tree

    def switch(self, session_id: str, leaf: str) -> SessionTree:
        self.append(session_id, Marker(type="switch", parent_id=leaf))
        tree = self.load(session_id)
        tree.active = leaf
        return tree

    def resume(self, session_id: str, leaf: str | None = None) -> AgentState:
        return self.load(session_id).resume(leaf)

    def reconstruct_messages(
        self, session_id: str, leaf: str | None = None
    ) -> list[Message]:
        return self.resume(session_id, leaf).messages
