"""Extension trust model and explicit loader for Python extensions."""

from __future__ import annotations

import importlib
import inspect
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from rath_cli.config import HarnessConfig
from rath_cli.hooks import HookRegistry
from rath_cli.skills import SkillRegistry
from rath_cli.tools.registry import ToolRegistry

_logger = logging.getLogger("rath_cli.extensions")

ExtensionKind = Literal["data", "markdown", "python", "process"]
TrustLevel = Literal["untrusted", "trusted"]
CleanupCallback = Callable[[], Any | Awaitable[Any]]


class ExtensionTrustError(PermissionError):
    """Raised when an executable extension is loaded without explicit user trust."""


@dataclass(frozen=True, slots=True)
class ExtensionManifest:
    """Metadata describing a loaded or discovered extension and its trust tier."""

    name: str
    kind: ExtensionKind
    source: str
    trust: TrustLevel
    description: str = ""


@dataclass
class ExtensionContext:
    """Dependency-injected registration surface handed to trusted Python extensions."""

    tools: ToolRegistry
    hooks: HookRegistry
    skills: SkillRegistry
    config: HarnessConfig | None = None
    _cleanups: list[CleanupCallback] = field(default_factory=list, repr=False)

    def register_cleanup(self, callback: CleanupCallback) -> None:
        """Register a sync or async teardown callback invoked when the session closes."""
        self._cleanups.append(callback)


class ExtensionManager:
    """Loads explicitly trusted Python extensions and manages their lifecycle.

    Trust tiers:
    - ``data``: validated configuration tables (lowest risk).
    - ``markdown``: ``AGENTS.md`` and ``SKILL.md`` instructions (prompt-injection
      risk only; never weaken ``PermissionPolicy``).
    - ``python``: executable Python modules running with full process privileges
      (access to memory, filesystem, and env secrets). Requires ``trusted=True``
      and must never be auto-loaded from untrusted repository files.
    - ``process``: external processes (e.g. MCP servers) running with OS user
      privileges behind an IPC boundary. Requires explicit configuration and
      permission checks.
    """

    def __init__(self) -> None:
        self._loaded: list[ExtensionManifest] = []
        self._cleanups: list[CleanupCallback] = []

    def list_loaded(self) -> list[ExtensionManifest]:
        return list(self._loaded)

    def load_python_extension(
        self,
        spec: str,
        ctx: ExtensionContext,
        *,
        trusted: bool = False,
    ) -> ExtensionManifest:
        """Import and execute a trusted Python extension ``module[:register_fn]``."""
        cleaned = spec.strip()
        if not cleaned:
            raise ValueError("Extension spec must not be empty.")
        if not trusted:
            raise ExtensionTrustError(
                f"Refusing to load executable Python extension {cleaned!r} without explicit trust. "
                "Python extensions execute arbitrary code with full process privileges; "
                "enable them only in trusted user configuration or pass trusted=True."
            )

        module_name, sep, attr_name = cleaned.partition(":")
        entry_attr = attr_name.strip() if sep and attr_name.strip() else "register"
        module = importlib.import_module(module_name.strip())
        register_fn = getattr(module, entry_attr, None)
        if not callable(register_fn):
            raise TypeError(
                f"Extension {cleaned!r} does not define a callable {entry_attr!r}."
            )

        before_cleanups = len(ctx._cleanups)
        result = register_fn(ctx)
        if inspect.isawaitable(result):
            raise TypeError(
                f"Extension {cleaned!r} register function must be synchronous."
            )

        self._cleanups.extend(ctx._cleanups[before_cleanups:])
        manifest = ExtensionManifest(
            name=cleaned,
            kind="python",
            source=cleaned,
            trust="trusted",
            description=(inspect.getdoc(register_fn) or inspect.getdoc(module) or "").splitlines()[0]
            if (inspect.getdoc(register_fn) or inspect.getdoc(module))
            else "",
        )
        self._loaded.append(manifest)
        _logger.info(
            "Loaded trusted Python extension '%s'",
            cleaned,
            extra={"event": "extension_loaded"},
        )
        return manifest

    def load_enabled_extensions(
        self,
        specs: Sequence[str],
        ctx: ExtensionContext,
        *,
        trusted: bool = False,
    ) -> list[ExtensionManifest]:
        return [
            self.load_python_extension(spec, ctx, trusted=trusted) for spec in specs
        ]

    async def aclose(self) -> None:
        """Run registered extension cleanup callbacks in reverse registration order."""
        cleanups = list(reversed(self._cleanups))
        self._cleanups.clear()
        for callback in cleanups:
            try:
                result = callback()
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:  # noqa: BLE001 — isolate plugin teardown errors
                _logger.warning(
                    "Extension cleanup failed: %s",
                    exc,
                    extra={"event": "extension_cleanup_error"},
                )
