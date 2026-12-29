"""Layered TOML, environment, and CLI configuration with untrusted-project guards."""

import json
import os
import re
import sys
import tempfile
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from rath_cli.permissions import PermissionMode, PolicyAction
from rath_cli.types import FrozenModel

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

_PERMISSION_RANK: dict[str, int] = {
    "read_only": 0,
    "ask": 1,
    "workspace": 2,
    "unrestricted": 3,
}

# Keys that an untrusted project .harness.toml is never allowed to set.
_UNTRUSTED_TOP_LEVEL_KEYS: frozenset[str] = frozenset(
    {"api_key", "api_keys", "providers", "sessions", "extensions", "mcp_servers"}
)


class DefaultsConfig(FrozenModel):
    provider: str | None = None
    model: str | None = None
    system: str | None = None
    request_timeout: float | None = Field(default=None, gt=0)


class ContextConfig(FrozenModel):
    context_window: int | None = Field(default=None, ge=128)
    max_output_tokens: int | None = Field(default=None, gt=0)
    compact_threshold: float = Field(default=0.80, gt=0.0, lt=1.0)
    compact_target: float = Field(default=0.50, gt=0.0, lt=1.0)
    compact_mode: Literal["hybrid", "llm", "local"] = "hybrid"
    model_windows: dict[str, int] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_ratios(self) -> ContextConfig:
        if self.compact_target >= self.compact_threshold:
            raise ValueError("compact_target must be less than compact_threshold")
        return self


class BudgetConfig(FrozenModel):
    max_turns: int | None = Field(default=None, gt=0)
    max_tool_calls: int | None = Field(default=None, gt=0)
    max_duration_seconds: float | None = Field(default=None, gt=0)
    max_total_tokens: int | None = Field(default=None, gt=0)
    max_tool_output_chars: int = Field(default=16_000, gt=0)


class RetryConfig(FrozenModel):
    max_retries: int = Field(default=2, ge=0)
    base_delay: float = Field(default=0.5, ge=0.0)
    max_delay: float = Field(default=10.0, ge=0.0)
    jitter: bool = True


class PermissionsConfig(FrozenModel):
    mode: PermissionMode = "workspace"
    tool_overrides: dict[str, PolicyAction] = Field(default_factory=dict)


class ProviderEndpointConfig(FrozenModel):
    """Trusted user-level endpoint settings (API keys are always resolved separately)."""

    base_url: str | None = None
    timeout: float | None = Field(default=None, gt=0)
    extra_headers: dict[str, str] = Field(default_factory=dict)


class SessionsConfig(FrozenModel):
    dir: str | None = None


class LoggingConfig(FrozenModel):
    level: LogLevel = "WARNING"
    file: str | None = None
    stderr: bool = False


class ExtensionsConfig(FrozenModel):
    enabled: list[str] = Field(default_factory=list)


class McpServerConfig(FrozenModel):
    """Trusted user-level MCP server definition (stdio command or Streamable HTTP URL)."""

    command: str | None = Field(default=None, min_length=1)
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str | None = None
    url: str | None = Field(default=None, min_length=1)
    headers: dict[str, str] = Field(default_factory=dict)
    timeout: float | None = Field(default=None, gt=0)
    enabled: bool = True

    @property
    def transport(self) -> Literal["stdio", "http"]:
        return "http" if self.url is not None else "stdio"

    @model_validator(mode="after")
    def _validate_transport(self) -> McpServerConfig:
        has_cmd = bool(self.command and self.command.strip())
        has_url = bool(self.url and self.url.strip())
        if has_cmd == has_url:
            raise ValueError(
                "MCP server config must specify exactly one of 'command' (stdio) or 'url' (http)."
            )
        if (
            has_url
            and self.url is not None
            and not self.url.startswith(("http://", "https://"))
        ):
            raise ValueError("MCP server 'url' must start with http:// or https://.")
        return self


