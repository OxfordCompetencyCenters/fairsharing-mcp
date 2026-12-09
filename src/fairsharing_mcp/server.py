"""FAIRsharing MCP Server entry point."""

import logging
import os

import fairsharing_mcp.tools  # noqa: F401 – triggers tool registration
from fairsharing_mcp.app import mcp

logger = logging.getLogger(__name__)


def main():
    """Run the FAIRsharing MCP server.

    Transport is controlled by MCP_TRANSPORT env var:
      - "stdio" (default) — local subprocess, used by Claude Desktop and Streamlit client
      - "streamable-http" — remote HTTP endpoint at /mcp, requiring an API key
        (MCP_API_KEYS; see fairsharing_mcp.serve)
    """
    transport = os.getenv("MCP_TRANSPORT", "stdio")
    logger.info("Starting FAIRsharing MCP server (transport=%s)...", transport)
    if transport == "streamable-http":
        # Same API-key check as fairsharing-serve: an HTTP endpoint is never left open.
        from fairsharing_mcp.serve import get_port, run_mcp_http

        run_mcp_http(int(os.getenv("FASTMCP_PORT") or get_port()))
        return
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
