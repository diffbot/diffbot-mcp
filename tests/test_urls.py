"""URL validation for extract and crawl. No network."""

import asyncio

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from diffbot_mcp import api
from diffbot_mcp.server import mcp
from diffbot_mcp.tools.extract import normalize_url, require_url


@pytest.mark.parametrize("raw, expected", [
    ("example.com", "https://example.com"),
    ("example.com/path?q=a:b", "https://example.com/path?q=a:b"),
    ("  https://ex.com/a  ", "https://ex.com/a"),
    ("http://ex.com", "http://ex.com"),
    ("HTTPS://Ex.com/", "HTTPS://Ex.com/"),
    ("localhost:3000", "https://localhost:3000"),
    ("example.com:8080/x", "https://example.com:8080/x"),
    ("//ex.com/a", "https://ex.com/a"),
    ("https://[::1]:8443/", "https://[::1]:8443/"),
])
def test_accepted(raw, expected):
    assert normalize_url(raw) == expected


@pytest.mark.parametrize("raw", [
    "", "   ", "httpfoo://ex.com", "javascript:alert(1)", "file:///etc/passwd", "ftp://ex.com/f",
    "mailto:a@b.com", "data:text/html,hi", "https://user:pass@ex.com", "https://user@ex.com",
    "user:pass@ex.com", "http:example.com", "https://", "https://:80", "https://ex.com:99999",
    "https://ex.com/\nx", "https://ex.com/" + "a" * 2048,
])
def test_rejected(raw):
    with pytest.raises(ValueError, match="Invalid URL"):
        normalize_url(raw)


def test_length_boundary():
    prefix = "https://ex.com/"
    assert normalize_url(prefix + "a" * (2048 - len(prefix))) is not None
    with pytest.raises(ValueError, match="Invalid URL"):
        normalize_url(prefix + "a" * (2049 - len(prefix)))


def test_require_url_raises_tool_error():
    with pytest.raises(ToolError):
        require_url("javascript:x")


@pytest.fixture
def no_token(monkeypatch, tmp_path):
    monkeypatch.delenv("DIFFBOT_API_TOKEN", raising=False)
    monkeypatch.delenv("DIFFBOT_TOKEN", raising=False)
    monkeypatch.setattr(api, "CREDENTIALS_PATH", tmp_path / "missing")


@pytest.mark.parametrize("tool, arguments", [
    ("extract", {"url": "javascript:alert(1)"}),
    ("crawl", {"action": "start", "url": "ftp://x"}),
])
def test_tools_validate_before_token_lookup(no_token, tool, arguments):
    async def go():
        async with Client(mcp) as client:
            return await client.call_tool(tool, arguments, raise_on_error=False)

    result = asyncio.run(go())
    assert result.is_error
    assert "Invalid URL" in result.content[0].text
