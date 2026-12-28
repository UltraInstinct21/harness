"""Secure user-level API key store (0600 auth.json) with env-var precedence."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from rath_cli.config import default_user_config_path, legacy_user_config_path

PROVIDER_API_KEY_ENV: dict[str, str] = {
    "openrouter": "OPENROUTER_API_KEY",
    "llama_cpp": "LLAMA_CPP_API_KEY",
    "opencode_zen": "OPENCODE_ZEN_API_KEY",
    "opencode_zen_free": "OPENCODE_ZEN_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}

KEYLESS_PROVIDERS: frozenset[str] = frozenset({"llama_cpp", "opencode_zen_free"})


def default_auth_path(
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
) -> Path:
    """Return the platform-appropriate user credential file path (``auth.json``)."""
    env_map = env if env is not None else os.environ
    explicit = (
        env_map.get("RATH_AUTH_FILE", "").strip()
        or env_map.get("HARNESS_AUTH_FILE", "").strip()
    )
    if explicit:
        return Path(explicit).expanduser()
    return default_user_config_path(env_map, platform=platform).parent / "auth.json"


def legacy_auth_path(
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
) -> Path:
    """Return the legacy pre-rename credential file path (``harness/auth.json``)."""
    return legacy_user_config_path(env, platform=platform).parent / "auth.json"


def mask_secret(secret: str) -> str:
    """Render a short non-sensitive preview of an API key for UI display."""
    cleaned = secret.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 10:
        return "••••"
    return f"{cleaned[:4]}…{cleaned[-4:]}"


class AuthStore:
    """Manages per-provider API keys in a user-private ``0o600`` JSON file."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        fallback_path: Path | None = None,
    ) -> None:
        self._path = (path if path is not None else default_auth_path()).expanduser()
        self._fallback_path = (
            fallback_path.expanduser()
            if fallback_path is not None
            else (legacy_auth_path() if path is None else None)
        )

    @property
    def path(self) -> Path:
        return self._path

    @staticmethod
    def _read_file(target: Path) -> dict[str, str]:
        if target.is_symlink() or not target.is_file():
            return {}
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        creds = raw.get("providers", raw)
        if not isinstance(creds, dict):
            return {}
        result: dict[str, str] = {}
        for key, val in creds.items():
            if isinstance(key, str) and isinstance(val, str) and val.strip():
                result[key.strip().lower()] = val.strip()
        return result

    def load(self) -> dict[str, str]:
        """Load stored ``{provider: api_key}`` entries, falling back to legacy auth.json."""
        if self._path.is_symlink():
            return {}
        if self._path.is_file():
            return self._read_file(self._path)
        if self._fallback_path is not None and self._fallback_path != self._path:
            return self._read_file(self._fallback_path)
        return {}

    def get(self, provider: str) -> str | None:
        return self.load().get(provider.strip().lower())

    def configured_providers(self) -> frozenset[str]:
        return frozenset(self.load().keys())

    def all_secrets(self) -> tuple[str, ...]:
        return tuple(self.load().values())

    def _write_atomic(self, providers: dict[str, str]) -> None:
        if self._path.is_symlink():
            raise OSError(f"Refusing to write credentials to symlink: {self._path}")
        parent = self._path.parent
        parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass

        payload = json.dumps(
            {"version": 1, "providers": dict(sorted(providers.items()))},
            indent=2,
        ) + "\n"

        fd, tmp_name = tempfile.mkstemp(prefix=".auth-", suffix=".tmp", dir=str(parent))
        tmp_path = Path(tmp_name)
        try:
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self._path)
            try:
                os.chmod(self._path, 0o600)
            except OSError:
                pass
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

    def set(self, provider: str, api_key: str) -> None:
        """Validate and atomically store ``api_key`` for ``provider`` with ``0o600`` mode."""
        norm_provider = provider.strip().lower()
        cleaned_key = api_key.strip()
        if not norm_provider:
            raise ValueError("Provider name must not be empty.")
        if not cleaned_key:
            raise ValueError("API key must not be empty.")
        if any(ch in cleaned_key for ch in ("\n", "\r", "\x00")):
            raise ValueError("API key must not contain control characters.")
        current = self.load()
        current[norm_provider] = cleaned_key
        self._write_atomic(current)

    def delete(self, provider: str) -> bool:
        """Remove a stored API key for ``provider`` if present."""
        norm_provider = provider.strip().lower()
        current = self.load()
        if norm_provider not in current:
            return False
        current.pop(norm_provider)
        self._write_atomic(current)
        return True


def resolve_api_key(
    provider: str,
    *,
    env: Mapping[str, str] | None = None,
    auth_store: AuthStore | None = None,
) -> tuple[str, str]:
    """Resolve ``(api_key, source)`` with precedence ``env > auth_store``.

    ``source`` is ``"env"``, ``"saved"``, or ``""``.
    """
    env_map = env if env is not None else os.environ
    norm = provider.strip().lower()

    if norm == "opencode_zen_free":
        session_tok = env_map.get("OPENCODE_ZEN_SESSION_TOKEN", "").strip()
        if session_tok:
            return session_tok, "env"

    env_var = PROVIDER_API_KEY_ENV.get(norm)
    if env_var:
        from_env = env_map.get(env_var, "").strip()
        if from_env:
            return from_env, "env"

    if auth_store is not None:
        from_store = auth_store.get(norm)
        if from_store:
            return from_store, "saved"

    return "", ""


def is_posix_private(path: Path) -> bool:
    """Return True if ``path`` exists with no group/other permissions on POSIX."""
    if sys.platform == "win32" or not path.exists():
        return True
    mode = os.stat(path).st_mode & 0o777
    return (mode & 0o077) == 0
