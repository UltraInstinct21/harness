from pathlib import Path

from rath_cli.permissions import ApprovalOutcome, PermissionPolicy
from rath_cli.runtime import LocalRuntime
from rath_cli.tools import ToolRegistry, register_builtin_tools
from rath_cli.types import ToolCallBlock


async def test_read_only_mode_allows_reads_and_denies_writes_and_shell() -> None:
    policy = PermissionPolicy(mode="read_only")

    assert (await policy.authorize(ToolCallBlock(id="1", name="read_file", arguments={}))).allowed is True

    for tool_name in ("write_file", "edit_file", "shell"):
        decision = await policy.authorize(ToolCallBlock(id="2", name=tool_name, arguments={}))
        assert decision.allowed is False
        assert "read_only" in decision.reason


async def test_workspace_mode_allows_file_tools_and_asks_for_shell() -> None:
    prompts: list[str] = []

    def handler(call: ToolCallBlock) -> ApprovalOutcome:
        prompts.append(call.name)
        return "allow_once"

    policy = PermissionPolicy(mode="workspace", approval_handler=handler)

    for tool_name in ("read_file", "write_file", "edit_file"):
        assert (await policy.authorize(ToolCallBlock(id="1", name=tool_name, arguments={}))).allowed is True
    assert prompts == []

    # Shell prompts every time with allow_once
    assert (await policy.authorize(ToolCallBlock(id="2", name="shell", arguments={}))).allowed is True
    assert (await policy.authorize(ToolCallBlock(id="3", name="shell", arguments={}))).allowed is True
    assert prompts == ["shell", "shell"]


async def test_ask_mode_supports_session_approval_and_async_handler() -> None:
    calls = 0

    async def async_handler(call: ToolCallBlock) -> ApprovalOutcome:
        nonlocal calls
        calls += 1
        return "allow_session" if call.name == "write_file" else "deny"

    policy = PermissionPolicy(mode="ask", approval_handler=async_handler)

    assert (await policy.authorize(ToolCallBlock(id="1", name="read_file", arguments={}))).allowed is True
    assert calls == 0

    # First write_file prompts and grants session approval; second does not prompt
    assert (await policy.authorize(ToolCallBlock(id="2", name="write_file", arguments={}))).allowed is True
    assert (await policy.authorize(ToolCallBlock(id="3", name="write_file", arguments={}))).allowed is True
    assert calls == 1
    assert "write_file" in policy.session_approved

    denied = await policy.authorize(ToolCallBlock(id="4", name="shell", arguments={}))
    assert denied.allowed is False
    assert calls == 2


async def test_headless_mode_denies_without_blocking() -> None:
    policy = PermissionPolicy(mode="ask", approval_handler=None)
    decision = await policy.authorize(ToolCallBlock(id="1", name="write_file", arguments={}))
    assert decision.allowed is False
    assert "headless" in decision.reason


async def test_unrestricted_mode_and_tool_overrides() -> None:
    policy = PermissionPolicy(
        mode="unrestricted",
        tool_overrides={"shell": "deny"},
    )
    assert (await policy.authorize(ToolCallBlock(id="1", name="write_file", arguments={}))).allowed is True
    denied = await policy.authorize(ToolCallBlock(id="2", name="shell", arguments={}))
    assert denied.allowed is False


async def test_registry_enforces_permission_policy_without_running_tool(tmp_path: Path) -> None:
    reg = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))
    policy = PermissionPolicy(mode="read_only")

    res = await reg.execute(
        ToolCallBlock(
            id="w1",
            name="write_file",
            arguments={"path": "blocked.txt", "content": "should not exist"},
        ),
        permission_policy=policy,
    )
    assert res.is_error is True
    assert "Permission denied" in res.content
    assert not (tmp_path / "blocked.txt").exists()


async def test_extended_builtin_tools_permission_buckets() -> None:
    read_only = PermissionPolicy(mode="read_only")
    for name in ("read_file", "list_dir", "glob", "grep", "todo_write", "ask_user"):
        assert (await read_only.authorize(ToolCallBlock(id="1", name=name, arguments={}))).allowed is True
    for name in ("write_file", "edit_file", "delete_file", "move_file", "shell", "web_fetch"):
        assert (await read_only.authorize(ToolCallBlock(id="2", name=name, arguments={}))).allowed is False

    prompts: list[str] = []
    workspace = PermissionPolicy(
        mode="workspace",
        approval_handler=lambda call: (prompts.append(call.name) or "allow_once"),  # type: ignore[func-returns-value]
    )
    for name in (
        "read_file",
        "list_dir",
        "glob",
        "grep",
        "todo_write",
        "ask_user",
        "write_file",
        "edit_file",
        "delete_file",
        "move_file",
    ):
        assert (await workspace.authorize(ToolCallBlock(id="3", name=name, arguments={}))).allowed is True
    assert prompts == []

    for name in ("shell", "web_fetch"):
        assert (await workspace.authorize(ToolCallBlock(id="4", name=name, arguments={}))).allowed is True
    assert prompts == ["shell", "web_fetch"]
