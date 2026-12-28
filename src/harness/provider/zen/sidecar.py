"""Bun-shaped transport for Zen free models via a tiny Go sidecar.

The Console gateway fingerprints requests and only serves free models to
traffic whose TLS ClientHello + HTTP/1.1 layout matches Bun (the runtime
OpenCode ships on). Python's OpenSSL stack cannot forge that hello, so this
module builds and launches the bundled Go sidecar (``bun_sidecar/main.go``,
uTLS Bun preset) and exposes an httpx transport that forwards through it.

The binary is cached under ``~/.cache/harness/zen-bun-sidecar/`` keyed by a
hash of the Go sources; rebuilds happen only when the sources change.
"""

import hashlib
import os
import shutil
import socket
import subprocess
import time
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from importlib.resources import files
from pathlib import Path

import httpx

_sidecar_url: str | None = None
_tried = False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _source_hash(src: Path) -> str:
    h = hashlib.sha256()
    for name in ("main.go", "go.mod"):
        h.update((src / name).read_bytes())
    return h.hexdigest()[:12]


def ensure_sidecar() -> str | None:
    """Build (once) and launch the Bun sidecar; return its base URL or None."""
    global _sidecar_url, _tried
    if _sidecar_url:
        return _sidecar_url
    if _tried:
        return None
    _tried = True
    go = shutil.which("go")
    if not go:
        return None
    try:
        src = Path(str(files("harness.provider.zen").joinpath("bun_sidecar")))
        cache = Path.home() / ".cache" / "harness" / "zen-bun-sidecar" / _source_hash(src)
        binary = cache / "zen-bun-sidecar"
        if not binary.exists():
            cache.mkdir(parents=True, exist_ok=True)
            for name in ("main.go", "go.mod", "go.sum"):
                data = src / name
                if data.exists():
                    shutil.copy(data, cache / name)
            env = {**os.environ, "GOFLAGS": "-mod=mod", "CGO_ENABLED": "0"}
            subprocess.run(
                [go, "build", "-trimpath", "-o", str(binary), "."],
                cwd=cache, env=env, check=True, capture_output=True, timeout=600,
            )
        port = _free_port()
        url = f"http://127.0.0.1:{port}"
        with open(cache / "sidecar.log", "ab") as log:
            subprocess.Popen(
                [str(binary), "-listen", f"127.0.0.1:{port}"],
                stdout=log, stderr=log, start_new_session=True,
            )
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with httpx.Client(timeout=2) as c:
                    if c.get(url + "/healthz").status_code == 200:
                        _sidecar_url = url
                        return url
            except httpx.HTTPError:
                time.sleep(0.2)
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def opencode_db_token(db_path: str | None = None) -> str | None:
    """Active OpenCode OAuth access token (``st_…``) from its local DB, if unexpired.

    Genuine OpenCode stores its Console OAuth credential (access + refresh +
    expiry) in ``~/.local/share/opencode/opencode.db``'s ``credential`` table
    and refreshes it in-process. Reading the current access token read-only
    lets this harness present the same account identity the CLI would.
    """
    import sqlite3

    path = db_path or str(Path.home() / ".local" / "share" / "opencode" / "opencode.db")
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        row = con.execute(
            "SELECT value FROM credential WHERE integration_id='opencode' AND active=1"
        ).fetchone()
        con.close()
    except sqlite3.Error:
        return None
    if not row:
        return None
    import json

    try:
        cred = json.loads(row[0])
    except ValueError:
        return None
    access = cred.get("access") or ""
    expires = cred.get("expires") or 0
    if access.startswith("st_") and expires > time.time() * 1000 + 60_000:
        return access
    return None


class _SidecarStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.AsyncByteStream) -> None:
        self._stream = stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._stream:
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


class BunSidecarTransport(httpx.AsyncBaseTransport):
    """httpx transport that forwards each request through the Bun sidecar."""

    def __init__(self, sidecar_url: str) -> None:
        self._sidecar_url = sidecar_url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(300.0))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in ("host", "accept-encoding")
        }
        headers["X-Zen-Target"] = str(request.url)
        headers["X-Zen-Method"] = request.method
        req = self._client.build_request(
            "POST", self._sidecar_url + "/forward", content=body, headers=headers
        )
        # Stream so SSE reaches the caller incrementally.
        stream = self._client.stream(req.method, req.url, content=body, headers=headers)
        response = await stream.__aenter__()
        return httpx.Response(
            status_code=response.status_code,
            headers=response.headers,
            stream=_SidecarStream(_StreamCloser(stream, response)),
            extensions={"http_version": b"HTTP/1.1"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()


class _StreamCloser(httpx.AsyncByteStream):
    def __init__(
        self,
        stream: AbstractAsyncContextManager[httpx.Response],
        response: httpx.Response,
    ) -> None:
        self._stream = stream
        self._response = response

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._response.aiter_bytes():
            yield chunk

    async def aclose(self) -> None:
        await self._stream.__aexit__(None, None, None)