class HarnessConfig(FrozenModel):
    """Validated application configuration assembled across all precedence layers."""

    defaults: DefaultsConfig = Field(default_factory=DefaultsConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    retry: RetryConfig = Field(default_factory=RetryConfig)
    permissions: PermissionsConfig = Field(default_factory=PermissionsConfig)
    providers: dict[str, ProviderEndpointConfig] = Field(default_factory=dict)
    sessions: SessionsConfig = Field(default_factory=SessionsConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    extensions: ExtensionsConfig = Field(default_factory=ExtensionsConfig)
    mcp_servers: dict[str, McpServerConfig] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LoadedConfig:
    """Resolved HarnessConfig plus non-fatal warnings and loaded source paths."""

    config: HarnessConfig
    warnings: tuple[str, ...] = ()
    sources: tuple[Path, ...] = field(default_factory=tuple)


def default_user_config_path(
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
) -> Path:
    """Return the platform-appropriate user configuration TOML path for Rath."""
    env_map = env if env is not None else os.environ
    explicit = (
        env_map.get("RATH_CONFIG", "").strip()
        or env_map.get("HARNESS_CONFIG", "").strip()
    )
    if explicit:
        return Path(explicit).expanduser()

    plat = platform if platform is not None else sys.platform
    if plat == "darwin":
        return Path.home() / "Library" / "Application Support" / "rath" / "config.toml"
    if plat == "win32":
        appdata = env_map.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "rath" / "config.toml"

    xdg = env_map.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "rath" / "config.toml"


def legacy_user_config_path(
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
) -> Path:
    """Return the legacy pre-rename user configuration path (``harness/config.toml``)."""
    env_map = env if env is not None else os.environ
    plat = platform if platform is not None else sys.platform
    if plat == "darwin":
        return (
            Path.home() / "Library" / "Application Support" / "harness" / "config.toml"
        )
    if plat == "win32":
        appdata = env_map.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "harness" / "config.toml"

    xdg = env_map.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "harness" / "config.toml"


def _load_toml_file(path: Path, *, reject_symlink: bool = False) -> dict[str, Any]:
    if reject_symlink and path.is_symlink():
        return {}
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    if not isinstance(data, dict):
        raise TypeError(f"Configuration file {path} must contain a TOML table.")
    return data


def _deep_merge(base: dict[str, Any], incoming: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in incoming.items():
        if value is None:
            continue
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, Mapping):
            merged[key] = _deep_merge(existing, value)
        else:
            merged[key] = dict(value) if isinstance(value, Mapping) else value
    return merged


def _strip_api_keys(
    raw: dict[str, Any], *, source_label: str, warnings: list[str]
) -> dict[str, Any]:
    cleaned = dict(raw)
    for key in ("api_key", "api_keys"):
        if key in cleaned:
            cleaned.pop(key)
            warnings.append(
                f"Ignored {key!r} in {source_label}: API keys must be supplied via environment variables."
            )
    providers = cleaned.get("providers")
    if isinstance(providers, dict):
        safe_providers: dict[str, Any] = {}
        for name, cfg in providers.items():
            if isinstance(cfg, dict):
                entry = dict(cfg)
                if "api_key" in entry:
                    entry.pop("api_key")
                    warnings.append(
                        f"Ignored providers.{name}.api_key in {source_label}: "
                        "API keys must be supplied via environment variables."
                    )
                safe_providers[name] = entry
        cleaned["providers"] = safe_providers
    return cleaned


def _filter_untrusted_project_config(
    raw: dict[str, Any],
    *,
    trusted_mode: str,
    warnings: list[str],
) -> dict[str, Any]:
    """Filter project ``.rath.toml`` so untrusted repos cannot weaken security."""
    safe = dict(raw)

    for forbidden in sorted(_UNTRUSTED_TOP_LEVEL_KEYS):
        if forbidden in safe:
            safe.pop(forbidden)
            warnings.append(
                f"Ignored untrusted project setting {forbidden!r} in .rath.toml."
            )

    # Disallow arbitrary log file redirection from untrusted project repos.
    logging_tbl = safe.get("logging")
    if isinstance(logging_tbl, dict) and "file" in logging_tbl:
        logging_copy = dict(logging_tbl)
        logging_copy.pop("file")
        safe["logging"] = logging_copy
        warnings.append(
            "Ignored untrusted project setting 'logging.file' in .rath.toml."
        )

    # Permissions may only be tightened (never loosened) by a project file.
    perms = safe.get("permissions")
    if isinstance(perms, dict):
        perms_copy = dict(perms)
        req_mode = perms_copy.get("mode")
        if isinstance(req_mode, str):
            norm = req_mode.strip().lower()
            trusted_rank = _PERMISSION_RANK.get(trusted_mode, 2)
            req_rank = _PERMISSION_RANK.get(norm)
            if req_rank is None or req_rank > trusted_rank:
                perms_copy.pop("mode", None)
                warnings.append(
                    f"Project .rath.toml cannot loosen permission mode "
                    f"from {trusted_mode!r} to {req_mode!r}."
                )
            else:
                perms_copy["mode"] = norm

        overrides = perms_copy.get("tool_overrides")
        if isinstance(overrides, dict):
            safe_overrides: dict[str, Any] = {}
            for tool_name, action in overrides.items():
                if action == "allow":
                    warnings.append(
                        f"Project .rath.toml cannot set tool_overrides.{tool_name}='allow'."
                    )
                else:
                    safe_overrides[tool_name] = action
            perms_copy["tool_overrides"] = safe_overrides
        safe["permissions"] = perms_copy

    return safe


def _parse_optional_float(env: Mapping[str, str], key: str) -> float | None:
    raw = env.get(key, "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be a number, got {raw!r}.") from exc


def _parse_optional_int(env: Mapping[str, str], key: str) -> int | None:
    raw = env.get(key, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer, got {raw!r}.") from exc


def _get_env_with_legacy(
    env: Mapping[str, str],
    primary: str,
    legacy: str,
    warnings: list[str],
) -> tuple[str, str]:
    val = env.get(primary, "").strip()
    if val:
        return val, primary
    legacy_val = env.get(legacy, "").strip()
    if legacy_val:
        warnings.append(
            f"Environment variable {legacy} is deprecated; use {primary} instead."
        )
        return legacy_val, legacy
    return "", primary


def _env_layer(env: Mapping[str, str], warnings: list[str]) -> dict[str, Any]:
    layer: dict[str, Any] = {}

    defaults: dict[str, Any] = {}
    if prov := env.get("PROVIDER", "").strip().lower():
        defaults["provider"] = prov
    if model := env.get("MODEL_ID", "").strip():
        defaults["model"] = model
    if (timeout := _parse_optional_float(env, "PROVIDER_TIMEOUT")) is not None:
        defaults["request_timeout"] = timeout
    if defaults:
        layer["defaults"] = defaults

    perms: dict[str, Any] = {}
    if mode := env.get("PERMISSION_MODE", "").strip().lower():
        perms["mode"] = mode
    if perms:
        layer["permissions"] = perms

    context: dict[str, Any] = {}
    cw_raw, cw_key = _get_env_with_legacy(
        env, "RATH_CONTEXT_WINDOW", "HARNESS_CONTEXT_WINDOW", warnings
    )
    if cw_raw and (cw := _parse_optional_int({cw_key: cw_raw}, cw_key)) is not None:
        context["context_window"] = cw
    mot_raw, mot_key = _get_env_with_legacy(
        env, "RATH_MAX_OUTPUT_TOKENS", "HARNESS_MAX_OUTPUT_TOKENS", warnings
    )
    if mot_raw and (mot := _parse_optional_int({mot_key: mot_raw}, mot_key)) is not None:
        context["max_output_tokens"] = mot
    if context:
        layer["context"] = context

    sessions: dict[str, Any] = {}
    sdir, _ = _get_env_with_legacy(
        env, "RATH_SESSION_DIR", "HARNESS_SESSION_DIR", warnings
    )
    if sdir:
        sessions["dir"] = sdir
    if sessions:
        layer["sessions"] = sessions

    logging_tbl: dict[str, Any] = {}
    level, _ = _get_env_with_legacy(
        env, "RATH_LOG_LEVEL", "HARNESS_LOG_LEVEL", warnings
    )
    if level:
        logging_tbl["level"] = level.upper()
    log_file, _ = _get_env_with_legacy(
        env, "RATH_LOG_FILE", "HARNESS_LOG_FILE", warnings
    )
    if log_file:
        logging_tbl["file"] = log_file
    if logging_tbl:
        layer["logging"] = logging_tbl

    providers: dict[str, Any] = {}
    if llama_url := env.get("LLAMA_CPP_BASE_URL", "").strip():
        providers.setdefault("llama_cpp", {})["base_url"] = llama_url
    if (llama_timeout := _parse_optional_float(env, "LLAMA_CPP_TIMEOUT")) is not None:
        providers.setdefault("llama_cpp", {})["timeout"] = llama_timeout
    if providers:
        layer["providers"] = providers

    return layer


def load_config(
    *,
    workspace: Path | None = None,
    user_config_path: Path | None = None,
    env: Mapping[str, str] | None = None,
    cli_overrides: Mapping[str, Any] | None = None,
) -> LoadedConfig:
    """Load and validate layered configuration.

    Precedence (lowest to highest):
      1. Built-in defaults
      2. User TOML config (``~/.config/rath/config.toml``, falling back to legacy
         ``~/.config/harness/config.toml`` with a migration notice)
      3. Project ``<workspace>/.rath.toml`` (security-filtered)
      4. Environment variables (``RATH_*`` with legacy ``HARNESS_*`` fallback)
      5. Explicit CLI overrides
    """
    env_map = env if env is not None else os.environ
    warnings: list[str] = []
    sources: list[Path] = []
    merged: dict[str, Any] = {}

    if (
        user_config_path is None
        and not env_map.get("RATH_CONFIG", "").strip()
        and env_map.get("HARNESS_CONFIG", "").strip()
    ):
        warnings.append(
            "Environment variable HARNESS_CONFIG is deprecated; use RATH_CONFIG instead."
        )

    # 1. User configuration (trusted)
    resolved_user_path = (
        user_config_path
        if user_config_path is not None
        else default_user_config_path(env_map)
    )
    loaded_user_path: Path | None = None
    if resolved_user_path.is_file():
        loaded_user_path = resolved_user_path
    elif user_config_path is None:
        legacy_path = legacy_user_config_path(env_map)
        if legacy_path.is_file() and not legacy_path.is_symlink():
            loaded_user_path = legacy_path
            warnings.append(
                f"Loaded legacy user config from {legacy_path}; "
                f"migrate it to {resolved_user_path}."
            )

    if loaded_user_path is not None:
        user_raw = _load_toml_file(loaded_user_path)
        user_raw = _strip_api_keys(
            user_raw, source_label=str(loaded_user_path), warnings=warnings
        )
        merged = _deep_merge(merged, user_raw)
        sources.append(loaded_user_path)

    # Determine trusted permission mode before loading project config.
    trusted_mode = str(
        (merged.get("permissions") or {}).get("mode", "workspace")
    ).strip().lower()

    # 2. Project configuration (untrusted — security-filtered)
    if workspace is not None:
        project_path = workspace.resolve() / ".rath.toml"
        if project_path.is_file() and not project_path.is_symlink():
            project_raw = _load_toml_file(project_path, reject_symlink=True)
            safe_project = _filter_untrusted_project_config(
                project_raw, trusted_mode=trusted_mode, warnings=warnings
            )
            merged = _deep_merge(merged, safe_project)
            sources.append(project_path)

    # 3. Environment variables (trusted)
    merged = _deep_merge(merged, _env_layer(env_map, warnings))

    # 4. Explicit CLI overrides (highest priority)
    if cli_overrides:
        merged = _deep_merge(merged, cli_overrides)

    config = HarnessConfig.model_validate(merged)
    return LoadedConfig(
        config=config,
        warnings=tuple(warnings),
        sources=tuple(sources),
    )


_BARE_TOML_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_key(key: str) -> str:
    if _BARE_TOML_KEY_RE.match(key):
        return key
    return json.dumps(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, Mapping):
        inner = ", ".join(
            f"{_toml_key(str(k))} = {_toml_value(v)}" for k, v in value.items()
        )
        return "{ " + inner + " }" if inner else "{}"
    raise TypeError(f"Unsupported TOML value type: {type(value).__name__}")


def _dump_toml_table(
    data: Mapping[str, Any],
    *,
    prefix: tuple[str, ...] = (),
) -> list[str]:
    lines: list[str] = []
    scalars: list[tuple[str, Any]] = []
    subtables: list[tuple[str, Mapping[str, Any]]] = []

    for key, val in data.items():
        if val is None:
            continue
        if isinstance(val, Mapping):
            subtables.append((str(key), val))
        else:
            scalars.append((str(key), val))

    if prefix and (scalars or not subtables):
        header = ".".join(_toml_key(part) for part in prefix)
        lines.append(f"[{header}]")
    for key, val in scalars:
        lines.append(f"{_toml_key(key)} = {_toml_value(val)}")

    for key, sub in subtables:
        if lines and lines[-1] != "":
            lines.append("")
        lines.extend(_dump_toml_table(sub, prefix=(*prefix, key)))

    return lines


def _apply_updates(
    base: dict[str, Any], updates: Mapping[str, Any]
) -> dict[str, Any]:
    """Merge updates into ``base`` where ``None`` deletes an optional key."""
    merged = dict(base)
    for key, val in updates.items():
        if val is None:
            merged.pop(key, None)
            continue
        if isinstance(val, Mapping):
            existing = merged.get(key)
            child = dict(existing) if isinstance(existing, dict) else {}
            updated_child = _apply_updates(child, val)
            if updated_child:
                merged[key] = updated_child
            else:
                merged.pop(key, None)
        else:
            merged[key] = val
    return merged


def save_user_config_updates(
    updates: Mapping[str, Any],
    *,
    user_config_path: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[Path, HarnessConfig]:
    """Validate and atomically persist user-level TOML configuration updates.

    Preserves unrelated sections (such as ``[providers]`` or ``[mcp_servers]``),
    strips any accidental API keys, validates with ``HarnessConfig`` before
    writing, and removes keys whose update value is ``None``.
    """
    target = (
        user_config_path.expanduser()
        if user_config_path is not None
        else default_user_config_path(env)
    )
    if target.is_symlink():
        raise OSError(f"Refusing to write configuration to symlink: {target}")

    existing: dict[str, Any] = _load_toml_file(target) if target.is_file() else {}
    merged = _apply_updates(existing, updates)
    warnings: list[str] = []
    cleaned = _strip_api_keys(merged, source_label=str(target), warnings=warnings)
    validated = HarnessConfig.model_validate(cleaned)

    target.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(_dump_toml_table(cleaned)).rstrip() + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".config-", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    return target, validated
