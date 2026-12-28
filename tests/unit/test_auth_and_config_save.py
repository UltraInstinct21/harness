"""Unit tests for secure 0600 AuthStore and atomic TOML user config persistence."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
from pydantic import ValidationError

from rath_cli.auth import AuthStore, default_auth_path, mask_secret, resolve_api_key
from rath_cli.config import load_config, save_user_config_updates
from rath_cli.session import JsonlSessionStore


def test_default_auth_path_respects_env_and_platform(tmp_path: Path) -> None:
    explicit = tmp_path / "custom-auth.json"
    assert default_auth_path({"RATH_AUTH_FILE": str(explicit)}) == explicit
    assert default_auth_path({"HARNESS_AUTH_FILE": str(explicit)}) == explicit

    xdg = default_auth_path({"XDG_CONFIG_HOME": str(tmp_path / "xdg")}, platform="linux")
    assert xdg == tmp_path / "xdg" / "rath" / "auth.json"


def test_auth_store_permissions_crud_and_masking(tmp_path: Path) -> None:
    auth_path = tmp_path / "cfg" / "auth.json"
    store = AuthStore(auth_path)

    assert store.load() == {}
    assert store.get("openai") is None

    store.set("OpenAI", "sk-proj-secret-value-9876")
    assert store.get("openai") == "sk-proj-secret-value-9876"
    assert stat.S_IMODE(os.stat(auth_path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(auth_path.parent).st_mode) == 0o700
    assert mask_secret("sk-proj-secret-value-9876") == "sk-p…9876"
    assert mask_secret("short") == "••••"

    # Rejects empty or newline-bearing keys
    with pytest.raises(ValueError, match="empty"):
        store.set("openai", "   ")
    with pytest.raises(ValueError, match="control"):
        store.set("openai", "sk-bad\nkey")

    # Precedence: env var overrides saved key
    key_saved, src_saved = resolve_api_key("openai", env={}, auth_store=store)
    assert (key_saved, src_saved) == ("sk-proj-secret-value-9876", "saved")

    key_env, src_env = resolve_api_key(
        "openai", env={"OPENAI_API_KEY": "sk-env-wins"}, auth_store=store
    )
    assert (key_env, src_env) == ("sk-env-wins", "env")

    assert store.delete("openai") is True
    assert store.delete("openai") is False
    assert store.get("openai") is None


def test_auth_store_rejects_symlink(tmp_path: Path) -> None:
    target = tmp_path / "real.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "auth.json"
    link.symlink_to(target)

    store = AuthStore(link)
    assert store.load() == {}
    with pytest.raises(OSError, match="symlink"):
        store.set("openai", "sk-test-1234567890")


def test_save_user_config_updates_preserves_other_sections_and_validates(
    tmp_path: Path,
) -> None:
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        """
[defaults]
provider = "openai"
model = "gpt-4o"

[mcp_servers.docs]
command = "python"
args = ["-m", "docs_mcp"]
timeout = 20.0
""".strip(),
        encoding="utf-8",
    )

    # Update settings while preserving [mcp_servers.docs]
    saved_path, cfg = save_user_config_updates(
        {
            "permissions": {"mode": "ask"},
            "budget": {"max_turns": 15},
            "retry": {"jitter": False},
            "api_key": "sk-should-be-stripped",
        },
        user_config_path=cfg_path,
    )
    assert saved_path == cfg_path
    assert cfg.permissions.mode == "ask"
    assert cfg.budget.max_turns == 15
    assert cfg.retry.jitter is False
    assert "docs" in cfg.mcp_servers
    assert "sk-should-be-stripped" not in cfg_path.read_text(encoding="utf-8")

    # Reload via load_config confirms round-trip TOML validity
    reloaded = load_config(user_config_path=cfg_path, env={}).config
    assert reloaded.permissions.mode == "ask"
    assert reloaded.budget.max_turns == 15
    assert reloaded.mcp_servers["docs"].args == ["-m", "docs_mcp"]

    # Unsetting optional field removes it cleanly
    _, after_unset = save_user_config_updates(
        {"budget": {"max_turns": None}},
        user_config_path=cfg_path,
    )
    assert after_unset.budget.max_turns is None

    # Invalid update raises ValidationError and does NOT clobber existing file
    before = cfg_path.read_text(encoding="utf-8")
    with pytest.raises(ValidationError):
        save_user_config_updates(
            {"context": {"compact_threshold": 0.4, "compact_target": 0.8}},
            user_config_path=cfg_path,
        )
    assert cfg_path.read_text(encoding="utf-8") == before


def test_legacy_harness_migration_for_config_auth_sessions_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Legacy ~/.config/harness/config.toml loads with migration notice when rath config missing
    xdg = tmp_path / "xdg"
    legacy_cfg = xdg / "harness" / "config.toml"
    legacy_cfg.parent.mkdir(parents=True)
    legacy_cfg.write_text('[permissions]\nmode = "ask"\n', encoding="utf-8")

    loaded = load_config(
        env={"XDG_CONFIG_HOME": str(xdg), "HARNESS_LOG_LEVEL": "INFO"},
    )
    assert loaded.config.permissions.mode == "ask"
    assert loaded.config.logging.level == "INFO"
    assert any("legacy user config" in w for w in loaded.warnings)
    assert any("HARNESS_LOG_LEVEL" in w for w in loaded.warnings)

    # 2. Legacy auth.json fallback reads existing key, and set() migrates writes to new rath path
    new_auth = xdg / "rath" / "auth.json"
    legacy_auth = xdg / "harness" / "auth.json"
    AuthStore(legacy_auth).set("openai", "sk-legacy-migrated-1234")

    migrating_store = AuthStore(new_auth, fallback_path=legacy_auth)
    assert migrating_store.get("openai") == "sk-legacy-migrated-1234"
    migrating_store.set("anthropic", "sk-ant-new-5678")
    assert new_auth.is_file()
    assert migrating_store.get("openai") == "sk-legacy-migrated-1234"
    assert migrating_store.get("anthropic") == "sk-ant-new-5678"

    # 3. Legacy ~/.harness/sessions/<key> is found automatically until ~/.rath/sessions/<key> exists
    home = tmp_path / "home"
    ws = tmp_path / "project"
    ws.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("RATH_SESSION_DIR", raising=False)
    monkeypatch.delenv("HARNESS_SESSION_DIR", raising=False)

    legacy_store = JsonlSessionStore.for_workspace(ws, base_dir=home / ".harness" / "sessions")
    legacy_store.directory.mkdir(parents=True)
    detected = JsonlSessionStore.for_workspace(ws)
    assert detected.directory == legacy_store.directory
