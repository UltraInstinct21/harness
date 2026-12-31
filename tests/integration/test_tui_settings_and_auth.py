"""Integration tests for OpenCode-style TUI /settings and secure /connect dialogs."""

from __future__ import annotations

import importlib
import os
import stat
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from rath_cli.auth import AuthStore
from rath_cli.cli.app import app, resolve_provider_and_model
from rath_cli.cli.sessions import Conversation
from rath_cli.cli.tui import HarnessTUI
from rath_cli.cli.tui_dialogs import InputDialog, PickerDialog
from rath_cli.config import ProviderEndpointConfig, load_config
from rath_cli.provider.base import AuthenticationError
from rath_cli.runtime import LocalRuntime
from rath_cli.session import JsonlSessionStore
from rath_cli.tools import ToolRegistry, register_builtin_tools
from rath_cli.types import MessageEndEvent, TextDeltaEvent
from tests.fixtures.providers import ScriptedProvider


def _make_tui(
    tmp_path: Path,
    *,
    auth_store: AuthStore | None = None,
    user_config_path: Path | None = None,
) -> HarnessTUI:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    runtime = LocalRuntime(ws)
    tools = register_builtin_tools(ToolRegistry(), runtime)
    store = JsonlSessionStore.for_workspace(ws, base_dir=tmp_path / "sessions")
    conv = Conversation(store, ws)
    provider = ScriptedProvider([])
    return HarnessTUI(
        provider=provider,
        provider_name="openrouter",
        model_id="openai/gpt-4o",
        runtime=runtime,
        tools=tools,
        permission_mode="workspace",
        conversation=conv,
        user_config_path=user_config_path or (tmp_path / "config.toml"),
        auth_store=auth_store or AuthStore(tmp_path / "auth.json"),
        provider_factory_builder=lambda name, key: (lambda: ScriptedProvider([])),
    )


def test_tui_settings_window_edits_toggles_validates_and_persists(
    tmp_path: Path,
) -> None:
    cfg_path = tmp_path / "config.toml"
    tui = _make_tui(tmp_path, user_config_path=cfg_path)

    # Open /settings via slash command
    tui._input_buffer.text = "/settings"
    tui._submit_input()
    assert isinstance(tui._active_dialog, PickerDialog)
    assert "Settings" in tui._active_dialog.title

    # 1. Toggle retry.jitter directly on Enter
    tui._edit_setting("retry.jitter")
    assert tui._retry_jitter is False
    assert isinstance(tui._active_dialog, PickerDialog)

    # 2. Switch permission mode via sub-picker
    tui._edit_setting("permissions.mode")
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "ask"
    assert tui._active_dialog.confirm() is True
    assert tui._ctx.policy.mode == "ask"

    # 3. Edit numeric budget.max_turns via InputDialog (invalid rejected inline, valid saved)
    tui._edit_setting("budget.max_turns")
    assert isinstance(tui._active_dialog, InputDialog)
    assert tui._active_dialog.secret is False

    tui._active_dialog.input_buffer.text = "not-a-number"
    assert tui._active_dialog.confirm() is False
    assert "integer" in tui._active_dialog.error_text.lower()

    tui._active_dialog.input_buffer.text = "12"
    assert tui._active_dialog.confirm() is True
    assert tui._max_turns == 12

    # Verify everything persisted cleanly to config.toml
    reloaded = load_config(user_config_path=cfg_path, env={}).config
    assert reloaded.retry.jitter is False
    assert reloaded.permissions.mode == "ask"
    assert reloaded.budget.max_turns == 12


