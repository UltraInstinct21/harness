"""Dynamic model context-window discovery via provider APIs, models.dev, and error learning."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

MODELS_DEV_API_URL = "https://models.dev/api.json"
DEFAULT_CATALOG_TTL_SECONDS = 86_400.0  # 24 hours

_PROVIDER_CATALOG_KEYS: dict[str, tuple[str, ...]] = {
    "openai": ("openai",),
    "anthropic": ("anthropic",),
    "openrouter": ("openrouter",),
    "opencode_zen": ("opencode", "openrouter"),
    "opencode_zen_free": ("opencode", "openrouter"),
}

_POSITIVE_INT_LIMIT_RE = re.compile(
    r"(?:"
    r"available context size\s*\(\s*([\d,]+)\s*tokens?\s*\)"
    r"|maximum context (?:length|window)(?:\s+is|\s+of)?\s+([\d,]+)"
    r"|context (?:window|length|limit)(?:\s+is|\s+of|:)?\s+([\d,]+)"
    r"|>\s*([\d,]+)\s*(?:tokens?\s*)?(?:maximum|max|limit)"
    r"|limit(?:\s+is|\s+of|:)?\s+([\d,]+)\s*tokens?"
    r")",
    re.IGNORECASE,
)


def _positive_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def default_catalog_cache_path(env: Mapping[str, str] | None = None) -> Path:
    """Return the local cache path for the compact models.dev context index."""
    env_map = env if env is not None else os.environ
    xdg = env_map.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "rath" / "models_dev_context.json"


def parse_context_window_from_error(message: str) -> int | None:
    """Extract a server-reported context limit (in tokens) from a ContextLengthError string."""
    if not message:
        return None
    for match in _POSITIVE_INT_LIMIT_RE.finditer(message):
        for group in match.groups():
            if not group:
                continue
            try:
                value = int(group.replace(",", ""))
            except ValueError:
                continue
            if value >= 128:
                return value
    return None


def _has_zero_text_cost(entry: Mapping[str, Any]) -> bool:
    """Check the input and output prices in OpenCode's catalog entry."""
    cost = entry.get("cost")
    text_cost = cost.get("text") if isinstance(cost, dict) else None
    if not isinstance(text_cost, dict):
        return False
    for direction in ("input", "output"):
        rate = text_cost.get(direction)
        price = rate.get("price") if isinstance(rate, dict) else None
        if isinstance(price, bool) or price != 0:
            return False
    return True


def extract_model_ids(payload: Any, *, zen_free_only: bool = False) -> tuple[str, ...]:
    """Read chat model IDs, optionally requiring explicit zero pricing from Zen."""
    entries = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise TypeError("Expected a model catalog with a data array")
    ids: dict[str, None] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        model_id = entry.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        if entry.get("type") in (
            "embedding",
            "image",
            "video",
            "speech",
            "transcription",
            "decision",
        ):
            continue
        architecture = entry.get("architecture")
        if isinstance(architecture, dict):
            output = architecture.get("output_modalities")
            if isinstance(output, list) and output and "text" not in output:
                continue
        if zen_free_only and not _has_zero_text_cost(entry):
            continue
        ids[model_id.strip()] = None
    return tuple(ids)


def extract_context_window_from_models_payload(
    payload: Any,
    model: str | None = None,
) -> int | None:
    """Extract context window for ``model`` from an OpenAI-compatible ``GET /models`` payload.

    Supports OpenRouter (``context_length``, ``top_provider.context_length``),
    vLLM / SGLang (``max_model_len``), OpenCode (``limit.context``), and generic
    ``context_window`` / ``input_token_limit`` / ``max_context_length`` fields.
    """
    if not isinstance(payload, dict):
        return None
    entries = payload.get("data")
    if not isinstance(entries, list):
        return None

    ordered = entries
    if model:
        target = model.strip().lower()
        target_slug = target.rsplit("/", 1)[-1]
        exact = [
            entry
            for entry in entries
            if isinstance(entry, dict)
            and (
                str(entry.get("id", "")).strip().lower() == target
                or str(entry.get("canonical_slug", "")).strip().lower() == target
                or target
                in [str(a).strip().lower() for a in (entry.get("aliases") or [])]
            )
        ]
        if exact:
            ordered = exact
        else:
            has_vendor = "/" in target
            slug_matches = [
                entry
                for entry in entries
                if isinstance(entry, dict)
                and (
                    (
                        not has_vendor
                        and str(entry.get("id", ""))
                        .strip()
                        .lower()
                        .rsplit("/", 1)[-1]
                        == target_slug
                    )
                    or (
                        has_vendor
                        and str(entry.get("id", "")).strip().lower() == target_slug
                    )
                )
            ]
            if not slug_matches:
                return None
            ordered = slug_matches

    for entry in ordered:
        if not isinstance(entry, dict):
            continue
        for key in (
            "context_length",
            "max_model_len",
            "context_window",
            "max_context_length",
            "input_token_limit",
        ):
            val = _positive_int(entry.get(key))
            if val is not None:
                return val

        limit = entry.get("limit")
        if isinstance(limit, dict):
            val = _positive_int(limit.get("context"))
            if val is not None:
                return val

        top_provider = entry.get("top_provider")
        if isinstance(top_provider, dict):
            val = _positive_int(top_provider.get("context_length"))
            if val is not None:
                return val

    return None


