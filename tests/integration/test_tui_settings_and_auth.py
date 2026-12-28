"""Integration tests for OpenCode-style TUI /settings and secure /connect dialogs."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from rath_cli.auth import AuthStore
from rath_cli.cli.app import resolve_provider_and_model
from rath_cli.cli.sessions import Conversation
from rath_cli.cli.tui import HarnessTUI
from rath_cli.cli.tui_dialogs import InputDialog, PickerDialog
from rath_cli.config import load_config
from rath_cli.runtime import LocalRuntime
from rath_cli.session import JsonlSessionStore
from rath_cli.tools import ToolRegistry, register_builtin_tools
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
