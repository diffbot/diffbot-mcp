"""size / max_results clamps and the output cap. No network."""

import asyncio
import importlib
import json
from contextlib import asynccontextmanager

import pytest
from fastmcp import Client

from diffbot_mcp.limits import MAX_OUTPUT_CHARS, cap_rows, clamp, clamp_size
from diffbot_mcp.server import mcp

dql_module = importlib.import_module("diffbot_mcp.dql")
crawl_module = importlib.import_module("diffbot_mcp.tools.crawl")


@pytest.mark.parametrize("value, expected", [(-5, 1), (0, 1), (1, 1), (50, 50), (100, 100), (10_000, 100)])
def test_clamp_size(value, expected):
    assert clamp_size(value) == expected


@pytest.mark.parametrize("value, expected", [(-5, 1), (0, 1), (1, 1), (500, 500), (1000, 1000), (10_000, 1000)])
def test_clamp_range(value, expected):
    assert clamp(value, 1, 1000) == expected


def test_cap_rows_small_unchanged():
    response = {"returned": 2, "results": [{"a": 1}, {"a": 2}]}
    assert cap_rows(response, "results", hint="h") is response
    assert "truncated" not in response and "notes" not in response


def test_cap_rows_truncates():
    response = {"returned": 200, "notes": ["x"], "results": [{"blob": "y" * 2000} for _ in range(200)]}
    out = cap_rows(response, "results", hint="Use the hint.")
    assert out["truncated"] is True
    assert out["returned"] == len(out["results"]) < 200
    assert out["notes"][0] == "x"
    assert "truncated" in out["notes"][1] and "Use the hint." in out["notes"][1]
    assert len(json.dumps(out)) <= MAX_OUTPUT_CHARS


def test_cap_rows_single_huge_row():
    out = cap_rows({"results": [{"blob": "y" * (MAX_OUTPUT_CHARS + 10)}]}, "results", hint="h")
    assert out["results"] == [] and out["truncated"] is True and out["notes"]


class FakeDB:
    def __init__(self, entity_chars=50):
        self.calls = []
        self.entity_chars = entity_chars

    async def dql(self, query, size=10, from_=0, **kw):
        self.calls.append({"size": size, "from_": from_, **kw})
        if size == 0:
            return {"hits": 1234}
        if kw.get("format") == "csv":
            return "Name,Id\n" + "".join(f"n{i},{i}\n" for i in range(size))
        return {"hits": 1234, "data": [{"entity": {"name": f"n{i}", "blob": "x" * self.entity_chars}} for i in range(size)]}

    def data_calls(self):
        return [c for c in self.calls if c["size"] != 0]


@pytest.fixture
def fake_db(monkeypatch):
    def install(entity_chars=50):
        db = FakeDB(entity_chars)

        @asynccontextmanager
        async def fake_diffbot(*args, **kwargs):
            yield db

        monkeypatch.setattr(dql_module, "diffbot", fake_diffbot)
        return db

    return install


def test_run_clamps_large_size(fake_db):
    db = fake_db()
    out = asyncio.run(dql_module.run("type:Organization name:x", size=10_000))
    assert db.data_calls()[0]["size"] == 100
    assert out["returned"] == 100 and "truncated" not in out


@pytest.mark.parametrize("size", [0, -3])
def test_run_minimum_size(fake_db, size):
    db = fake_db()
    asyncio.run(dql_module.run("type:Organization name:x", size=size))
    assert db.data_calls()[0]["size"] == 1


def test_run_negative_offset(fake_db):
    db = fake_db()
    asyncio.run(dql_module.run("type:Organization name:x", offset=-5))
    assert db.data_calls()[0]["from_"] == 0


def test_run_hits_only(fake_db):
    db = fake_db()
    out = asyncio.run(dql_module.run("type:Organization name:x", size=50, hits_only=True))
    assert out["hits"] == 1234
    assert db.calls and all(c["size"] == 0 for c in db.calls)


def test_run_json_truncates_large_payload(fake_db):
    fake_db(entity_chars=5000)
    out = asyncio.run(dql_module.run("type:Organization name:x", size=100, format="json"))
    assert out["truncated"] is True and out["returned"] < 100
    assert any("reduce size" in note for note in out["notes"])
    assert len(json.dumps(out)) <= MAX_OUTPUT_CHARS


def test_run_json_small_not_truncated(fake_db):
    fake_db()
    out = asyncio.run(dql_module.run("type:Organization name:x", size=3, format="json"))
    assert "truncated" not in out


def call_tool(tool, arguments):
    async def go():
        async with Client(mcp) as client:
            return await client.call_tool(tool, arguments)

    return asyncio.run(go())