def extract_models_dev_index(raw_payload: Any) -> dict[str, dict[str, int]]:
    """Compact the full ``models.dev/api.json`` payload to ``{provider: {model_id: context}}``."""
    if not isinstance(raw_payload, dict):
        return {}
    index: dict[str, dict[str, int]] = {}
    for provider_id, provider_entry in raw_payload.items():
        if not isinstance(provider_id, str) or not isinstance(provider_entry, dict):
            continue
        models = provider_entry.get("models")
        if not isinstance(models, dict):
            continue
        bucket: dict[str, int] = {}
        for model_key, model_entry in models.items():
            if not isinstance(model_key, str) or not isinstance(model_entry, dict):
                continue
            limit = model_entry.get("limit")
            if not isinstance(limit, dict):
                continue
            ctx = _positive_int(limit.get("context"))
            if ctx is not None:
                bucket[model_key.strip().lower()] = ctx
                mid = model_entry.get("id")
                if isinstance(mid, str) and mid.strip():
                    bucket[mid.strip().lower()] = ctx
        if bucket:
            index[provider_id.strip().lower()] = bucket
    return index


def lookup_in_models_dev_index(
    index: Mapping[str, Mapping[str, int]],
    provider_name: str,
    model_id: str,
) -> int | None:
    """Resolve ``model_id``'s context window from a compact models.dev index."""
    if not index or not model_id.strip():
        return None
    norm_model = model_id.strip().lower()
    slug = norm_model.rsplit("/", 1)[-1]
    candidates = _PROVIDER_CATALOG_KEYS.get(
        provider_name.strip().lower(),
        (provider_name.strip().lower(),),
    )

    # 1. Provider-specific exact match, then slug match
    for prov_key in candidates:
        bucket = index.get(prov_key)
        if not bucket:
            continue
        if norm_model in bucket:
            return bucket[norm_model]
        if slug in bucket:
            return bucket[slug]

    # 2. Cross-provider exact match (handles e.g. OpenRouter "anthropic/claude-..." or custom gateways)
    for bucket in index.values():
        if norm_model in bucket:
            return bucket[norm_model]
    for bucket in index.values():
        if slug in bucket:
            return bucket[slug]
    return None


def _read_cached_index(path: Path) -> tuple[float, dict[str, dict[str, int]]] | None:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    fetched_at = raw.get("fetched_at")
    providers = raw.get("providers")
    if not isinstance(fetched_at, (int, float)) or not isinstance(providers, dict):
        return None
    return float(fetched_at), providers


def _write_cached_index(path: Path, index: dict[str, dict[str, int]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"fetched_at": time.time(), "providers": index},
            separators=(",", ":"),
        )
        fd, tmp_name = tempfile.mkstemp(
            prefix=".models_dev-", suffix=".tmp", dir=str(path.parent)
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_path, path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
    except OSError:
        pass


async def fetch_models_dev_context_window(
    provider_name: str,
    model_id: str,
    *,
    cache_path: Path | None = None,
    ttl_seconds: float = DEFAULT_CATALOG_TTL_SECONDS,
    timeout: float = 5.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int | None:
    """Look up ``model_id`` in the locally cached ``models.dev/api.json`` catalog.

    Refreshes the compact cache at most once per ``ttl_seconds`` and silently
    falls back to any stale cache or ``None`` when offline. Set
    ``RATH_DISABLE_MODELS_DEV=1`` to disable network refreshes.
    """
    target_path = cache_path if cache_path is not None else default_catalog_cache_path()
    cached = _read_cached_index(target_path)
    now = time.time()
    if cached is not None:
        fetched_at, index = cached
        if (now - fetched_at) < ttl_seconds:
            return lookup_in_models_dev_index(index, provider_name, model_id)

    disabled = os.environ.get("RATH_DISABLE_MODELS_DEV", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    if not disabled or transport is not None:
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                transport=transport,
                headers={"User-Agent": "rath-cli"},
            ) as client:
                response = await client.get(MODELS_DEV_API_URL)
                if response.status_code == 200:
                    index = extract_models_dev_index(response.json())
                    if index:
                        _write_cached_index(target_path, index)
                        return lookup_in_models_dev_index(
                            index, provider_name, model_id
                        )
        except (httpx.HTTPError, ValueError, OSError):
            pass

    if cached is not None:
        return lookup_in_models_dev_index(cached[1], provider_name, model_id)
    return None
