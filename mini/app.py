"""Shared pieces that every tool uses.

Mirrors app.py, queries.py, constants.py, formatters.py and helpers.py in src/fairsharing_mcp/.
Important rule: this file never imports a tools file. Tools import app, never the other way
round, so Python can never get stuck in a circle of imports.
"""

import logging  # log messages go to stderr; stdout is reserved for MCP, so never use print()
import os

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from client import Client, FAIRsharingAuthError, FAIRsharingError

load_dotenv()  # read settings such as FAIRSHARING_API_KEY from a .env file

# The MCP server. Every tool attaches itself to it with @app.mcp.tool(...).
mcp = FastMCP("fairsharing_mini", instructions="Load a skill first. Only state what tools return.")

# Settings (constants.py and config.py in the real code)
MAX_PER_PAGE = 50
MAX_RELATIONSHIPS_SHOWN = int(os.getenv("FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS", "20"))

# GraphQL queries (queries.py in the real code). We ask for maintainers' id and username only,
# never their email address: that is private account data.
DETAILED_RECORD_QUERY = """
query ($id: ID!) {
  fairsharingRecord(id: $id) {
    id name registry status doi
    maintainers { id username }
    recordAssociations { recordAssocLabel linkedRecord { id name } }
  }
}"""
BASIC_RECORD_QUERY = """
query ($id: ID!) { fairsharingRecord(id: $id) { id name registry status doi } }"""

_client = None  # created on first use, then shared by all tools (one cache, one rate limit)


def get_client():
    global _client
    if _client is None:
        api_key = os.getenv("FAIRSHARING_API_KEY")
        if not api_key:
            raise FAIRsharingError("Please set FAIRSHARING_API_KEY")
        _client = Client(api_key)
    return _client


def truncation_notice(shown, total, what, how_to_see_more):
    """When we show only part of a list, always say the true total and how to see the rest."""
    if shown >= total:
        return ""
    return f"_Showing {shown} of {total} {what}. {how_to_see_more}_"


async def fetch_record(record_id):
    """Get a record with the detailed query. If that fails, fall back to the basic query."""
    try:
        data = await get_client().query(DETAILED_RECORD_QUERY, {"id": record_id})
        return data["fairsharingRecord"]
    except FAIRsharingAuthError:
        raise  # a wrong API key must be reported, not hidden behind the fallback
    except FAIRsharingError:
        logging.warning("Detailed query failed for record %s; trying the basic one", record_id)

    try:
        data = await get_client().query(BASIC_RECORD_QUERY, {"id": record_id})
    except FAIRsharingError:
        return None  # neither query worked: most likely the record does not exist
    record = data["fairsharingRecord"]
    if record is not None:
        record["partial"] = True  # some fields are missing, and the tool will say so
    return record
