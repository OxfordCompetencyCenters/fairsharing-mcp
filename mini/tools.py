"""Tools for looking things up. Mirrors tools/search.py and tools/records.py.

A tool is an ordinary async function. The decorator above it registers it with the MCP server,
and the Field(...) rules are checked before our code runs (try per_page=500).
"""

import json

from pydantic import Field

import app

SEARCH_QUERY = """
query ($q: String, $registry: [String!], $page: Int, $perPage: Int) {
  searchFairsharingRecords(q: $q, fairsharingRegistry: $registry, page: $page, perPage: $perPage) {
    totalCount records { id name registry status doi }
  }
}"""


def record_url(record):  # always built from the DOI: a numeric id does not give the right URL
    if not record.get("doi"):
        return "(no web page yet)"
    return "https://fairsharing.org/" + record["doi"].split("/")[-1]  # keeps "FAIRsharing.abc123"


@app.mcp.tool(name="fairsharing_search_records")
async def search_records(
    query: str = Field(description="Words to search for", max_length=500),
    registry: list[str] | None = Field(None, description="For example ['Standard']"),
    page: int = Field(1, ge=1),
    per_page: int = Field(20, ge=1, le=app.MAX_PER_PAGE),
) -> str:
    """Search FAIRsharing records by text, optionally only in some registries."""
    variables = {"q": query, "registry": registry, "page": page, "perPage": per_page}
    data = await app.get_client().query(SEARCH_QUERY, variables)
    total = data["searchFairsharingRecords"]["totalCount"]
    records = data["searchFairsharingRecords"]["records"]

    lines = [f"**{total} records found**"]
    for record in records:
        lines.append(f"- {record['name']} ({record['registry']}) {record_url(record)}")
    lines.append(app.truncation_notice(len(records), total, "records", "Ask for the next page."))
    return "\n".join(lines)


@app.mcp.tool(name="fairsharing_get_record")
async def get_record(
    record_id: int = Field(ge=1, description="The numeric FAIRsharing record id"),
    output_format: str = Field("markdown", pattern="^(markdown|json)$"),
) -> str:
    """One record with its maintainers and relationships (list shortened, count exact)."""
    record = await app.fetch_record(record_id)
    if record is None:
        return f"No FAIRsharing record has the id {record_id}."

    relationships = record.get("recordAssociations", [])  # can be over 1,000 of them
    shown = relationships[: app.MAX_RELATIONSHIPS_SHOWN]

    if output_format == "json":
        result = {"name": record["name"], "url": record_url(record), "partial": "partial" in record}
        result["maintainers"] = record.get("maintainers", [])  # [] means "none": never leave it out
        result["relationship_count"] = len(relationships)  # the true total, though the list is cut
        result["relationships"] = shown
        return json.dumps(result)

    lines = [f"# {record['name']} ({record['registry']}, {record['status']})", record_url(record)]
    for relationship in shown:
        other_record = relationship["linkedRecord"]
        lines.append(f"- {relationship['recordAssocLabel']}: {other_record['name']}")
    see_more = "Raise FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS to see more."
    lines.append(app.truncation_notice(len(shown), len(relationships), "relationships", see_more))
    if "partial" in record:
        lines.append("_Only basic fields are shown: the detailed query failed._")
    return "\n".join(lines)
