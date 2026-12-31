from typing import Any
from urllib.parse import urlparse

import httpx

from rath_cli.provider.openai import OpenAICompatibleProvider
from rath_cli.types import ModelMetadata

DEFAULT_LLAMA_CPP_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_LLAMA_CPP_TIMEOUT = 300.0

_NGROK_HOST_SUFFIXES = (
    ".ngrok-free.app",
    ".ngrok-free.dev",
    ".ngrok.io",
    ".ngrok.app",
)


def _is_ngrok_url(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").lower()
    return any(host.endswith(suffix) for suffix in _NGROK_HOST_SUFFIXES)


def _props_url(base_url: str) -> str:
    stripped = base_url.rstrip("/")
    stripped = stripped.removesuffix("/v1")
    return stripped + "/props"


def _extract_context_window(payload: Any) -> int | None:
    if not isinstance(payload, dict):
        return None
    settings = payload.get("default_generation_settings")
    if isinstance(settings, dict):
        n_ctx = settings.get("n_ctx")
        if isinstance(n_ctx, int) and not isinstance(n_ctx, bool) and n_ctx > 0:
            return n_ctx
    n_ctx = payload.get("n_ctx")
    if isinstance(n_ctx, int) and not isinstance(n_ctx, bool) and n_ctx > 0:
        return n_ctx
    return None


def _extract_context_window_from_models(
    payload: Any, model: str | None = None
) -> int | None:
    """Extract runtime ``--ctx-size`` / ``n_ctx`` from llama.cpp ``/v1/models``."""
    if not isinstance(payload, dict):
        return None
    entries = payload.get("data")
    if not isinstance(entries, list):
        return None

    ordered = entries
    if model:
        target = model.strip().lower()
        exact = [
            e
            for e in entries
            if isinstance(e, dict)
            and (
                str(e.get("id", "")).strip().lower() == target
                or target in [str(a).strip().lower() for a in (e.get("aliases") or [])]
            )
        ]
        if exact:
            ordered = exact

    for entry in ordered:
        if not isinstance(entry, dict):
            continue
        status = entry.get("status")
        if isinstance(status, dict):
            args = status.get("args")
            if isinstance(args, list):
                ctx_val: int | None = None
                parallel_val = 1
                for idx, arg in enumerate(args):
                    if arg in ("--ctx-size", "-c") and idx + 1 < len(args):
                        try:
                            val = int(args[idx + 1])
                        except (TypeError, ValueError):
                            continue
                        if val > 0:
                            ctx_val = val
                    elif arg in ("--parallel", "-np") and idx + 1 < len(args):
                        try:
                            p_val = int(args[idx + 1])
                        except (TypeError, ValueError):
                            continue
                        if p_val > 0:
                            parallel_val = p_val
                if ctx_val is not None:
                    return max(1, ctx_val // parallel_val)
            preset = status.get("preset")
            if isinstance(preset, str):
                ctx_val = None
                parallel_val = 1
                for line in preset.splitlines():
                    key, sep, raw_val = line.partition("=")
                    if not sep:
                        continue
                    norm_key = key.strip()
                    if norm_key in ("ctx-size", "n-ctx", "n_ctx"):
                        try:
                            val = int(raw_val.strip())
                        except ValueError:
                            continue
                        if val > 0:
                            ctx_val = val
                    elif norm_key in ("parallel", "n-parallel", "np"):
                        try:
                            p_val = int(raw_val.strip())
                        except ValueError:
                            continue
                        if p_val > 0:
                            parallel_val = p_val
                if ctx_val is not None:
                    return max(1, ctx_val // parallel_val)
        meta = entry.get("meta")
        if isinstance(meta, dict):
            n_ctx = meta.get("n_ctx_train")
            if isinstance(n_ctx, int) and not isinstance(n_ctx, bool) and n_ctx > 0:
                return n_ctx
    return None


class LlamaCppProvider(OpenAICompatibleProvider):
    """OpenAI-compatible provider for llama.cpp servers with live context probing."""

    def __init__(
        self,
        api_key: str = "",
        *,
        base_url: str = DEFAULT_LLAMA_CPP_BASE_URL,
        timeout: float | httpx.Timeout = DEFAULT_LLAMA_CPP_TIMEOUT,
        extra_headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> None:
        url = httpx.URL(base_url)
        if url.path in ("", "/"):
            base_url = str(url.copy_with(path="/v1"))
        headers = dict(extra_headers or {})
        if _is_ngrok_url(base_url):
            headers.setdefault("ngrok-skip-browser-warning", "1")
        super().__init__(
            api_key,
            base_url=base_url,
            provider_name="llama_cpp",
            timeout=timeout,
            extra_headers=headers or None,
            **kwargs,
        )
        self._server_base_url = base_url
        self._detected_context_window: int | None = None

    def metadata(self, model: str) -> ModelMetadata:
        return ModelMetadata(
            model=model,
            provider=self.name,
            context_window=self._detected_context_window,
        )

    async def probe_context_window(
        self, model: str | None = None, *, timeout: float = 5.0
    ) -> int | None:
        """Query llama-server's ``/props`` and ``/v1/models`` for live ``n_ctx``."""
        if self._detected_context_window is not None:
            return self._detected_context_window

        props_url = _props_url(self._server_base_url)
        props_params = {"model": model} if model else None
        try:
            response = await self._client.get(
                props_url,
                params=props_params,
                timeout=timeout,
            )
            if response.status_code == 200:
                n_ctx = _extract_context_window(response.json())
                if n_ctx is not None:
                    self._detected_context_window = n_ctx
                    return self._detected_context_window
        except (httpx.HTTPError, ValueError):
            pass

        try:
            models_response = await self._client.get("/models", timeout=timeout)
            if models_response.status_code == 200:
                n_ctx = _extract_context_window_from_models(
                    models_response.json(), model=model
                )
                if n_ctx is not None:
                    self._detected_context_window = n_ctx
                    return self._detected_context_window
        except (httpx.HTTPError, ValueError):
            pass

        return None


def llama_cpp_provider(
    api_key: str = "",
    *,
    base_url: str = DEFAULT_LLAMA_CPP_BASE_URL,
    timeout: float | httpx.Timeout = DEFAULT_LLAMA_CPP_TIMEOUT,
    **kwargs: Any,
) -> LlamaCppProvider:
    """Create an OpenAI-compatible provider for a local or tunneled llama.cpp server."""
    return LlamaCppProvider(
        api_key,
        base_url=base_url,
        timeout=timeout,
        **kwargs,
    )
