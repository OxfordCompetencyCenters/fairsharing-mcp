"""The two tools. Mirrors tools/search.py and tools/records.py (the real server has 100).

A tool is an async function registered by the decorator above it. The Field(...) rules are
checked before our code runs, so per_page=500 is refused without calling FAIRsharing.
"""

from pydantic import Field

import app
from queries import RECORD_QUERY, SEARCH_QUERY


@app.mcp.tool(name="fairsharing_search_records")
async def search_records(query: str = Field(max_length=500), registry: list[str] | None = None,
                         page: int = Field(1, ge=1), per_page: int = Field(20, ge=1, le=app.MAX_PER_PAGE)) -> str:
    """Search FAIRsharing records by text, optionally only in some registries such as ['Standard']."""
    variables = {"q": query, "registry": registry, "page": page, "perPage": per_page}
    found = (await app.get_client().query(SEARCH_QUERY, variables))["searchFairsharingRecords"]
    lines = [f"**{found['totalCount']} records found**"] + [f"- {r['name']} ({r['registry']}) {app.record_url(r)}" for r in found["records"]]
    return "\n".join(lines + [app.truncation_notice(len(found["records"]), found["totalCount"], "records", "Ask for the next page.")])


@app.mcp.tool(name="fairsharing_get_record")
async def get_record(record_id: int = Field(ge=1, description="The numeric FAIRsharing record id")) -> str:
    """One record with its maintainers and relationships (the list is shortened, the count is exact).

    An unknown id makes FAIRsharing answer "record not found", which the client raises as an error.
    """
    record = (await app.get_client().query(RECORD_QUERY, {"id": record_id}))["fairsharingRecord"]
    links, shown = record["recordAssociations"], record["recordAssociations"][: app.MAX_RELATIONSHIPS]
    lines = [f"# {record['name']} ({record['registry']}, {record['status']})", app.record_url(record),
             "Maintainers: " + (", ".join(m["username"] for m in record["maintainers"]) or "none")]
    lines += [f"- {link['recordAssocLabel']}: {link['linkedRecord']['name']}" for link in shown]
    return "\n".join(lines + [app.truncation_notice(len(shown), len(links), "relationships", "Raise FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS.")])
