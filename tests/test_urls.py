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
    ("example.com:3000", "https://example.com:3000"),
    ("example.com:8080/x", "https://example.com:8080/x"),
    ("//ex.com/a", "https://ex.com/a"),
    ("https://[2606:4700:4700::1111]:8443/", "https://[2606:4700:4700::1111]:8443/"),
    ("8.8.8.8", "https://8.8.8.8"),
    ("http://93.184.216.34/a", "http://93.184.216.34/a"),
    ("http://172.32.0.1", "http://172.32.0.1"),  # just past 172.16.0.0/12
    ("https://123.example.com", "https://123.example.com"),
    ("https://localhost.example.com", "https://localhost.example.com"),
    ("https://bücher.example/a%20b", "https://bücher.example/a%20b"),
    ("https://مثال.com", "https://مثال.com"),  # right-to-left label next to a left-to-right one
])
def test_accepted(raw, expected):
    assert normalize_url(raw) == expected


@pytest.mark.parametrize("host", [
    # local names
    "localhost", "LOCALHOST", "localhost.", "api.localhost", "localhost.localdomain", "ip6-localhost",
    "localhost:3000",
    # loopback, private, link-local, unspecified, shared, documentation, multicast, reserved
    "127.0.0.1", "127.255.255.254", "127.0.0.1.", "10.0.0.1", "172.16.0.1", "172.31.255.255",
    "192.168.1.1", "169.254.169.254", "127.0.0.1..", "0.0.0.0", "100.64.0.1", "100.100.100.200", "192.0.2.1",
    "198.18.0.1", "224.0.0.1", "240.0.0.1", "255.255.255.255",
    "[::1]", "[0:0:0:0:0:0:0:1]", "[::]", "[fc00::1]", "[fd00:ec2::254]", "[fe80::1]", "[fec0::1]",
    "[ff02::1]", "[2001:db8::1]", "[64:ff9b::7f00:1]", "[::127.0.0.1]", "[2002:7f00:1::]",
    # IPv4-mapped IPv6, in any spelling and even when the IPv4 address is public
    "[::ffff:127.0.0.1]", "[::ffff:7f00:1]", "[0:0:0:0:0:ffff:a9fe:a9fe]", "[::ffff:8.8.8.8]",
])
def test_non_public_host_rejected(host):
    for url in (host, f"http://{host}/path", f"//{host}"):
        with pytest.raises(ValueError, match="Invalid URL"):
            normalize_url(url)


@pytest.mark.parametrize("host", [
    "127.1", "127.0.1", "2130706433", "0x7f000001", "0X7F000001", "017700000001", "0177.0.0.1",
    "0x7f.0.0.1", "127.0.0.01", "0", "10.1", "134744072", "0x", "256.1.1.1", "1.2.3.4.5",
    "example.123",
])
def test_shorthand_and_malformed_ipv4_rejected(host):
    with pytest.raises(ValueError, match="Invalid URL: bad IP address"):
        normalize_url(f"http://{host}/")


@pytest.mark.parametrize("url", [
    "http://\uff11\uff12\uff17.0.0.1",  # fullwidth digits
    "http://127\u30020\u30020\u30021",  # ideographic full stops
    "http://\u2460\u2461\u2466.0.0.1",  # circled digits
    "http://local\u00adhost",  # soft hyphen
    "http://127.0.0.\u200b1",  # zero-width space
    "http://local\u2064host",  # invisible plus
    "http://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54",  # fullwidth "localhost"
    "http://%31%32%37.0.0.1",
    "http://127.0.0.1%2f.example.com",
    "http://127.0.0.1\\.example.com",
    "http://127.0.0.1\uff0f.example.com",  # fullwidth slash
    "http://[fe80::1%25eth0]",
    "http://[127.0.0.1]",
    "http://[::1",
])
def test_disguised_host_rejected(url):
    with pytest.raises(ValueError, match="Invalid URL"):
        normalize_url(url)


@pytest.mark.parametrize("url", [
    "https://example.com http://127.0.0.1",
    "https://example.com/ http://169.254.169.254/",
    "https://example.com/a\u3000b",
])
def test_whitespace_rejected(url):
    with pytest.raises(ValueError, match="whitespace"):
        normalize_url(url)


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
    ("extract", {"url": "http://169.254.169.254/latest/meta-data/"}),
    ("crawl", {"action": "start", "url": "http://127.1"}),
    ("crawl", {"action": "start", "url": "ftp://x"}),
])
def test_tools_validate_before_token_lookup(no_token, tool, arguments):
    async def go():
        async with Client(mcp) as client:
            return await client.call_tool(tool, arguments, raise_on_error=False)

    result = asyncio.run(go())
    assert result.is_error
    assert "Invalid URL" in result.content[0].text
