"""The starting point. Mirrors server.py and serve.py.

    uv run --env-file ../.env serve.py      stdio: an AI app starts the server and talks to it
    MCP_TRANSPORT=streamable-http ...       a web server at http://localhost:8000/mcp
"""

import hmac
import os

import uvicorn

import app
import tools  # noqa: F401  importing a tools file is what registers its tools


class ApiKeyCheck:
    """Guards the web endpoint. It fails closed: with MCP_API_KEYS empty, nobody gets in."""

    def __init__(self, inner):
        self.inner, self.keys = inner, [key.encode() for key in os.getenv("MCP_API_KEYS", "").split(",") if key]

    async def __call__(self, scope, receive, send):
        headers = dict(scope.get("headers", []))  # accepts "X-API-Key: <key>" or "Authorization: Bearer <key>"
        key = headers.get(b"x-api-key") or headers.get(b"authorization", b"").removeprefix(b"Bearer ")
        if scope["type"] == "lifespan" or any(hmac.compare_digest(key, allowed) for allowed in self.keys):
            return await self.inner(scope, receive, send)  # compare_digest: timing cannot reveal a key
        await send({"type": "http.response.start", "status": 401, "headers": []})
        await send({"type": "http.response.body", "body": b"Missing or invalid API key"})


if __name__ == "__main__":
    if os.getenv("MCP_TRANSPORT") == "streamable-http":
        uvicorn.run(ApiKeyCheck(app.mcp.streamable_http_app()), host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
    else:
        app.mcp.run()  # stdio: messages travel over stdin and stdout, which is why we never print()
