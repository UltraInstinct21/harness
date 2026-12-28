import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest

from rath_cli.cli.sessions import Conversation, resolve_id, select, tree_lines
from rath_cli.session import (
    Compaction,
    JsonlSessionStore,
    MessageEntry,
    Metadata,
    Model,
    ModelChange,
    SessionError,
    UsageEntry,
)
from rath_cli.types import Message, ToolCallBlock, Usage


@pytest.fixture
def store(tmp_path: Path):
    return JsonlSessionStore(tmp_path / "sessions", secrets=("actual-credential",))


@pytest.fixture
def sid(store, tmp_path):
    return store.create(
        Metadata(workspace=str(tmp_path), provider="openai", model="one")
    ).root.id


def add(store, sid, parent, message):
    entry = MessageEntry(parent_id=parent, data=message)
    store.append(sid, entry)
    return entry.id


def test_empty_session_and_id_safety(store, sid):
    assert store.list_sessions() == [sid]
    assert store.resume(sid).messages == []
    assert store.load(sid).root.timestamp.utcoffset().total_seconds() == 0
    assert select(store, sid[:8]).active == sid
    with pytest.raises(SessionError, match="Invalid session ID"):
        store.load("../outside")
    with pytest.raises(SessionError, match="Ambiguous"):
        resolve_id("a", ["ab", "ac"])
    with pytest.raises(SessionError, match="not found"):
        store.load(uuid4().hex)


@pytest.mark.parametrize("line", [b"bogus", b"{}", b"\xff", b'{"type":"session"}'])
def test_invalid_committed_records_are_never_truncated(store, sid, line):
    path = store.directory / f"{sid}.jsonl"
    raw = path.read_bytes() + line + b"\n"
    path.write_bytes(raw)
    with pytest.raises(SessionError, match="line 2"):
        store.load(sid)
    with pytest.raises(SessionError):
        add(store, sid, sid, Message.user("hi"))
    assert path.read_bytes() == raw


def test_version_and_parent_validation(store, sid):
    path = store.directory / f"{sid}.jsonl"
    with pytest.raises(SessionError, match="missing parent"):
        add(store, sid, uuid4().hex, Message.user("hi"))
    with pytest.raises(SessionError, match="Duplicate"):
        store.append(sid, store.load(sid).root)
    obj = json.loads(path.read_text())
    obj["schema_version"] = 2
    path.write_text(json.dumps(obj) + "\n")
    with pytest.raises(SessionError, match="Unsupported"):
        store.load(sid)
    path.write_bytes(b"")
    with pytest.raises(SessionError, match="metadata"):
        store.load(sid)


def test_torn_tail_and_concurrent_writers(store, sid):
    path = store.directory / f"{sid}.jsonl"
    head = add(store, sid, sid, Message.user("hello"))
    committed = path.read_bytes()
    path.write_bytes(committed + b'{"data":"\xe2')
    assert store.load(sid).active == head

    def write(i):
        writer = JsonlSessionStore(store.directory)
        return add(writer, sid, head, Message.assistant(str(i)))

    with ThreadPoolExecutor(max_workers=8) as pool:
        leaves = set(pool.map(write, range(40)))
    tree = store.load(sid)
    assert tree.leaves == leaves
    assert path.read_bytes().startswith(committed)
    assert len(path.read_bytes().splitlines()) == 42
    assert {tree.resume(k).messages[-1].text for k in leaves} == set(
        map(str, range(40))
    )


def test_branch_switch_export_and_usage(store, sid, tmp_path):
    first = add(store, sid, sid, Message.user("start"))
    original = add(store, sid, first, Message.assistant("original"))
    fork = store.branch(sid, first)
    model = ModelChange(
        parent_id=fork.active, data=Model(provider="openai", model="two")
    )
    store.append(sid, model)
    usage = UsageEntry(parent_id=model.id, data=Usage(total_tokens=8))
    store.append(sid, usage)
    summary = Compaction(parent_id=usage.id, data="future")
    store.append(sid, summary)
    leaf = add(store, sid, summary.id, Message.assistant("other"))
    tree = store.load(sid)
    assert tree.leaves == {original, leaf}
    assert tree.model().model == "two"
    assert tree.resume().total_usage.total_tokens == 8
    assert len(tree_lines(tree, leaves_only=True)) == 2
    store.switch(sid, original)
    tree = JsonlSessionStore(store.directory).load(sid)
    assert tree.active == original and tree.model().model == "one"
    assert tree.resume().total_usage.total_tokens == 0
    assert [m.text for m in store.reconstruct_messages(sid)] == ["start", "original"]
    target = tmp_path / "export.jsonl"
    conversation = Conversation(store, tmp_path, tree)
    conversation.export(target)
    assert "original" in target.read_text() and "other" not in target.read_text()
    with pytest.raises(FileExistsError):
        conversation.export(target)
    assert target.stat().st_mode & 0o077 == 0


def test_partial_tools_are_never_replayed(store, sid):
    user = add(store, sid, sid, Message.user("do work"))
    calls = add(
        store,
        sid,
        user,
        Message.assistant(
            [
                ToolCallBlock(id=k, name="shell", arguments={"command": "echo hello"})
                for k in ("a", "b")
            ]
        ),
    )
    partial = add(store, sid, calls, Message.tool_result("a", "done"))
    assert store.resume(sid).messages == [Message.user("do work")]
    complete = add(store, sid, partial, Message.tool_result("b", "ok"))
    assert len(store.resume(sid, complete).messages) == 4
    fork = store.branch(sid, partial)
    add(store, sid, fork.active, Message.user("next"))
    assert [m.text for m in store.resume(sid).messages] == ["do work", "next"]


def test_credentials_redacted_in_nested_arguments_and_results(store, sid):
    first = add(
        store, sid, sid, Message.user("actual-credential OPENAI_API_KEY=private123")
    )
    tool = ToolCallBlock(
        id="x",
        name="shell",
        arguments={
            "headers": {"Authorization": "Basic abcxyz"},
            "api_key": "sensitive",
        },
    )
    second = add(store, sid, first, Message.assistant([tool]))
    add(
        store,
        sid,
        second,
        Message.tool_result("x", "Authorization: Bearer dont-save-this"),
    )
    path = store.directory / f"{sid}.jsonl"
    raw = path.read_text()
    for secret in (
        "actual-credential",
        "private123",
        "abcxyz",
        "sensitive",
        "dont-save-this",
    ):
        assert secret not in raw
    assert "[redacted]" in raw
    assert path.stat().st_mode & 0o077 == 0
    assert len(store.resume(sid).messages) == 3


def test_long_chain_is_iterative(store, sid):
    tip = sid
    for i in range(1100):
        tip = add(store, sid, tip, Message.user(str(i)))
    assert len(store.resume(sid).messages) == 1100
    assert len(tree_lines(store.load(sid))) == 1101
