"""OpenCode Zen: paid/free provider factories, shaping, proxy, Bun sidecar."""

from rath_cli.provider.zen.providers import (
    default_opencode_version,
    new_opencode_session_id,
    opencode_free_headers,
    opencode_zen_free_provider,
    opencode_zen_provider,
)

__all__ = [
    "default_opencode_version",
    "new_opencode_session_id",
    "opencode_free_headers",
    "opencode_zen_free_provider",
    "opencode_zen_provider",
]
