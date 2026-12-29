"""Integration tests for interactive TUI /mcp and global /skill (/skills) managers."""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from rath_cli.auth import AuthStore
from rath_cli.cli.sessions import Conversation
from rath_cli.cli.tui import HarnessTUI
from rath_cli.cli.tui_dialogs import (
    MCP_ADD_SENTINEL,
    SKILL_CREATE_SENTINEL,
    SKILL_IMPORT_SENTINEL,
    SKILL_RELOAD_SENTINEL,
    InputDialog,
    PickerDialog,
)
from rath_cli.config import McpServerConfig, load_config
from rath_cli.mcp import McpManager
from rath_cli.runtime import LocalRuntime
from rath_cli.session import JsonlSessionStore
from rath_cli.skills import SkillRegistry, install_global_skill
from rath_cli.tools import ToolRegistry, register_builtin_tools
from rath_cli.types import ToolCallBlock
from tests.fixtures.providers import ScriptedProvider

_LIVE_SERVER_SOURCE = '''
from mcp.server.mcpserver import MCPServer

server = MCPServer("live-mcp", log_level="ERROR")


@server.tool()
def ping(msg: str) -> str:
    """Echo a ping payload."""
    return f"pong:{msg}"


if __name__ == "__main__":
    server.run(transport="stdio")
'''.strip()


def _make_tui(
    tmp_path: Path,
    *,
    user_config_path: Path | None = None,
    user_skills_dir: Path | None = None,
    mcp_servers: dict[str, McpServerConfig] | None = None,
    mcp_manager: McpManager | None = None,
) -> HarnessTUI:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    skills_dir = user_skills_dir or (tmp_path / "global-skills")
    runtime = LocalRuntime(ws)
    tools = register_builtin_tools(ToolRegistry(), runtime)
    store = JsonlSessionStore.for_workspace(ws, base_dir=tmp_path / "sessions")
    conv = Conversation(store, ws)
    skills = SkillRegistry.discover(workspace=ws, user_dir=skills_dir)
    return HarnessTUI(
        provider=ScriptedProvider([]),
        provider_name="openrouter",
        model_id="openai/gpt-4o",
        runtime=runtime,
        tools=tools,
        permission_mode="workspace",
        conversation=conv,
        skills=skills,
        user_skills_dir=skills_dir,
        mcp_manager=mcp_manager or McpManager(),
        mcp_servers=mcp_servers,
        user_config_path=user_config_path or (tmp_path / "config.toml"),
        auth_store=AuthStore(tmp_path / "auth.json"),
    )


def test_mcp_server_config_validates_stdio_and_http_transports() -> None:
    stdio_cfg = McpServerConfig(command="uvx", args=["mcp-server-fetch"])
    assert stdio_cfg.transport == "stdio"

    http_cfg = McpServerConfig(
        url="https://mcp.example.com/mcp",
        headers={"Authorization": "Bearer secret"},
    )
    assert http_cfg.transport == "http"

    with pytest.raises(ValidationError):
        McpServerConfig()

    with pytest.raises(ValidationError):
        McpServerConfig(command="uvx", url="https://mcp.example.com/mcp")

    with pytest.raises(ValidationError):
        McpServerConfig(url="ftp://mcp.example.com/mcp")