BIG = "x" * 60_000  # a whole Person entity is 25-80k characters


class EntityDB(FakeDB):
    """Answers every json data query with full-size entities."""

    def __init__(self, entity):
        super().__init__()
        self.entity = entity

    async def dql(self, query, size=10, from_=0, **kw):
        if size == 0 or kw.get("format") == "csv":
            return await super().dql(query, size=size, from_=from_, **kw)
        return {"hits": 1234, "data": [{"entity": {**self.entity, "id": f"E{i}"}} for i in range(size)]}


@pytest.fixture
def entity_db(monkeypatch):
    def install(entity):
        @asynccontextmanager
        async def fake_diffbot(*args, **kwargs):
            yield EntityDB(entity)

        monkeypatch.setattr(dql_module, "diffbot", fake_diffbot)

    return install


def person(title="Nurse"):
    return {"name": "n", "employments": [{"title": title, "isCurrent": True, "employer": {"name": "e", "summary": BIG}}]}


def test_people_rows_are_not_cut_by_entity_size(entity_db):
    entity_db(person())
    out = call_tool("search_people", {"title": ["Nurse"], "size": 50}).structured_content
    assert len(out["results"]) == out["returned"] == 50
    assert "truncated" not in out


def test_people_rows_are_still_capped(entity_db):
    entity_db(person(title="Nurse " + "y" * 5000))
    out = call_tool("search_people", {"title": ["Nurse"], "size": 100}).structured_content
    assert out["truncated"] is True and 0 < len(out["results"]) == out["returned"] < 100
    assert len(json.dumps(out)) <= MAX_OUTPUT_CHARS


def test_leadership_of_reads_an_entity_over_the_cap(entity_db):
    entity_db({"name": "Acme", "ceo": {"name": "c", "summary": BIG}, "founders": [{"name": "f", "summary": BIG}]})
    out = call_tool("search_people", {"leadership_of": "acme.com"}).structured_content
    assert out["company"] == "Acme" and out["ceo"] == "c" and out["founders"] == ["f"]


def test_deals_by_industry_are_not_cut_by_entity_size(entity_db, monkeypatch):
    async def resolved(kind, text, **kw):
        return dql_module.Resolved("Robotics Companies", [], None)

    monkeypatch.setattr(importlib.import_module("diffbot_mcp.tools.deals"), "resolve_value", resolved)
    entity_db({"name": "Acme", "categories": [{"name": "Robotics Companies"}], "investments": [
        {"series": "Series A", "amount": {"value": 5_000_000, "currency": "USD"}, "date": {"str": "d2026-02-01", "timestamp": 1769904000000},
         "investors": [{"name": "i", "summary": BIG}]}]})
    out = call_tool("search_deals", {"kind": "funding", "industry": "Robotics Companies", "size": 50}).structured_content
    assert len(out["results"]) == out["returned"] == 50
    assert "truncated" not in out


def test_dql_tool_clamps(fake_db):
    db = fake_db()
    call_tool("dql", {"query": "type:Organization name:x", "size": 5000})
    assert db.data_calls()[0]["size"] == 100


def test_search_places_clamps(fake_db):
    db = fake_db()
    call_tool("search_places", {"kind": "city", "name": "Paris", "size": 500})
    assert db.data_calls()[0]["size"] == 100


@pytest.fixture
def fake_crawl(monkeypatch):
    class FakeCrawl:
        async def crawl_download(self, job_name, type=None):
            if type == "urls":
                return "Url,Crawl Status,Crawled Time\n" + "".join(f"https://e.co/{i},Success,2026-01-01\n" for i in range(1500))
            return [{"content": "x" * 10_000} for _ in range(50)]

    @asynccontextmanager
    async def fake_diffbot(*args, **kwargs):
        yield FakeCrawl()

    monkeypatch.setattr(crawl_module, "diffbot", fake_diffbot)


def test_crawl_urls_clamps(fake_crawl):
    assert len(call_tool("crawl", {"action": "urls", "job_name": "j", "max_results": 5000}).data["urls"]) == 1000
    assert len(call_tool("crawl", {"action": "urls", "job_name": "j", "max_results": 0}).data["urls"]) == 1
    assert call_tool("crawl", {"action": "urls", "job_name": "j", "offset": -1}).data["offset"] == 0


def test_crawl_results_truncated(fake_crawl):
    data = call_tool("crawl", {"action": "results", "job_name": "j", "max_results": 50}).data
    assert data["truncated"] is True and len(data["results"]) < 50
    assert any("offset" in note for note in data["notes"])
