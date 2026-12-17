"""Mini FAIRsharing MCP server: two tools in one file. Start with README.md."""

import os

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("fairsharing-mini")


async def ask(query: str, variables: dict) -> dict:
    """Send one GraphQL query to the FAIRsharing API and return the data part of the answer."""
    headers = {"X-GraphQL-Key": os.environ["FAIRSHARING_API_KEY"]}
    async with httpx.AsyncClient(headers=headers, timeout=30) as client:
        reply = await client.post("https://api.fairsharing.org/graphql/", json={"query": query, "variables": variables})
    return reply.raise_for_status().json()["data"]


@mcp.tool()
async def search_records(q: str) -> list:
    """Search FAIRsharing for standards, databases and policies matching q. Returns up to 10."""
    query = "query($q: String) { searchFairsharingRecords(q: $q, perPage: 10) { records { id name registry } } }"
    return (await ask(query, {"q": q}))["searchFairsharingRecords"]["records"]


@mcp.tool()
async def get_record(record_id: int) -> dict:
    """Get the details of one FAIRsharing record from its numeric ID (found with search_records)."""
    query = "query($id: ID!) { fairsharingRecord(id: $id) { id name abbreviation description doi homepage status registry } }"
    return (await ask(query, {"id": record_id}))["fairsharingRecord"]


if __name__ == "__main__":
    mcp.run()
