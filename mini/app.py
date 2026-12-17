"""Shared pieces every tool uses. Mirrors app.py, config.py, constants.py and formatters.py.

Rule: this file never imports a tools file. Tools import app, never the other way round, so
the imports can never go round in a circle.
"""

import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from client import Client

# The skill (a written playbook) goes into the server's instructions, which MCP clients read first.
SKILL = (Path(__file__).parent / "skills" / "registry-counting" / "SKILL.md").read_text()
mcp = FastMCP("fairsharing_mini", instructions="Only state what the tools return.\n\n" + SKILL)
MAX_PER_PAGE = 50  # list limits live in one place and feed both the tool schema and the code
MAX_RELATIONSHIPS = int(os.getenv("FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS", "20"))
_client = None


def get_client():
    """One client shared by every tool, so they share one cache and one rate limit."""
    global _client
    if _client is None:
        _client = Client(os.environ["FAIRSHARING_API_KEY"])
    return _client


def truncation_notice(shown, total, what, remedy):
    """A shortened list always states the true total and how to see the rest."""
    return f"_Showing {shown} of {total} {what}. {remedy}_" if shown < total else ""


def record_url(record):
    """Built from the DOI: a numeric id does not give the right web page."""
    return "https://fairsharing.org/" + record["doi"].split("/")[-1] if record.get("doi") else "(no web page yet)"