def test_tui_mcp_add_edit_toggle_inspect_and_remove_persists_to_config(
    tmp_path: Path,
) -> None:
    cfg_path = tmp_path / "config.toml"
    tui = _make_tui(tmp_path, user_config_path=cfg_path)

    # Open /mcp modal via slash command
    tui._input_buffer.text = "/mcp"
    tui._submit_input()
    assert isinstance(tui._active_dialog, PickerDialog)
    assert "MCP Servers" in tui._active_dialog.title

    # 1. Add a stdio MCP server through the 4-step wizard
    tui._on_mcp_picker_selected(MCP_ADD_SENTINEL)
    assert isinstance(tui._active_dialog, InputDialog)

    # Invalid name rejected inline
    tui._active_dialog.input_buffer.text = "bad name!"
    assert tui._active_dialog.confirm() is False
    assert "Server name" in tui._active_dialog.error_text

    tui._active_dialog.input_buffer.text = "docs"
    assert tui._active_dialog.confirm() is True

    # Transport picker -> choose stdio
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "stdio"
    assert tui._active_dialog.confirm() is True

    # Command input -> invalid quoting rejected, valid command accepted
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = 'uvx "unterminated'
    assert tui._active_dialog.confirm() is False
    assert "quoting" in tui._active_dialog.error_text.lower()

    tui._active_dialog.input_buffer.text = "uvx docs-mcp --port 9000"
    assert tui._active_dialog.confirm() is True

    # Env input -> malformed rejected, valid KEY=VALUE saved
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "NOT_A_PAIR"
    assert tui._active_dialog.confirm() is False
    assert "KEY=VALUE" in tui._active_dialog.error_text

    secret_token = "tok-mcp-secret-987654"
    tui._active_dialog.input_buffer.text = f"DOCS_TOKEN={secret_token}, MODE=fast"
    assert tui._active_dialog.confirm() is True

    # Reopens MCP Servers picker and persists to config.toml + redacts secret
    assert isinstance(tui._active_dialog, PickerDialog)
    assert "MCP Servers" in tui._active_dialog.title
    assert tui._ctx.conversation is not None
    assert isinstance(tui._ctx.conversation.store, JsonlSessionStore)
    assert secret_token in tui._ctx.conversation.store.secrets

    reloaded = load_config(user_config_path=cfg_path, env={}).config
    assert "docs" in reloaded.mcp_servers
    docs_cfg = reloaded.mcp_servers["docs"]
    assert docs_cfg.transport == "stdio"
    assert docs_cfg.command == "uvx"
    assert docs_cfg.args == ["docs-mcp", "--port", "9000"]
    assert docs_cfg.env == {"DOCS_TOKEN": secret_token, "MODE": "fast"}
    assert docs_cfg.enabled is True

    # 2. Add a remote Streamable HTTP MCP server
    tui._on_mcp_picker_selected(MCP_ADD_SENTINEL)
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "remote"
    assert tui._active_dialog.confirm() is True

    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "http"
    assert tui._active_dialog.confirm() is True

    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "not-a-url"
    assert tui._active_dialog.confirm() is False
    assert "http://" in tui._active_dialog.error_text

    tui._active_dialog.input_buffer.text = "https://mcp.example.com/mcp"
    assert tui._active_dialog.confirm() is True

    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "Authorization=Bearer bearer-secret-7777"
    assert tui._active_dialog.confirm() is True

    reloaded2 = load_config(user_config_path=cfg_path, env={}).config
    assert reloaded2.mcp_servers["remote"].transport == "http"
    assert reloaded2.mcp_servers["remote"].url == "https://mcp.example.com/mcp"
    assert reloaded2.mcp_servers["remote"].headers == {
        "Authorization": "Bearer bearer-secret-7777"
    }

    # 3. Inspect masks secrets in the Review pane
    tui._inspect_mcp_server("docs")
    assert tui._review.document is not None
    review_text = tui._review.document.body.plain
    assert "uvx docs-mcp --port 9000" in review_text
    assert secret_token not in review_text
    assert "DOCS_TOKEN=" in review_text

    # 4. Edit env to clear all variables, and toggle disabled
    tui._edit_mcp_server_kv("docs")
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = ""
    assert tui._active_dialog.confirm() is True

    tui._toggle_mcp_server("docs")
    reloaded3 = load_config(user_config_path=cfg_path, env={}).config
    assert reloaded3.mcp_servers["docs"].env == {}
    assert reloaded3.mcp_servers["docs"].enabled is False

    # 5. Remove 'docs' via Manage MCP menu -> 'remote' stays intact
    tui._open_mcp_server_actions("docs")
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "remove"
    assert tui._active_dialog.confirm() is True

    reloaded4 = load_config(user_config_path=cfg_path, env={}).config
    assert "docs" not in reloaded4.mcp_servers
    assert "remote" in reloaded4.mcp_servers


