"""In-process tools/list contract. No network."""

import asyncio

import pytest
from fastmcp import Client

from diffbot_mcp.server import mcp

EXPECTED_TOOLS = {
    "extract", "search_web", "resolve_entities", "crawl", "dql", "dql_probe", "dql_ontology",
    "search_news", "search_organizations", "search_people", "search_places", "search_deals",
}


@pytest.fixture(scope="module")
def tools():
    async def go():
        async with Client(mcp) as client:
            return {t.name: t for t in await client.list_tools()}

    return asyncio.run(go())


def prop_description(tool, name):
    return tool.input_schema["properties"][name].get("description", "")


def test_tool_names(tools):
    assert set(tools) == EXPECTED_TOOLS


def test_schemas_and_descriptions(tools):
    for tool in tools.values():
        assert tool.input_schema["type"] == "object"
        assert tool.description


def test_no_token_in_url_in_descriptions(tools):
    for tool in tools.values():
        assert "token=" not in tool.description
    assert "kg/v3/dql?" not in tools["dql"].description


def test_required_and_properties(tools):
    assert tools["extract"].input_schema["required"] == ["url"]
    dql = tools["dql"]
    assert dql.input_schema["required"] == ["query"]
    assert set(dql.input_schema["properties"]) == {"query", "size", "offset", "fields", "format", "hits_only"}
    size = dql.input_schema["properties"]["size"]
    assert size["type"] == "integer" and size["default"] == 10
    assert "100" in size["description"]


@pytest.mark.parametrize("name", ["search_organizations", "search_people", "search_places", "search_news", "search_deals"])
def test_size_range_documented(tools, name):
    assert "1-100" in prop_description(tools[name], "size")


def test_crawl_params(tools):
    assert "1000" in prop_description(tools["crawl"], "max_results")
    assert "url" in tools["crawl"].input_schema["properties"]


def test_annotations(tools):
    assert tools["crawl"].annotations.destructive_hint is True
    for name, tool in tools.items():
        if name != "crawl":
            assert tool.annotations.read_only_hint is True