def test_tui_connect_window_saves_masked_api_key_and_hot_enables_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    auth_path = tmp_path / "auth.json"
    auth_store = AuthStore(auth_path)
    tui = _make_tui(tmp_path, auth_store=auth_store)

    assert "openai" not in tui._ctx.available_providers

    # Open /connect via slash command
    tui._input_buffer.text = "/connect"
    tui._submit_input()
    assert isinstance(tui._active_dialog, PickerDialog)
    assert "Connect" in tui._active_dialog.title

    # Select unconfigured "openai" -> opens masked InputDialog(secret=True)
    tui._on_connect_provider_selected("openai")
    assert isinstance(tui._active_dialog, InputDialog)
    assert tui._active_dialog.secret is True

    # Empty key rejected inline
    tui._active_dialog.input_buffer.text = "   "
    assert tui._active_dialog.confirm() is False
    assert "empty" in tui._active_dialog.error_text.lower()

    # Valid secret key saved with 0600, wiped from input buffer, hot-enabled, and redacted
    secret_key = "sk-test-tui-secret-key-9999"
    dialog = tui._active_dialog
    dialog.input_buffer.text = secret_key
    assert dialog.confirm() is True
    assert dialog.input_buffer.text == ""

    assert auth_store.get("openai") == secret_key
    assert stat.S_IMODE(os.stat(auth_path).st_mode) == 0o600
    assert "openai" in tui._ctx.available_providers
    assert "openai" in tui._provider_factories
    assert tui._ctx.conversation is not None
    assert isinstance(tui._ctx.conversation.store, JsonlSessionStore)
    assert secret_key in tui._ctx.conversation.store.secrets

    # Raw secret NEVER appears in transcript; only masked preview appears
    transcript_text = "\n".join(
        "".join(frag[1] for frag in line)
        for line in tui._transcript.lines
    )
    assert secret_key not in transcript_text
    assert "sk-t…9999" in transcript_text

    # CLI model/provider resolution immediately picks up saved auth.json key
    prov, model, resolved_key = resolve_provider_and_model(
        model_arg="openai/gpt-4o",
        provider_arg=None,
        env={},
        auth_store=auth_store,
    )
    assert (prov, model, resolved_key) == ("openai", "gpt-4o", secret_key)

    # Selecting "openai" again offers Update / Remove -> Remove deletes key
    tui._on_connect_provider_selected("openai")
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "remove"
    assert tui._active_dialog.confirm() is True
    assert auth_store.get("openai") is None
    assert "openai" not in tui._ctx.available_providers


def test_tui_llama_cpp_base_url_in_settings_and_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLAMA_CPP_BASE_URL", raising=False)
    cfg_path = tmp_path / "config.toml"
    tui = _make_tui(tmp_path, user_config_path=cfg_path)

    # 1. Configure via /connect -> llama_cpp -> Set llama.cpp base URL
    tui._on_connect_provider_selected("llama_cpp")
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "base url"
    assert tui._active_dialog.confirm() is True
    assert isinstance(tui._active_dialog, InputDialog)

    # Invalid URL rejected inline
    tui._active_dialog.input_buffer.text = "localhost:8080"
    assert tui._active_dialog.confirm() is False
    assert "http://" in tui._active_dialog.error_text

    # Valid URL persisted to [providers.llama_cpp] base_url in config.toml
    tui._active_dialog.input_buffer.text = "http://192.168.1.50:8080/v1"
    assert tui._active_dialog.confirm() is True
    assert tui._llama_cpp_base_url() == "http://192.168.1.50:8080/v1"
    reloaded = load_config(user_config_path=cfg_path, env={}).config
    assert reloaded.providers["llama_cpp"].base_url == "http://192.168.1.50:8080/v1"

    # 2. Clearing via /settings -> providers.llama_cpp.base_url restores default
    tui._edit_setting("providers.llama_cpp.base_url")
    assert isinstance(tui._active_dialog, InputDialog)
    assert tui._active_dialog.input_buffer.text == "http://192.168.1.50:8080/v1"
    tui._active_dialog.input_buffer.text = ""
    assert tui._active_dialog.confirm() is True
    assert tui._llama_cpp_base_url() is None
    reloaded2 = load_config(user_config_path=cfg_path, env={}).config
    assert "llama_cpp" not in reloaded2.providers or reloaded2.providers["llama_cpp"].base_url is None