async def test_tui_mcp_live_connect_and_disconnect_registers_and_unregisters_tools(
    tmp_path: Path,
) -> None:
    server_script = tmp_path / "live_mcp_server.py"
    server_script.write_text(_LIVE_SERVER_SOURCE, encoding="utf-8")

    cfg_path = tmp_path / "config.toml"
    manager = McpManager()
    tui = _make_tui(tmp_path, user_config_path=cfg_path, mcp_manager=manager)

    try:
        # Add server via TUI flow without scheduling uncontrolled bg task, then sync live
        tui._open_mcp_add_name_input()
        assert isinstance(tui._active_dialog, InputDialog)
        tui._active_dialog.input_buffer.text = "live"
        assert tui._active_dialog.confirm() is True

        assert isinstance(tui._active_dialog, PickerDialog)
        tui._active_dialog.filter_buffer.text = "stdio"
        assert tui._active_dialog.confirm() is True

        assert isinstance(tui._active_dialog, InputDialog)
        tui._active_dialog.input_buffer.text = shlex.join(
            [sys.executable, str(server_script)]
        )
        assert tui._active_dialog.confirm() is True

        assert isinstance(tui._active_dialog, InputDialog)
        tui._active_dialog.input_buffer.text = ""
        assert tui._active_dialog.confirm() is True

        # Wait for the scheduled live connection task to finish
        for task in list(tui._bg_tasks):
            await task

        assert "mcp__live__ping" in tui._ctx.tools
        info = manager.get_info("live")
        assert info is not None and info.error is None
        assert info.tools == ("mcp__live__ping",)

        res = await tui._ctx.tools.execute(
            ToolCallBlock(id="t1", name="mcp__live__ping", arguments={"msg": "hello"})
        )
        assert res.failed is False
        assert res.content == "pong:hello"

        # Disable live -> disconnects and unregisters tool immediately
        tui._toggle_mcp_server("live")
        for task in list(tui._bg_tasks):
            await task

        assert "mcp__live__ping" not in tui._ctx.tools
        assert manager.get_info("live") is None
    finally:
        await manager.aclose()
        tui.close()


def test_tui_global_skills_create_activate_inspect_edit_and_remove(
    tmp_path: Path,
) -> None:
    skills_dir = tmp_path / "global-skills"
    tui = _make_tui(tmp_path, user_skills_dir=skills_dir)

    assert "load_skill" not in tui._ctx.tools

    # Open /skills modal via slash command
    tui._input_buffer.text = "/skills"
    tui._submit_input()
    assert isinstance(tui._active_dialog, PickerDialog)
    assert "Skills" in tui._active_dialog.title

    # 1. Create a global skill via 3-step wizard
    tui._on_skills_picker_selected(SKILL_CREATE_SENTINEL)
    assert isinstance(tui._active_dialog, InputDialog)

    # Path traversal name rejected inline
    tui._active_dialog.input_buffer.text = "../escape"
    assert tui._active_dialog.confirm() is False
    assert "Skill name" in tui._active_dialog.error_text

    tui._active_dialog.input_buffer.text = "pr-review"
    assert tui._active_dialog.confirm() is True

    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "Review PRs for correctness and tests"
    assert tui._active_dialog.confirm() is True

    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "Always check edge cases and test coverage."
    assert tui._active_dialog.confirm() is True

    # Persisted on disk as SKILL.md, discovered in registry, load_skill registered
    skill_md = skills_dir / "pr-review" / "SKILL.md"
    assert skill_md.is_file()
    assert tui._ctx.skills is not None
    meta = tui._ctx.skills.get("pr-review")
    assert meta is not None
    assert meta.source == "user"
    assert "load_skill" in tui._ctx.tools

    # 2. Activate via Manage Skill actions
    tui._open_skill_actions("pr-review")
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "activate"
    assert tui._active_dialog.confirm() is True
    assert "pr-review" in tui._ctx.active_skills
    assert any(
        "Always check edge cases" in block
        for block in tui._config().skill_instructions
    )

    # 3. Inspect opens Review pane
    tui._inspect_skill("pr-review")
    assert tui._review.document is not None
    assert "Always check edge cases" in tui._review.document.body.plain

    # 4. Edit global skill updates SKILL.md AND refreshes active skill in session
    tui._open_skill_edit_dialog("pr-review")
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "Updated PR review checklist"
    assert tui._active_dialog.confirm() is True

    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "Check security, performance, and tests."
    assert tui._active_dialog.confirm() is True

    assert "Check security, performance" in tui._ctx.active_skills["pr-review"].instructions
    updated_skill = tui._ctx.skills.get("pr-review")
    assert updated_skill is not None
    assert updated_skill.description == "Updated PR review checklist"

    # 5. Remove global skill deletes folder, deactivates, and unregisters load_skill
    tui._open_skill_actions("pr-review")
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "remove"
    assert tui._active_dialog.confirm() is True

    assert not (skills_dir / "pr-review").exists()
    assert "pr-review" not in tui._ctx.active_skills
    assert tui._ctx.skills.get("pr-review") is None
    assert "load_skill" not in tui._ctx.tools


