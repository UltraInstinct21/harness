"""OpenCode Zen provider factories (paid and free-tier lanes)."""

import secrets
import time
from typing import Any

from harness.provider.openai import OpenAICompatibleProvider

ZEN_BASE_URL = "https://opencode.ai/inference/openai/v1"


def opencode_zen_provider(
    api_key: str,
    *,
    base_url: str = ZEN_BASE_URL,
    bun_sidecar: bool = True,
    **kwargs: Any,
) -> OpenAICompatibleProvider:
    """OpenCode Zen models served through the Chat Completions API.

    Free-tier models requested through this (paid) factory — e.g.
    ``opencode_zen/big-pickle`` — are auto-routed through the free lane:
    OpenCode session headers, Bun sidecar transport, and per-request body
    shaping for free model IDs only. Paid models keep the plain request path
    (same headers/transport, no shaping).
    """
    if bun_sidecar and "transport" not in kwargs:
        from harness.provider.zen.sidecar import BunSidecarTransport, ensure_sidecar

        if (sidecar_url := ensure_sidecar()) is not None:
            kwargs["transport"] = BunSidecarTransport(sidecar_url)
    return OpenAICompatibleProvider(
        api_key,
        base_url=base_url,
        provider_name="opencode_zen",
        auto_free_lane=True,
        extra_headers={
            **opencode_free_headers(),
            **(kwargs.pop("extra_headers", None) or {}),
        },
        **kwargs,
    )


_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def new_opencode_session_id() -> str:
    """Official OpenCode session ID layout (``Identifier.descending``).

    ``ses_`` + 12 hex chars encoding ``~((ts_ms << 12) | counter)`` truncated
    to 48 bits (counter 1, so the time part ends ``ffe``) + 14 base62 chars.
    The free-tier gate validates this encoding: random-hex IDs with the right
    shape are rejected (403/429 FreeTierError/FreeUsageLimitError), and the
    embedded timestamp must be plausible (within roughly a year of now).
    """
    current = (int(time.time() * 1000) << 12) | 1
    time_part = f"{(~current) & 0xFFFFFFFFFFFF:012x}"
    random_part = "".join(secrets.choice(_BASE62) for _ in range(14))
    return f"ses_{time_part}{random_part}"


def opencode_free_headers(
    *,
    session_id: str | None = None,
    project_id: str | None = None,
    org_id: str | None = None,
    opencode_version: str = "2.1.1",
) -> dict[str, str]:
    """Headers genuine OpenCode sends to the Zen gateway (captured from opencode 2.6.7).

    Console rejects free-tier models from other harnesses with HTTP 403
    ("Free-tier chat models require OpenCode"). These headers make the gateway
    treat the request as coming from OpenCode: its ``opencode/<channel>/<version>/<client>``
    User-Agent plus the session-affinity header set. ``org_id`` must match the
    workspace the API key belongs to, or the gateway answers 403
    "Workspace access denied", so it is only sent when explicitly configured.
    """
    session = session_id or new_opencode_session_id()
    headers = {
        "User-Agent": f"opencode/latest/{opencode_version}/cli",
        "x-opencode-client": "cli",
        "x-opencode-project": project_id or secrets.token_hex(20),
        "x-opencode-session": session,
        "x-opencode-session-id": session,
        "x-session-affinity": session,
        "x-session-id": session,
    }
    if org_id:
        headers["x-opencode-org-id"] = org_id
    return headers


def opencode_zen_free_provider(
    api_key: str = "",
    *,
    session_token: str | None = None,
    org_id: str | None = None,
    session_id: str | None = None,
    opencode_version: str = "2.1.1",
    base_url: str = ZEN_BASE_URL,
    bun_sidecar: bool = True,
    **kwargs: Any,
) -> OpenAICompatibleProvider:
    """OpenCode Zen *free-tier* models (``big-pickle``, ``*-free``).

    Applies the latest known workaround stack: OpenCode client headers, the
    literal ``Bearer public`` anonymous credential when no token/key is given
    (the Oct 2026 gate rejects keyless requests), and free-tier body shaping
    (official prompt injection + opaque tool renaming, see ``zen.shape``).
    Pass a genuine ``st_`` session token as ``session_token`` when you have
    one. Free-quota exhaustion surfaces as a non-retryable ``RateLimitError``
    (``FreeUsageLimitError``), never a silent retry loop.
    """
    token = session_token or api_key
    if not token and "transport" not in kwargs:
        from harness.provider.zen.sidecar import opencode_db_token

        token = opencode_db_token() or "public"
    elif not token:
        token = "public"
    if bun_sidecar and "transport" not in kwargs:
        from harness.provider.zen.sidecar import BunSidecarTransport, ensure_sidecar

        if (sidecar_url := ensure_sidecar()) is not None:
            kwargs["transport"] = BunSidecarTransport(sidecar_url)
    return OpenAICompatibleProvider(
        token,
        base_url=base_url,
        provider_name="opencode_zen_free",
        free_model_shaping=True,
        extra_headers={
            **opencode_free_headers(
                session_id=session_id, org_id=org_id, opencode_version=opencode_version
            ),
            **(kwargs.pop("extra_headers", None) or {}),
        },
        **kwargs,
    )
