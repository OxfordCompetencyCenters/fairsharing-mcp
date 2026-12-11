#!/bin/bash
# Azure App Service start command (also works locally: ./startup.sh).
#
# One command deploys both services on one port (default DEPLOY_MODE=both):
#   /       -> Streamlit chat UI (FAIRsharing Assistant)
#   /mcp    -> MCP endpoint for remote MCP clients
# Pin a single service with the DEPLOY_MODE app setting:
#   DEPLOY_MODE=mcp  -> MCP endpoint only (what MCP_TRANSPORT=streamable-http used to do)
#   DEPLOY_MODE=ui   -> chat UI only, with a per-session stdio MCP server (old default)
# See fairsharing_mcp/serve.py.

# Find the app directory (Oryx may extract to /tmp/ or keep in /home/site/wwwroot/)
APP_DIR="/home/site/wwwroot"
[ -f "$APP_DIR/requirements.txt" ] || APP_DIR="$(pwd)"
export APP_DIR

pip install -r "$APP_DIR/requirements.txt" 2>/dev/null || true
pip install --no-cache-dir "$APP_DIR/"

echo "DEPLOY_MODE=${DEPLOY_MODE:-both} PORT=${PORT:-${WEBSITES_PORT:-8000}}"

cd "$APP_DIR" || exit 1
exec python -m fairsharing_mcp.serve