def test_tui_global_skills_import_local_promote_workspace_and_reload(
    tmp_path: Path,
) -> None:
    skills_dir = tmp_path / "global-skills"
    tui = _make_tui(tmp_path, user_skills_dir=skills_dir)

    # Prepare an external skill folder with supporting resource
    external_skill = tmp_path / "external" / "sql-audit"
    (external_skill / "references").mkdir(parents=True)
    (external_skill / "SKILL.md").write_text(
        "---\nname: sql-audit\ndescription: Audit SQL queries\n---\nCheck indexes and params.\n",
        encoding="utf-8",
    )
    (external_skill / "references" / "rules.md").write_text(
        "Never interpolate untrusted SQL.\n", encoding="utf-8"
    )

    # Import via TUI modal
    tui._on_skills_picker_selected(SKILL_IMPORT_SENTINEL)
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = str(tmp_path / "does-not-exist")
    assert tui._active_dialog.confirm() is False
    assert "not found" in tui._active_dialog.error_text.lower()

    tui._active_dialog.input_buffer.text = str(external_skill)
    assert tui._active_dialog.confirm() is True

    assert (skills_dir / "sql-audit" / "SKILL.md").is_file()
    assert (skills_dir / "sql-audit" / "references" / "rules.md").is_file()
    assert tui._ctx.skills is not None
    imported = tui._ctx.skills.get("sql-audit")
    assert imported is not None
    assert imported.source == "user"
    assert "references/rules.md" in imported.resources

    # Single-file .md import
    standalone = tmp_path / "release-notes.md"
    standalone.write_text("# Release Notes\nSummarize user-facing changes.\n", encoding="utf-8")
    tui._on_skills_picker_selected(SKILL_IMPORT_SENTINEL)
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = str(standalone)
    assert tui._active_dialog.confirm() is True
    assert (skills_dir / "release-notes" / "SKILL.md").is_file()
    assert tui._ctx.skills.get("release-notes") is not None

    # Add a workspace skill on disk, reload live, and promote it to global
    ws_skill = tui._runtime.workspace_root / ".rath" / "skills" / "repo-check"
    ws_skill.mkdir(parents=True)
    (ws_skill / "SKILL.md").write_text(
        "---\nname: repo-check\ndescription: Repo check skill\n---\nRun pytest.\n",
        encoding="utf-8",
    )
    tui._on_skills_picker_selected(SKILL_RELOAD_SENTINEL)
    repo_meta = tui._ctx.skills.get("repo-check")
    assert repo_meta is not None
    assert repo_meta.source == "workspace"

    tui._open_skill_actions("repo-check")
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "copy to global"
    assert tui._active_dialog.confirm() is True
    assert (skills_dir / "repo-check" / "SKILL.md").is_file()


def test_install_global_skill_from_git_url_discovers_nested_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target_dir = tmp_path / "global-skills"

    def _fake_git_clone(
        cmd: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        clone_dest = Path(cmd[-1])
        s1 = clone_dest / "skills" / "git-triage"
        s1.mkdir(parents=True)
        (s1 / "SKILL.md").write_text(
            "---\nname: git-triage\ndescription: Triage git issues\n---\nInspect git log.\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("rath_cli.skills.shutil.which", lambda _name: "/usr/bin/git")
    monkeypatch.setattr("rath_cli.skills.subprocess.run", _fake_git_clone)

    installed = install_global_skill(
        "github:example-org/agent-skills@main",
        skills_dir=target_dir,
    )
    assert len(installed) == 1
    assert installed[0].name == "git-triage"
    assert (target_dir / "git-triage" / "SKILL.md").is_file()
