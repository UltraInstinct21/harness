"""HTTP/HTTPS web_fetch tool with SSRF protection, byte caps, and stdlib HTML conversion."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field

from harness.tools.base import DEFAULT_MAX_OUTPUT_CHARS, Tool, truncate_head_tail

_DEFAULT_MAX_FETCH_BYTES = 512 * 1024  # 512 KiB
_MAX_REDIRECTS = 5
_DEFAULT_USER_AGENT = "harness-web-fetch/0.1"

_ALLOWED_TEXT_TYPES = frozenset(
    {
        "application/json",
        "application/xml",
        "application/xhtml+xml",
        "application/javascript",
        "application/x-javascript",
        "application/yaml",
        "application/x-yaml",
        "application/toml",
    }
)
_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "head"})
_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "footer",
        "nav",
        "aside",
        "blockquote",
        "tr",
        "ul",
        "ol",
        "hr",
    }
)
_HEADING_LEVELS: dict[str, int] = {f"h{i}": i for i in range(1, 7)}
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_SPACES_RE = re.compile(r"[ \t]+")


def _is_disallowed_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


async def _validate_url(url: str, *, allow_private_hosts: bool) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(
            f"Unsupported URL scheme {parsed.scheme!r}; only http and https are allowed."
        )
    host = parsed.hostname
    if not host:
        raise ValueError("URL must include a hostname.")

    if allow_private_hosts:
        return parsed.geturl()

    # Check literal IP addresses without DNS
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_disallowed_ip(literal_ip):
            raise PermissionError(f"Blocked fetch to non-public IP address: {host}")
        return parsed.geturl()

    # Resolve hostname and verify every returned IP is public
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Could not resolve host {host!r}: {exc}") from exc

    if not infos:
        raise ValueError(f"Could not resolve host {host!r}.")

    for _, _, _, _, sockaddr in infos:
        resolved_ip = ipaddress.ip_address(sockaddr[0])
        if _is_disallowed_ip(resolved_ip):
            raise PermissionError(
                f"Blocked fetch to {host!r}: resolved to non-public IP {resolved_ip}."
            )
    return parsed.geturl()


def _is_text_content_type(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if not media_type:
        return True
    if media_type.startswith("text/"):
        return True
    if media_type in _ALLOWED_TEXT_TYPES:
        return True
    return media_type.endswith(("+json", "+xml"))


class _HtmlExtractor(HTMLParser):
    """Zero-dependency HTML -> compact Markdown or plain-text extractor."""

    def __init__(self, *, markdown: bool) -> None:
        super().__init__(convert_charrefs=True)
        self._markdown = markdown
        self._parts: list[str] = []
        self._skip_depth = 0
        self._in_pre = False
        self._in_code = False
        self._link_href: str | None = None
        self._link_buf: list[str] = []

    def _emit(self, text: str) -> None:
        if self._link_href is not None:
            self._link_buf.append(text)
        else:
            self._parts.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if t == "br":
            self._emit("\n")
        elif t in _HEADING_LEVELS:
            prefix = ("#" * _HEADING_LEVELS[t] + " ") if self._markdown else ""
            self._emit(f"\n\n{prefix}")
        elif t == "li":
            self._emit("\n- " if self._markdown else "\n")
        elif t == "pre":
            self._in_pre = True
            self._emit("\n\n```\n" if self._markdown else "\n\n")
        elif t == "code" and not self._in_pre:
            self._in_code = True
            if self._markdown:
                self._emit("`")
        elif t == "a" and self._markdown:
            href = dict(attrs).get("href")
            if href and href.startswith(("http://", "https://", "/")):
                self._link_href = href
                self._link_buf = []
        elif t in _BLOCK_TAGS:
            self._emit("\n\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return

        if t in _HEADING_LEVELS or t in _BLOCK_TAGS:
            self._emit("\n\n")
        elif t == "pre":
            self._in_pre = False
            self._emit("\n```\n\n" if self._markdown else "\n\n")
        elif t == "code" and not self._in_pre and self._in_code:
            self._in_code = False
            if self._markdown:
                self._emit("`")
        elif t == "a" and self._link_href is not None:
            label = _SPACES_RE.sub(" ", "".join(self._link_buf)).strip()
            href = self._link_href
            self._link_href = None
            self._link_buf = []
            if label and label != href:
                self._parts.append(f"[{label}]({href})")
            elif label:
                self._parts.append(label)

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_pre:
            self._emit(data)
            return
        cleaned = _SPACES_RE.sub(" ", data.replace("\r", " ").replace("\n", " "))
        if cleaned:
            self._emit(cleaned)

    def get_output(self) -> str:
        raw = "".join(self._parts)
        lines = [line.rstrip() for line in raw.splitlines()]
        joined = "\n".join(lines).strip()
        return _BLANK_LINES_RE.sub("\n\n", joined)


def html_to_readable(html: str, *, markdown: bool = True) -> str:
    """Convert HTML into clean Markdown or plain text without external dependencies."""
    parser = _HtmlExtractor(markdown=markdown)
    parser.feed(html)
    parser.close()
    return parser.get_output()


class WebFetchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, description="HTTP or HTTPS URL to fetch.")
    format: Literal["markdown", "text", "raw"] = Field(
        default="markdown",
        description="Response conversion format ('markdown', 'text', or 'raw').",
    )
    timeout: float = Field(
        default=15.0, gt=0, le=60.0, description="Request timeout in seconds (max 60)."
    )


def make_web_fetch_tool(
    *,
    max_bytes: int = _DEFAULT_MAX_FETCH_BYTES,
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    spill_dir: Path | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    allow_private_hosts: bool = False,
) -> Tool:
    async def _handle(args: WebFetchArgs) -> str:
        current_url = await _validate_url(
            args.url, allow_private_hosts=allow_private_hosts
        )

        client_kwargs: dict[str, object] = {
            "follow_redirects": False,
            "headers": {
                "User-Agent": _DEFAULT_USER_AGENT,
                "Accept": "text/markdown, text/html;q=0.9, text/plain;q=0.8, application/json;q=0.8, */*;q=0.1",
            },
        }
        if transport is not None:
            client_kwargs["transport"] = transport

        async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
            for _ in range(_MAX_REDIRECTS + 1):
                async with client.stream(
                    "GET", current_url, timeout=args.timeout
                ) as response:
                    if (
                        response.status_code in (301, 302, 303, 307, 308)
                        and "location" in response.headers
                    ):
                        next_url = urljoin(current_url, response.headers["location"])
                        current_url = await _validate_url(
                            next_url, allow_private_hosts=allow_private_hosts
                        )
                        continue

                    content_type = response.headers.get("content-type", "")
                    if not _is_text_content_type(content_type):
                        raise ValueError(
                            f"Unsupported binary content-type {content_type!r} from {current_url}"
                        )

                    chunks: list[bytes] = []
                    received = 0
                    byte_truncated = False
                    async for chunk in response.aiter_bytes():
                        remaining = max_bytes - received
                        if remaining <= 0:
                            byte_truncated = True
                            break
                        if len(chunk) > remaining:
                            chunks.append(chunk[:remaining])
                            received += remaining
                            byte_truncated = True
                            break
                        chunks.append(chunk)
                        received += len(chunk)

                    encoding = response.encoding or "utf-8"
                    raw_text = b"".join(chunks).decode(encoding, errors="replace")
                    status = response.status_code
                    break
            else:
                raise ValueError(f"Too many redirects (>{_MAX_REDIRECTS}) for {args.url}")

        media_type = content_type.split(";", 1)[0].strip().lower()
        if args.format != "raw" and media_type in ("text/html", "application/xhtml+xml"):
            body = html_to_readable(raw_text, markdown=(args.format == "markdown"))
        else:
            body = raw_text.strip()

        if byte_truncated:
            body += f"\n... [response truncated at {max_bytes} bytes]"

        header = f"URL: {current_url}\nStatus: {status}"
        if media_type:
            header += f"\nContent-Type: {media_type}"
        full = f"{header}\n\n{body}" if body else header

        return truncate_head_tail(
            full,
            max_output_chars,
            spill_dir=spill_dir,
            label="web_fetch",
        )

    return Tool(
        name="web_fetch",
        description="Fetch an HTTP/HTTPS URL and return readable Markdown, text, or raw body.",
        args_model=WebFetchArgs,
        handler=_handle,
        timeout=65.0,
    )
