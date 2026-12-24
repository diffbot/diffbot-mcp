"""Trimmed live check against the Diffbot APIs, driven through an in-process MCP client.

Needs a token available to api.resolve_token (DIFFBOT_API_TOKEN or ~/.diffbot/credentials):

    env/bin/python tests/live_smoke.py

Not collected by pytest. Runs every check and exits non-zero if any failed.
"""

import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from fastmcp import Client  # noqa: E402

from diffbot_mcp.server import mcp  # noqa: E402

EXPECTED_TOOL_COUNT = 12

failures = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global failures
    if not condition:
        failures += 1
    print(f"{'PASS' if condition else 'FAIL'}  {label}" + (f"  ({detail})" if detail else ""))


async def call(client: Client, tool: str, **arguments) -> dict:
    result = await client.call_tool(tool, arguments, raise_on_error=False)
    if result.is_error:
        text = result.content[0].text if result.content else ""
        raise RuntimeError(f"{tool} returned an error: {text}")
    return result.data if result.data is not None else json.loads(result.content[0].text)


async def attempt(label: str, client: Client, tool: str, verify, **arguments) -> None:
    """One failing call counts as FAIL instead of aborting the run."""
    try:
        response = await call(client, tool, **arguments)
        ok, detail = verify(response)
        check(label, ok, detail)
    except Exception as error:
        check(label, False, f"{type(error).__name__}: {error}")


async def main() -> int:
    async with Client(mcp) as client:
        tools = await client.list_tools()
        check("tools/list returns every tool", len(tools) == EXPECTED_TOOL_COUNT, f"got {len(tools)}")

        await attempt("extract returns objects", client, "extract",
                      lambda r: (bool(r.get("objects")), f"{len(r.get('objects') or [])} objects"),
                      url="https://www.diffbot.com")
        await attempt("search_web returns results", client, "search_web",
                      lambda r: (bool(r.get("search_results")), f"{len(r.get('search_results') or [])} results"),
                      query="diffbot knowledge graph", num_results=3)
        await attempt("search_organizations finds diffbot.com", client, "search_organizations",
                      lambda r: (r.get("returned", 0) >= 1, f"returned={r.get('returned')}"),
                      name="diffbot.com", size=1)
        await attempt("search_people finds a CEO", client, "search_people",
                      lambda r: (bool(r.get("ceo")), f"ceo={bool(r.get('ceo'))}"),
                      leadership_of="microsoft.com")
        await attempt("dql count is positive", client, "dql",
                      lambda r: ((r.get("hits") or 0) > 0, f"hits={r.get('hits')}"),
                      query="type:Organization", hits_only=True)

    print(f"\n{'ALL PASSED' if not failures else f'{failures} FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
