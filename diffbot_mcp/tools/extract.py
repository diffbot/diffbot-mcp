import ipaddress
import re
import stringprep
import unicodedata
from typing import Annotated, Literal, Optional

from urllib.parse import urlparse

from diffbot import ExtractionError
from fastmcp.exceptions import ToolError

from ..api import diffbot
from ..app import READ_ONLY, mcp

PageType = Literal["article", "product", "discussion", "image", "video", "list", "event", "job", "faq"]

DESCRIPTION = (
    "Fetches a live web page and returns its main content as markdown or a token efficient typed JSON record "
    "(article, product, discussion, job, event, list). Renders Javascript, so it works on more sites than a plain "
    "fetch. Prefer over a generic fetch tool for any public page."
    " API docs: https://www.diffbot.com/docs/extract/"
)


MAX_URL_LENGTH = 2048
ALLOWED_SCHEMES = ("http", "https")
_EXPLICIT_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_HOST_PORT = re.compile(r"^[^/?#@:]+:\d+(?:[/?#]|$)")  # example.com:8080/x, localhost:3000
# a host whose last label is a number is read as an IPv4 address: 127.1, 2130706433, 0x7f000001
_NUMERIC_LABEL = re.compile(r"0x[0-9a-f]*|[0-9]+")
_BAD_HOST_CHARS = frozenset("%\\/?#@[]")
_LOCAL_HOSTNAMES = ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback")
_BLOCKED_HOST = "Invalid URL: private, loopback, link-local and reserved hosts are not allowed."


def _is_public(ip) -> bool:
    if ip.version == 6:
        if ip.ipv4_mapped is not None or ip.is_site_local:
            return False
        if ip.sixtofour is not None and not _is_public(ip.sixtofour):
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def _canonical_host(hostname: str) -> str:
    """The IDNA mapping clients apply before connecting: invisible characters, fullwidth digits, ideographic dots."""
    visible = "".join(c for c in hostname if not stringprep.in_table_b1(c) and unicodedata.category(c) != "Cf")
    return unicodedata.normalize("NFKC", visible).replace("\u3002", ".").lower().rstrip(".")


def _check_host(hostname: str) -> None:
    """Raise ValueError for a local name, a non-public IP address, or a disguised spelling of one.

    Names are not resolved, so a public name pointing at a private address is not detected.
    """
    host = _canonical_host(hostname)
    if not host:
        raise ValueError("Invalid URL: no host.")
    if any(c in _BAD_HOST_CHARS or c.isspace() for c in host):
        raise ValueError("Invalid URL: bad host.")  # includes percent-encoded hosts and backslashes
    if host in _LOCAL_HOSTNAMES or host.endswith(".localhost"):
        raise ValueError(_BLOCKED_HOST)
    if ":" not in host and not _NUMERIC_LABEL.fullmatch(host.rsplit(".", 1)[-1]):
        return  # a DNS name
    try:
        ip = ipaddress.ip_address(host)  # IPv4 only as four decimal parts without leading zeros
    except ValueError:
        raise ValueError(
            "Invalid URL: bad IP address; write IPv4 as four decimal numbers, shorthand, integer, octal "
            "and hex forms are not allowed."
        ) from None
    if not _is_public(ip):
        raise ValueError(_BLOCKED_HOST)


def normalize_url(url: str) -> str:
    """Return a public http(s) URL, adding https:// when no scheme is given. Raises ValueError otherwise."""
    url = (url or "").strip()
    if not url:
        raise ValueError("Invalid URL: empty.")
    if any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise ValueError("Invalid URL: contains control characters.")
    if any(c.isspace() for c in url):  # the Crawl API reads whitespace as a separator between seed URLs
        raise ValueError("Invalid URL: contains whitespace; encode spaces as %20.")
    if url.startswith("//"):
        url = f"https:{url}"
    elif not _EXPLICIT_SCHEME.match(url) or _HOST_PORT.match(url):
        url = f"https://{url}"
    if len(url) > MAX_URL_LENGTH:
        raise ValueError(f"Invalid URL: longer than {MAX_URL_LENGTH} characters.")
    try:
        parsed = urlparse(url)
    except ValueError:  # unbalanced or non-IPv6 brackets
        raise ValueError("Invalid URL: bad host.") from None
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise ValueError(f"Invalid URL: unsupported scheme '{parsed.scheme}'; only http and https pages can be fetched.")
    if not parsed.netloc or not parsed.hostname:
        raise ValueError("Invalid URL: no host.")
    if "@" in parsed.netloc:  # catches user:pass@ and user@
        raise ValueError("Invalid URL: embedded credentials (user:pass@host) are not allowed.")
    try:
        _ = parsed.port  # raises on a non-numeric or out-of-range port
    except ValueError:
        raise ValueError("Invalid URL: bad port.") from None
    _check_host(parsed.hostname)
    return url  # the original string (plus prefix), so encoding and case are untouched


def require_url(url: str) -> str:
    """normalize_url for tool bodies: a bad URL becomes a ToolError before any token or API call."""
    try:
        return normalize_url(url)
    except ValueError as error:
        raise ToolError(str(error)) from error


@mcp.tool(name="extract", title="Extract Page", description=DESCRIPTION, annotations=READ_ONLY)
async def extract(
    url: Annotated[str, "Page URL (http/https); https:// added if missing"],
    page_type: Annotated[Optional[PageType], "Override auto-detection; rarely needed"] = None,
    format: Annotated[Literal["markdown", "json"], "`markdown` for readable text; `json` for typed fields such as title, author, date, price, images"] = "markdown",
) -> dict:
    # fmt="markdown" asks for mode=llm; the SDK sends the 30s server-side fetch timeout
    target = require_url(url)
    async with diffbot() as db:
        try:
            return await db.extract(target, api=page_type or "analyze", fmt=format)
        except ExtractionError as error:
            # the API reports a failed extraction inside a 200 body
            message = f"Extraction error {error.error_code}: {error.error}"
            # only a failure after the fetch can come from the wrong structured type; markdown doesn't depend on it
            if format == "json" and "error processing" in (error.error or "").lower():
                message = f"{message.rstrip('.')}. If the page_type was wrong for this page, retry with a different one."
            raise ToolError(message) from error
