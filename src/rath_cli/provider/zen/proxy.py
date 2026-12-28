"""Standalone OpenAI-compatible proxy for OpenCode Zen free-tier models.

Any third-party harness (or plain OpenAI SDK client) can point its
``base_url`` at this proxy instead of ``https://opencode.ai/inference/openai/v1``.
The proxy forwards requests upstream with the header set genuine OpenCode
sends, which is what the Console gateway checks before serving free models
(otherwise it answers HTTP 403 "Free-tier chat models require OpenCode").

Run it with::

    rath-zen-proxy [--host 127.0.0.1] [--port 4141]

Optional environment:

- ``OPENCODE_ZEN_SESSION_TOKEN``: short-lived ``st_`` token minted by a genuine
  OpenCode sign-in; preferred over an API key when available.
- ``OPENCODE_ZEN_API_KEY``: Console API key sent as Bearer when no session
  token is configured. Free models also work keyless from genuine OpenCode.
- ``OPENCODE_ZEN_ORG_ID``: workspace id (``wrk_...``) sent as
  ``x-opencode-org-id``. Must match the key's workspace or the gateway
  answers 403 "Workspace access denied"; leave unset for keyless use.
"""

import argparse
import asyncio
import json
import os
import secrets
from collections.abc import AsyncIterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from rath_cli.provider.zen.providers import (
    new_opencode_session_id,
    opencode_free_headers,
)
from rath_cli.provider.zen.shape import restore_tool_names, shape_chat_body

DEFAULT_UPSTREAM = "https://opencode.ai/inference/openai/v1"


class ZenFreeProxy:
    """Forwards OpenAI-compatible requests to Zen with OpenCode client headers."""

    def __init__(
        self,
        *,
        api_key: str = "",
        session_token: str | None = None,
        org_id: str | None = None,
        upstream: str = DEFAULT_UPSTREAM,
        session_id: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        bun_sidecar: bool = True,
        timeout: float = 300.0,
    ) -> None:
        # Oct 2026 gate: keyless requests are rejected; the anonymous
        # credential for eligible free models is the literal token "public".
        # Prefer a genuine OpenCode session token from its local DB when no
        # explicit credential was configured.
        self._token = session_token or api_key
        if not self._token and transport is None:
            from rath_cli.provider.zen.sidecar import opencode_db_token

            self._token = opencode_db_token() or "public"
        elif not self._token:
            self._token = "public"
        if bun_sidecar and transport is None:
            from rath_cli.provider.zen.sidecar import (
                BunSidecarTransport,
                ensure_sidecar,
            )

            if (sidecar_url := ensure_sidecar()) is not None:
                transport = BunSidecarTransport(sidecar_url)
        self._headers = {
            **opencode_free_headers(
                session_id=session_id or new_opencode_session_id(),
                project_id=secrets.token_hex(20),
                org_id=org_id,
            ),
            **({"Authorization": f"Bearer {self._token}"} if self._token else {}),
        }
        self._client = httpx.AsyncClient(
            base_url=upstream, headers=self._headers, timeout=timeout, transport=transport
        )

    @property
    def headers(self) -> dict[str, str]:
        return dict(self._headers)

    async def forward(
        self, path: str, body: bytes
    ) -> tuple[int, dict[str, str], AsyncIterator[bytes]]:
        """Stream an upstream POST; returns (status, headers, byte iterator).

        Chat-completions bodies are free-tier shaped (official prompt/tools,
        opaque client-tool names); streamed tool-call names are restored to
        the client's originals line-buffered as SSE arrives.
        """
        rename_back: dict[str, str] = {}
        client_streaming = True
        try:
            parsed = json.loads(body)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            client_streaming = bool(parsed.get("stream", True))
            parsed, rename_back = shape_chat_body(parsed)
            body = json.dumps(parsed).encode()

        stream = self._client.stream(
            "POST",
            path,
            content=body,
            headers={"Content-Type": "application/json"},
        )
        response = await stream.__aenter__()
        headers = {
            k: v
            for k, v in response.headers.items()
            if k.lower() not in ("content-length", "transfer-encoding", "connection")
        }
        if not client_streaming and response.status_code < 400:
            headers["Content-Type"] = "application/json"

        async def _iter() -> AsyncIterator[bytes]:
            try:
                buffer = b""
                lines: list[bytes] = []
                async for chunk in response.aiter_bytes():
                    if not rename_back and client_streaming:
                        yield chunk
                        continue
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        line = _restore_line(line, rename_back)
                        if client_streaming:
                            yield line + b"\n"
                        else:
                            lines.append(line)
                if buffer:
                    line = _restore_line(buffer, rename_back)
                    if client_streaming:
                        yield line
                    else:
                        lines.append(line)
                if not client_streaming:
                    yield _aggregate(lines, response.status_code)
            finally:
                await stream.__aexit__(None, None, None)

        return response.status_code, headers, _iter()

    async def free_models(self) -> dict[str, Any]:
        """Upstream model list filtered to free (zero-price) chat models."""
        response = await self._client.get("/models")
        response.raise_for_status()
        data = response.json().get("data", [])
        free = [
            m
            for m in data
            if m.get("cost", {}).get("text", {}).get("input", {}).get("price") == 0
        ]
        return {"object": "list", "data": free or data}

    async def aclose(self) -> None:
        await self._client.aclose()


