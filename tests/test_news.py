"""search_news switches to the article archive for dates older than 150 days. No network."""

import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from diffbot import DiffbotAsync
from fastmcp import Client

from diffbot_mcp.server import mcp
from diffbot_mcp.tools.news import needs_archive

TODAY = date(2026, 6, 30)


def days_before(days: int, today: date = TODAY) -> str:
    return (today - timedelta(days=days)).isoformat()


@pytest.mark.parametrize("dates, expected", [
    ((), False),
    ((None, None), False),
    ((days_before(0),), False),
    ((days_before(149),), False),
    ((days_before(150),), False),  # exactly 150 days is not older than 150 days
    ((days_before(151),), True),
    ((days_before(2000), None), True),
    ((None, days_before(151)), True),
    ((days_before(151), days_before(10)), True),
    ((days_before(10), days_before(0)), False),
    ((f"  {days_before(151)} ",), True),
    ((days_before(-30),), False),
    (("2025-02-30",), False),  # not a calendar date
])
def test_needs_archive(dates, expected):
    assert needs_archive(*dates, today=TODAY) is expected


def test_needs_archive_defaults_to_the_current_date():
    today = datetime.now(timezone.utc).date()
    assert needs_archive(days_before(400, today))
    assert not needs_archive(days_before(30, today))


@pytest.fixture
def dql_requests(monkeypatch):
    """JSON bodies the real SDK would POST to the DQL API."""
    bodies = []

    async def request(self, method, url, **kwargs):
        body = kwargs["json"]
        bodies.append(body)
        sent = httpx.Request(method, url)
        if body.get("format") == "csv":
            return httpx.Response(200, text="title,Title\nHello,Hello\n", request=sent)
        return httpx.Response(200, content=json.dumps({"hits": 1, "data": []}), request=sent)

    monkeypatch.setattr(DiffbotAsync, "request", request)
    monkeypatch.setenv("DIFFBOT_API_TOKEN", "test-token")
    return bodies


def search_news(**arguments) -> dict:
    async def go():
        async with Client(mcp) as client:
            return await client.call_tool("search_news", arguments)

    return asyncio.run(go()).structured_content


def ago(days: int) -> str:
    return days_before(days, datetime.now(timezone.utc).date())


@pytest.mark.parametrize("arguments", [
    {"since": ago(400)},
    {"until": ago(400)},
    {"since": ago(400), "until": ago(10)},
])
def test_old_dates_search_the_archive_on_count_and_rows(dql_requests, arguments):
    result = search_news(mentions=["Nvidia"], **arguments)
    assert len(dql_requests) == 2  # hit count and rows
    assert [body.get("searchArchive") for body in dql_requests] == [1, 1]
    assert any("searchArchive=1" in note for note in result["notes"])


@pytest.mark.parametrize("arguments", [{}, {"since": ago(30)}, {"since": ago(30), "until": ago(1)}])
def test_recent_or_no_dates_keep_the_default_index(dql_requests, arguments):
    result = search_news(mentions=["Nvidia"], **arguments)
    assert len(dql_requests) == 2
    assert all("searchArchive" not in body for body in dql_requests)
    assert not any("searchArchive" in note for note in result.get("notes", []))