def test_first_run_cli_launches_tui_without_model_or_key_and_uses_cwd_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_dir = tmp_path / "my-project"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)

    for var in (
        "MODEL_ID",
        "PROVIDER",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENCODE_ZEN_API_KEY",
        "RATH_CONFIG",
        "HARNESS_CONFIG",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("RATH_AUTH_FILE", str(tmp_path / "xdg" / "rath" / "auth.json"))
    monkeypatch.setenv("RATH_SESSION_DIR", str(tmp_path / "sessions"))

    captured: list[HarnessTUI] = []

    async def _fake_run(self: HarnessTUI) -> int:
        captured.append(self)
        return 0

    cli_app = importlib.import_module("rath_cli.cli.app")
    monkeypatch.setattr(cli_app.HarnessTUI, "run", _fake_run)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    runner = CliRunner()
    result = runner.invoke(app, [])
    assert result.exit_code == 0, result.output
    assert len(captured) == 1

    tui = captured[0]
    assert tui._is_model_configured() is False
    assert tui._initial_setup == "connect"
    assert "opencode_zen_free" not in tui._ctx.available_providers
    assert tui._persist_model_selection is True
    assert tui._runtime.workspace_root == project_dir.resolve()
    assert tui._ctx.conversation is not None
    assert tui._ctx.conversation.workspace == str(project_dir.resolve())


def test_first_run_cli_positional_workspace_and_existing_key_opens_model_picker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_dir = tmp_path / "other-project"
    project_dir.mkdir()
    monkeypatch.chdir(tmp_path)

    for var in (
        "MODEL_ID",
        "PROVIDER",
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENCODE_ZEN_API_KEY",
        "RATH_CONFIG",
        "HARNESS_CONFIG",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("OPENAI_API_KEY", "sk-existing-env-key-1234")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("RATH_AUTH_FILE", str(tmp_path / "xdg" / "rath" / "auth.json"))
    monkeypatch.setenv("RATH_SESSION_DIR", str(tmp_path / "sessions"))

    captured: list[HarnessTUI] = []

    async def _fake_run(self: HarnessTUI) -> int:
        captured.append(self)
        return 0

    cli_app = importlib.import_module("rath_cli.cli.app")
    monkeypatch.setattr(cli_app.HarnessTUI, "run", _fake_run)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    runner = CliRunner()
    result = runner.invoke(app, [str(project_dir)])
    assert result.exit_code == 0, result.output
    assert len(captured) == 1

    tui = captured[0]
    assert tui._initial_setup == "model"
    assert tui._runtime.workspace_root == project_dir.resolve()
    assert "openai" in tui._ctx.available_providers


async def test_first_run_tui_setup_connect_to_model_persists_and_anchors_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENCODE_ZEN_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    ws = tmp_path / "workspace-repo"
    ws.mkdir()
    cfg_path = tmp_path / "config.toml"
    auth_store = AuthStore(tmp_path / "auth.json")
    runtime = LocalRuntime(ws)
    tools = register_builtin_tools(ToolRegistry(), runtime)
    store = JsonlSessionStore.for_workspace(ws, base_dir=tmp_path / "sessions")
    conv = Conversation(store, ws)

    class CatalogProvider(ScriptedProvider):
        async def list_models(self) -> tuple[str, ...]:
            return ("live-chat-model", "live-alternate-model")

    class RejectedCatalogProvider(ScriptedProvider):
        async def list_models(self) -> tuple[str, ...]:
            request = httpx.Request("GET", "https://api.openai.com/v1/models")
            httpx.Response(401, request=request).raise_for_status()
            return ()

    test_then_chat = CatalogProvider(
        [
            [TextDeltaEvent(text="OK"), MessageEndEvent(finish_reason="stop")],
            [
                TextDeltaEvent(text="workspace checked"),
                MessageEndEvent(finish_reason="stop"),
            ],
        ]
    )

    def _factory_builder(prov_name: str, prov_key: str) -> Any:
        def _make() -> ScriptedProvider:
            if prov_key == "sk-wrong-key-5678":
                return RejectedCatalogProvider(
                    [AuthenticationError(f"Invalid credential {prov_key}")]
                )
            return test_then_chat

        return _make

    tui = HarnessTUI(
        provider=None,
        provider_name="",
        model_id="",
        initial_setup="connect",
        persist_model_selection=True,
        runtime=runtime,
        tools=tools,
        permission_mode="workspace",
        conversation=conv,
        user_config_path=cfg_path,
        auth_store=auth_store,
        provider_factory_builder=_factory_builder,
    )

    # Header indicates setup is needed rather than showing a broken "/"
    header_text = "".join(frag[1] for frag in tui._get_header_text())
    assert "setup required" in header_text
    assert ws.name in header_text

    # Trying to send a prompt before setup preserves draft & opens /connect
    tui._input_buffer.text = "list workspace files"
    tui._submit_input()
    assert tui._input_buffer.text == "list workspace files"
    assert isinstance(tui._active_dialog, PickerDialog)
    assert "Connect" in tui._active_dialog.title

    # Choose OpenAI and enter a masked key. No credentials are written before the test.
    tui._active_dialog.filter_buffer.text = "OpenAI"
    assert tui._active_dialog.confirm()
    assert isinstance(tui._active_dialog, InputDialog)
    assert tui._active_dialog.secret is True
    tui._active_dialog.input_buffer.text = "sk-wrong-key-5678"
    assert tui._active_dialog.confirm()

    assert isinstance(tui._active_dialog, PickerDialog)
    assert "Select Model" in tui._active_dialog.title
    assert tui._active_dialog.selected_option is None
    assert tui._catalog_task is not None
    await tui._catalog_task
    assert "check your credentials" in (tui._active_dialog.status or "")
    assert tui._active_dialog.selected_option is None
    tui._active_dialog.filter_buffer.text = "live-alternate-model"
    assert tui._active_dialog.selected_option is not None
    assert tui._active_dialog.selected_option.value == (
        "openai",
        "live-alternate-model",
    )
    assert tui._active_dialog.confirm()
    for task in tuple(tui._bg_tasks):
        await task
    assert isinstance(tui._active_dialog, PickerDialog)
    assert tui._active_dialog.status == "Test failed. Invalid credential [redacted]"
    assert auth_store.load() == {}
    assert not cfg_path.exists()
    assert not tui._ctx.state.messages

    tui._active_dialog.cancel()
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "sk-first-run-openai-5678"
    assert tui._active_dialog.confirm()
    assert isinstance(tui._active_dialog, PickerDialog)
    assert tui._catalog_task is not None
    tui._active_dialog.filter_buffer.text = "live-chat"
    await tui._catalog_task
    assert tui._active_dialog.filter_buffer.text == "live-chat"
    assert tui._active_dialog.selected_option is not None
    assert tui._active_dialog.selected_option.value == ("openai", "live-chat-model")
    assert tui._active_dialog.confirm()
    for task in tuple(tui._bg_tasks):
        await task

    assert tui._is_model_configured() is True
    assert tui._ctx.provider_name == "openai"
    assert tui._ctx.model_id == "live-chat-model"
    assert auth_store.get("openai") == "sk-first-run-openai-5678"
    assert not tui._ctx.state.messages
    assert test_then_chat.requests[0].messages[0].text == "Reply with OK."

    # Saved automatically as defaults in user config.toml
    reloaded = load_config(user_config_path=cfg_path, env={}).config
    assert reloaded.defaults.provider == "openai"
    assert reloaded.defaults.model == "live-chat-model"

    # Agent system prompt anchors this session to the active workspace directory
    effective_system = tui._config().system
    assert effective_system is not None
    assert str(ws.resolve()) in effective_system
    assert "default workspace" in effective_system.lower()

    # Running a turn now works immediately with the newly connected provider
    await tui._run_agent_turn("list workspace files")
    assert len(test_then_chat.requests) == 2
    assert test_then_chat.requests[1].model == "live-chat-model"
    assert test_then_chat.requests[1].system is not None
    assert str(ws.resolve()) in test_then_chat.requests[1].system

    # The slash command loads only the catalog of the selected provider.
    catalog_requests: list[str] = []

    class AnthropicCatalog(ScriptedProvider):
        async def list_models(self) -> tuple[str, ...]:
            catalog_requests.append("anthropic")
            return ("anthropic-model",)

    tui._provider_factories["anthropic"] = AnthropicCatalog
    tui._ctx.available_providers |= {"anthropic"}
    tui._input_buffer.text = "/models"
    tui._submit_input()
    assert isinstance(tui._active_dialog, PickerDialog)
    chooser = tui._active_dialog
    assert chooser.title == "Select Provider"
    assert tui._catalog_task is None
    chooser.filter_buffer.text = "Anthropic"
    assert chooser.confirm()
    assert isinstance(tui._active_dialog, PickerDialog)
    assert tui._active_dialog.title == "Select Model · Anthropic"
    assert tui._catalog_task is not None
    await tui._catalog_task
    assert catalog_requests == ["anthropic"]
    assert [
        row.option.value for row in tui._active_dialog.visible_rows if row.option
    ] == [("anthropic", "anthropic-model")]
    tui._active_dialog.cancel()
    assert tui._active_dialog is chooser
    chooser.filter_buffer.text = "OpenAI"
    assert chooser.confirm()
    assert isinstance(tui._active_dialog, PickerDialog)
    assert tui._active_dialog.title == "Select Model · OpenAI"
    assert tui._catalog_task is not None
    await tui._catalog_task
    assert catalog_requests == ["anthropic"]
    tui._active_dialog.filter_buffer.text = "live-alternate"
    assert tui._active_dialog.selected_option is not None
    assert tui._active_dialog.selected_option.value == (
        "openai",
        "live-alternate-model",
    )
    await tui._stack.aclose()
    tui.close()


async def test_onboarding_local_server_persists_tested_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLAMA_CPP_BASE_URL", raising=False)
    monkeypatch.delenv("LLAMA_CPP_API_KEY", raising=False)
    tui = _make_tui(tmp_path)
    endpoint_url = "http://127.0.0.1:9999/v1"
    provider = ScriptedProvider(
        [[TextDeltaEvent(text="OK"), MessageEndEvent(finish_reason="stop")]]
    )

    def build(name: str, key: str, endpoint: ProviderEndpointConfig) -> Any:
        assert name == "llama_cpp"
        assert key == ""
        assert endpoint.base_url == endpoint_url
        return lambda: provider

    tui._setup_endpoint_factory_builder = build
    tui._open_onboarding()
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "llama.cpp"
    assert tui._active_dialog.confirm()
    assert isinstance(tui._active_dialog, InputDialog)
    tui._active_dialog.input_buffer.text = "http://"
    assert not tui._active_dialog.confirm()
    tui._active_dialog.input_buffer.text = endpoint_url
    assert tui._active_dialog.confirm()
    assert isinstance(tui._active_dialog, InputDialog)
    assert tui._active_dialog.confirm()  # Local server accepts anonymous requests.
    assert isinstance(tui._active_dialog, PickerDialog)
    assert not tui._user_config_path.exists()
    assert tui._catalog_task is not None
    await tui._catalog_task
    assert "catalog unsupported" in (tui._active_dialog.status or "")
    assert tui._active_dialog.selected_option is None
    tui._active_dialog.filter_buffer.text = "local/custom"
    assert tui._active_dialog.confirm()
    for task in tuple(tui._bg_tasks):
        await task
    config = load_config(user_config_path=tui._user_config_path, env={}).config
    assert config.providers["llama_cpp"].base_url == endpoint_url
    assert config.defaults.model == "local/custom"
    assert tui._auth_store.load() == {}
    assert tui._ctx.provider_name == "llama_cpp"
    await tui._stack.aclose()
    tui.close()


def test_zen_setup_offers_only_the_console_api_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENCODE_ZEN_API_KEY", raising=False)
    tui = _make_tui(tmp_path)
    tui._open_connect_dialog()
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "zen"
    assert [
        row.option.value for row in tui._active_dialog.visible_rows if row.option
    ] == ["opencode_zen"]

    tui._open_onboarding()
    assert isinstance(tui._active_dialog, PickerDialog)
    tui._active_dialog.filter_buffer.text = "zen"
    assert [
        row.option.value for row in tui._active_dialog.visible_rows if row.option
    ] == ["opencode_zen"]
    assert tui._active_dialog.confirm()
    assert isinstance(tui._active_dialog, InputDialog)
    assert tui._active_dialog.secret
    assert not tui._active_dialog.confirm()
    assert "Enter an API key" in tui._active_dialog.error_text
    tui._active_dialog.input_buffer.text = "test-console-key"
    assert tui._active_dialog.confirm()
    assert isinstance(tui._active_dialog, PickerDialog)
    assert "Select Model" in tui._active_dialog.title
    assert not tui._auth_store.load()
    tui.close()
