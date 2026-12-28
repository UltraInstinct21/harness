import httpx

from rath_cli.tools import ToolRegistry, html_to_readable, make_web_fetch_tool
from rath_cli.types import ToolCallBlock


def test_html_to_readable_markdown_and_text() -> None:
    sample = (
        "<html><head><title>Ignored</title><style>body{color:red}</style></head>"
        "<body><h1>Docs</h1><p>Read <a href='https://example.com/a'>Guide</a> "
        "and run <code>uv run pytest</code>.</p>"
        "<ul><li>Fast</li><li>Safe</li></ul>"
        "<script>alert('xss')</script></body></html>"
    )
    md = html_to_readable(sample, markdown=True)
    assert "# Docs" in md
    assert "[Guide](https://example.com/a)" in md
    assert "`uv run pytest`" in md
    assert "- Fast" in md
    assert "alert" not in md
    assert "color:red" not in md

    plain = html_to_readable(sample, markdown=False)
    assert "Docs" in plain
    assert "# Docs" not in plain
    assert "https://example.com/a" not in plain
    assert "alert" not in plain


async def test_web_fetch_markdown_json_raw_and_redirects() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(302, headers={"Location": "/docs"})
        if request.url.path == "/docs":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html; charset=utf-8"},
                text="<html><body><h2>Title</h2><p>Body text</p></body></html>",
            )
        if request.url.path == "/data.json":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                text='{"ok": true}',
            )
        if request.url.path == "/image.png":
            return httpx.Response(
                200,
                headers={"Content-Type": "image/png"},
                content=b"\x89PNG\r\n\x1a\n",
            )
        if request.url.path == "/loop":
            return httpx.Response(302, headers={"Location": "/loop"})
        if request.url.path == "/huge":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/plain"},
                text="A" * 5000,
            )
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(_handler)
    reg = ToolRegistry()
    reg.register(
        make_web_fetch_tool(
            transport=transport,
            allow_private_hosts=True,
            max_bytes=200,
        )
    )

    # Follows redirect and converts HTML -> Markdown
    res = await reg.execute(
        ToolCallBlock(
            id="1", name="web_fetch", arguments={"url": "https://example.com/old"}
        )
    )
    assert res.is_error is False
    assert "URL: https://example.com/docs" in res.content
    assert "## Title" in res.content
    assert "Body text" in res.content

    # JSON passthrough
    js = await reg.execute(
        ToolCallBlock(
            id="2", name="web_fetch", arguments={"url": "https://example.com/data.json"}
        )
    )
    assert js.is_error is False
    assert '{"ok": true}' in js.content

    # Raw HTML mode
    raw = await reg.execute(
        ToolCallBlock(
            id="3",
            name="web_fetch",
            arguments={"url": "https://example.com/docs", "format": "raw"},
        )
    )
    assert raw.is_error is False
    assert "<h2>Title</h2>" in raw.content

    # Rejects binary media
    img = await reg.execute(
        ToolCallBlock(
            id="4", name="web_fetch", arguments={"url": "https://example.com/image.png"}
        )
    )
    assert img.is_error is True
    assert "binary content-type" in img.content

    # Streaming byte cap
    huge = await reg.execute(
        ToolCallBlock(
            id="5", name="web_fetch", arguments={"url": "https://example.com/huge"}
        )
    )
    assert huge.is_error is False
    assert "truncated at 200 bytes" in huge.content

    # Redirect loop guard
    loop = await reg.execute(
        ToolCallBlock(
            id="6", name="web_fetch", arguments={"url": "https://example.com/loop"}
        )
    )
    assert loop.is_error is True
    assert "Too many redirects" in loop.content


async def test_web_fetch_ssrf_and_scheme_guards() -> None:
    def _redirect_to_localhost(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"})

    reg = ToolRegistry()
    reg.register(
        make_web_fetch_tool(
            transport=httpx.MockTransport(_redirect_to_localhost),
            allow_private_hosts=False,
        )
    )

    for bad_url in (
        "file:///etc/passwd",
        "ftp://example.com/a",
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://[::1]/local",
    ):
        res = await reg.execute(
            ToolCallBlock(id="bad", name="web_fetch", arguments={"url": bad_url})
        )
        assert res.is_error is True

    # Public literal IP redirecting to localhost is blocked on redirect hop
    redir = await reg.execute(
        ToolCallBlock(
            id="redir", name="web_fetch", arguments={"url": "http://93.184.216.34/start"}
        )
    )
    assert redir.is_error is True
    assert "non-public IP" in redir.content
