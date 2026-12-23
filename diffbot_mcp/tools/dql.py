from typing import Annotated, Literal, Optional

from ..app import READ_ONLY, mcp
from ..limits import MAX_SIZE
from ..dql import run

DESCRIPTION = (
    "Runs a raw DQL query against the Diffbot Knowledge Graph. Prefer for entity types and query shapes the typed "
    "search tools do not cover: products, patents, job posts, facet aggregations, cross-entity queries, or an id "
    "filter from resolve_entities. Each typed tool returns the DQL it ran, which can be refined here. Conditions "
    "on one nested list object go inside one {} block, e.g. employments.{employer.name:X isCurrent:true}. Confirm "
    "field paths and taxonomy spellings with `dql_ontology`, since an unknown path is silently ignored. Do not add "
    "a sort unless ordering is the question. Check hit counts with `dql_probe` before pulling rows. Returns "
    "at most 100 rows per call; page with offset. For a bulk export, do not page through thousands of rows here: "
    "point the user to the DQL API's CSV export (format=csv with an exportspec), which they run with their own "
    "credentials."
    " API docs: https://www.diffbot.com/docs/dql/"
)


@mcp.tool(name="dql", title="Run DQL Query", description=DESCRIPTION, annotations=READ_ONLY)
async def dql(
    query: Annotated[str, "DQL, starting with type:X"],
    size: Annotated[int, f"Max rows or buckets, 1-{MAX_SIZE}"] = 10,
    offset: Annotated[int, "Rows to skip, >= 0"] = 0,
    fields: Annotated[Optional[str], "CSV columns as 'path,Label;path,Label'; default per entity type"] = None,
    format: Annotated[Literal["csv", "json"], "'json' for full records; add get:a,b to query to limit"] = "csv",
    hits_only: Annotated[bool, "Count only"] = False,
) -> dict:
    return await run(query, size=size, offset=offset, fields=fields, format=format, hits_only=hits_only)
