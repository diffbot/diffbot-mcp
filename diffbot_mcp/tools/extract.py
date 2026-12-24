import re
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


def normalize_url(url: str) -> str:
    """Return an http(s) URL, adding https:// when no scheme is given. Raises ValueError otherwise."""
    url = (url or "").strip()
    if not url:
        raise ValueError("Invalid URL: empty.")
    if any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise ValueError("Invalid URL: contains control characters.")
    if url.startswith("//"):
        url = f"https:{url}"
    elif not _EXPLICIT_SCHEME.match(url) or _HOST_PORT.match(url):
        url = f"https://{url}"
    if len(url) > MAX_URL_LENGTH:
        raise ValueError(f"Invalid URL: longer than {MAX_URL_LENGTH} characters.")
    parsed = urlparse(url)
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