def _restore_line(line: bytes, rename_back: dict[str, str]) -> bytes:
    stripped = line.strip()
    if not stripped.startswith(b"data:") or stripped == b"data: [DONE]":
        return line
    try:
        payload = json.loads(stripped[5:])
    except ValueError:
        return line
    if not isinstance(payload, dict):
        return line
    restore_tool_names(payload, rename_back)
    prefix = line[: len(line) - len(line.lstrip())]
    return prefix + b"data: " + json.dumps(payload).encode()


def _aggregate(lines: list[bytes], status: int) -> bytes:
    """Fold an SSE stream into one non-streaming chat.completion JSON body."""
    content = ""
    reasoning = ""
    tool_calls: dict[int, dict[str, Any]] = {}
    finish_reason = "stop"
    usage: dict[str, Any] | None = None
    model = ""
    chunk_id = ""
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith(b"data:") or stripped == b"data: [DONE]":
            continue
        try:
            payload = json.loads(stripped[5:])
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        chunk_id = payload.get("id") or chunk_id
        model = payload.get("model") or model
        if isinstance(payload.get("usage"), dict):
            usage = payload["usage"]
        for choice in payload.get("choices") or []:
            delta = choice.get("delta") or {}
            if isinstance(delta.get("content"), str):
                content += delta["content"]
            if isinstance(delta.get("reasoning_content"), str):
                reasoning += delta["reasoning_content"]
            for tc in delta.get("tool_calls") or []:
                idx = int(tc.get("index", 0))
                entry = tool_calls.setdefault(
                    idx,
                    {"id": tc.get("id") or f"call_{idx}", "type": "function",
                     "function": {"name": "", "arguments": ""}},
                )
                fn = tc.get("function") or {}
                if fn.get("name"):
                    entry["function"]["name"] = fn["name"]
                if isinstance(fn.get("arguments"), str):
                    entry["function"]["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]
    message: dict[str, Any] = {"role": "assistant", "content": content or None}
    if reasoning:
        message["reasoning_content"] = reasoning
    if tool_calls:
        message["content"] = content or None
        message["tool_calls"] = [tool_calls[k] for k in sorted(tool_calls)]
    completion: dict[str, Any] = {
        "id": chunk_id or "chatcmpl-zen-proxy",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {"index": 0, "message": message, "finish_reason": finish_reason}
        ],
    }
    if usage is not None:
        completion["usage"] = usage
    return json.dumps(completion).encode()


def _make_handler(proxy: ZenFreeProxy) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path in ("/healthz", "/v1/healthz"):
                self._send(200, b'{"ok": true}', "application/json")
            elif self.path in ("/v1/models", "/models"):
                models = asyncio.run(proxy.free_models())
                self._send(200, json.dumps(models).encode(), "application/json")
            else:
                self._send(404, b'{"error": {"message": "not found"}}', "application/json")

        def do_POST(self) -> None:
            path = self.path
            if path not in ("/v1/chat/completions", "/chat/completions"):
                self._send(404, b'{"error": {"message": "not found"}}', "application/json")
                return
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length else b"{}"

            async def _run() -> None:
                status, headers, chunks = await proxy.forward("/chat/completions", body)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                async for chunk in chunks:
                    if chunk:
                        self.wfile.write(b"%X\r\n%s\r\n" % (len(chunk), chunk))
                        self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

            try:
                asyncio.run(_run())
            except (httpx.HTTPError, OSError, RuntimeError) as exc:  # upstream unreachable etc.
                self._send(
                    502,
                    json.dumps({"error": {"message": f"zen proxy upstream error: {exc}"}}).encode(),
                    "application/json",
                )

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenCode Zen free-model proxy")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4141)
    parser.add_argument("--upstream", default=DEFAULT_UPSTREAM)
    args = parser.parse_args()
    proxy = ZenFreeProxy(
        api_key=os.environ.get("OPENCODE_ZEN_API_KEY", "").strip(),
        session_token=os.environ.get("OPENCODE_ZEN_SESSION_TOKEN", "").strip() or None,
        org_id=os.environ.get("OPENCODE_ZEN_ORG_ID", "").strip() or None,
        upstream=args.upstream,
    )
    asyncio.run(_serve(proxy, args.host, args.port))


async def _serve(proxy: ZenFreeProxy, host: str, port: int) -> None:
    server = ThreadingHTTPServer((host, port), _make_handler(proxy))
    print(f"rath-zen-proxy listening on http://{host}:{server.server_address[1]}/v1")
    try:
        await asyncio.get_running_loop().run_in_executor(None, server.serve_forever)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        server.shutdown()
        server.server_close()
        await proxy.aclose()


if __name__ == "__main__":
    main()
