"""The starting point: run this file to start the server.

Mirrors server.py, serve.py and tools/skills.py. Two ways to run it:
    uv run serve.py                                -> stdio: an AI app starts us and talks to us
    MCP_TRANSPORT=streamable-http uv run serve.py  -> a web server at http://localhost:8000/mcp
"""

import hmac
import os
from pathlib import Path

import uvicorn
from pydantic import Field

import analysis  # noqa: F401  Importing a tools file is what registers its tools.
import app
import tools  # noqa: F401

SKILLS_FOLDER = Path(__file__).parent / "skills"


@app.mcp.tool(name="fairsharing_get_skill")
async def get_skill(name: str = Field("", pattern="^[a-z0-9-]*$")) -> str:
    """Expert playbooks. Call with no name to list them, then load the one that fits."""
    skill_file = SKILLS_FOLDER / name / "SKILL.md"
    if name and skill_file.exists():
        return skill_file.read_text()

    lines = ["Available skills:"]
    for skill_file in sorted(SKILLS_FOLDER.glob("*/SKILL.md")):
        for line in skill_file.read_text().splitlines():
            if line.startswith("description:"):
                description = line.removeprefix("description:").strip()
                lines.append(f"- {skill_file.parent.name}: {description}")
    return "\n".join(lines)


class ApiKeyCheck:
    """Stands in front of the web endpoint and turns away requests without a valid key.

    It "fails closed": if MCP_API_KEYS is empty, nobody gets in.
    """

    def __init__(self, mcp_web_app):
        self.mcp_web_app = mcp_web_app
        self.allowed_keys = os.getenv("MCP_API_KEYS", "").split(",")
        self.turned_off = os.getenv("MCP_AUTH_DISABLED") == "true"  # for local development only

    def is_allowed(self, key):
        for allowed_key in self.allowed_keys:
            # compare_digest takes the same time whether the key is right or wrong, so nobody
            # can guess a key letter by letter by timing our answers.
            if allowed_key and hmac.compare_digest(key.encode(), allowed_key.encode()):
                return True
        return False

    async def __call__(self, scope, receive, send):  # the web server calls this for each request
        headers = {}
        for name, value in scope.get("headers", []):
            headers[name.decode().lower()] = value.decode()
        key = headers.get("x-api-key", "")

        if self.turned_off or scope["type"] != "http" or self.is_allowed(key):
            await self.mcp_web_app(scope, receive, send)  # let the request through
            return
        await send({"type": "http.response.start", "status": 401, "headers": []})
        await send({"type": "http.response.body", "body": b"Missing or invalid API key"})


if __name__ == "__main__":
    if os.getenv("MCP_TRANSPORT") == "streamable-http":
        web_app = ApiKeyCheck(app.mcp.streamable_http_app())
        uvicorn.run(web_app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
    else:
        app.mcp.run()  # stdio: messages travel over stdin/stdout, which is why we never print()
