"""Deployment launcher: serve the Streamlit chat UI and the MCP endpoint from one command.

``fairsharing-serve`` (or ``python -m fairsharing_mcp.serve``) picks a mode from
``DEPLOY_MODE``:

- ``both`` (default): one HTTP port serves the MCP endpoint at ``/mcp`` and the
  Streamlit chat UI at every other path. Streamlit runs as a supervised child
  process on a loopback port; this process reverse-proxies to it (HTTP and
  WebSocket). The chat connects to this same ``/mcp`` endpoint, so all users
  share one FAIRsharing client, cache and rate limit.
- ``mcp``: only the MCP endpoint (what ``MCP_TRANSPORT=streamable-http`` used to do).

In every mode that serves ``/mcp`` the endpoint requires an API key (``X-API-Key``
header or ``Authorization: Bearer``) listed in ``MCP_API_KEYS``. With no key set it
refuses every request; ``MCP_AUTH_DISABLED=true`` opens it for local development.
- ``ui``: only the Streamlit chat, which spawns its own stdio MCP server per
  session (the previous default).

An Azure App Service exposes a single port, which is why ``both`` multiplexes
on one port instead of running two servers side by side.

This module never imports Streamlit or ``clients/``: the UI is launched as a
separate process, so the MCP server keeps no dependency on the demo clients.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import secrets
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]

DEPLOY_MODES = ("both", "mcp", "ui")
MCP_PATH = "/mcp"
API_KEY_HEADER = "x-api-key"

# Hop-by-hop headers (RFC 9110 §7.6.1) are connection-specific and must not be
# forwarded by a proxy. content-length is recomputed by the server on the way back.
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def get_deploy_mode() -> str:
    """Return DEPLOY_MODE (default ``both``); raise ValueError on an unknown value."""
    mode = (os.getenv("DEPLOY_MODE") or "both").strip().lower()
    if mode not in DEPLOY_MODES:
        raise ValueError(f"DEPLOY_MODE must be one of {', '.join(DEPLOY_MODES)}; got {mode!r}")
    return mode


def get_port() -> int:
    """Public port: PORT, then WEBSITES_PORT (Azure App Service), then 8000."""
    return int(os.getenv("PORT") or os.getenv("WEBSITES_PORT") or "8000")


def get_ui_port() -> int:
    """Loopback port for the Streamlit child process in ``both`` mode."""
    return int(os.getenv("UI_INTERNAL_PORT", "8501"))


def find_ui_app() -> Path | None:
    """Locate clients/app.py: FAIRSHARING_UI_APP, APP_DIR, the CWD, then the source tree."""
    candidates = []
    if os.getenv("FAIRSHARING_UI_APP"):
        candidates.append(Path(os.environ["FAIRSHARING_UI_APP"]))
    if os.getenv("APP_DIR"):
        candidates.append(Path(os.environ["APP_DIR"]) / "clients" / "app.py")
    candidates.append(Path.cwd() / "clients" / "app.py")
    # Editable/source installs: src/fairsharing_mcp/serve.py -> repo root.
    candidates.append(Path(__file__).resolve().parents[2] / "clients" / "app.py")
    for path in candidates:
        if path.is_file():
            return path
    return None


def streamlit_command(app_path: Path, address: str, port: int) -> list[str]:
    return [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app_path),
        "--server.port",
        str(port),
        "--server.address",
        address,
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
    ]


# ---------------------------------------------------------------------------
# API-key authentication for /mcp
# ---------------------------------------------------------------------------


def get_api_keys() -> list[str]:
    """Accepted keys from MCP_API_KEYS (comma-separated, so a key can be rotated
    without downtime: add the new key, update clients, then remove the old one)."""
    return [k.strip() for k in os.getenv("MCP_API_KEYS", "").split(",") if k.strip()]


def auth_disabled() -> bool:
    """MCP_AUTH_DISABLED=true opens /mcp to anyone. For local development only."""
    return os.getenv("MCP_AUTH_DISABLED", "").strip().lower() in ("1", "true", "yes")


def presented_key(headers: dict[str, str]) -> str | None:
    """The key a request carries: ``X-API-Key: <key>`` or ``Authorization: Bearer <key>``."""
    if headers.get(API_KEY_HEADER):
        return headers[API_KEY_HEADER].strip()
    scheme, _, token = headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    return None


class ApiKeyAuth:
    """ASGI middleware: reject HTTP requests without a valid API key (401).

    Fails closed: with no keys configured every request is refused, unless
    MCP_AUTH_DISABLED is set. Lifespan events pass through untouched.
    """

    def __init__(self, app, keys: list[str], disabled: bool = False):
        self.app = app
        self.keys = [k.encode() for k in keys]
        self.disabled = disabled

    def _valid(self, key: str | None) -> bool:
        if not key:
            return False
        candidate = key.encode()
        # Compare against every key in constant time (no early exit).
        return any([hmac.compare_digest(candidate, k) for k in self.keys])

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.disabled or scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        if self._valid(presented_key(headers)):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        message = (
            "Missing or invalid API key. Send it in the X-API-Key header."
            if self.keys
            else "This MCP server has no API key configured (set MCP_API_KEYS)."
        )
        body = json.dumps({"error": "unauthorized", "message": message}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})


def log_auth_state(keys: list[str], disabled: bool) -> None:
    if disabled:
        logger.warning("MCP_AUTH_DISABLED is set: /mcp is open to anyone. Local development only.")
    elif not keys:
        logger.error(
            "MCP_API_KEYS is not set: every request to /mcp will be refused with 401. "
            "Set MCP_API_KEYS (or MCP_AUTH_DISABLED=true for local development)."
        )
    else:
        logger.info("/mcp requires an API key (%d key(s) configured)", len(keys))


def secured_mcp_app(extra_keys: list[str] | None = None):
    """FastMCP's streamable-HTTP app behind ApiKeyAuth."""
    from fairsharing_mcp.app import mcp

    keys = get_api_keys()
    disabled = auth_disabled()
    log_auth_state(keys, disabled)
    inner = mcp.streamable_http_app()
    return inner, ApiKeyAuth(inner, keys + list(extra_keys or []), disabled)


def run_mcp_http(port: int) -> None:
    """Serve only the MCP endpoint over streamable HTTP, behind the API-key check."""
    import uvicorn

    import fairsharing_mcp.tools  # noqa: F401 - registers the tools

    configure_mcp_http("0.0.0.0", port)
    _, app = secured_mcp_app()
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info", proxy_headers=True)


def configure_mcp_http(host: str, port: int) -> None:
    """Apply the HTTP settings app.py uses for streamable-http, whatever MCP_TRANSPORT says.

    DNS-rebinding protection stays off as in the existing HTTP deployment: the
    service is reached through Azure's front end under several host names.
    """
    from mcp.server.fastmcp.server import TransportSecuritySettings

    from fairsharing_mcp.app import mcp

    mcp.settings.host = host
    mcp.settings.port = port
    mcp.settings.transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=False
    )


# ---------------------------------------------------------------------------
# Reverse proxy (HTTP + WebSocket) to the Streamlit child
# ---------------------------------------------------------------------------


def origin_allowed(headers: dict[str, str]) -> bool:
    """Same-origin check for proxied WebSockets (mirrors Streamlit's default).

    The proxy connects to Streamlit from loopback, so Streamlit can no longer
    see the browser's Origin/Host pair; this check keeps cross-site WebSocket
    hijacking blocked. A missing Origin (non-browser client) is allowed, as in
    Streamlit.
    """
    origin = headers.get("origin")
    if not origin:
        return True
    host = headers.get("x-forwarded-host") or headers.get("host") or ""
    host = host.split(",")[0].strip().lower()
    return bool(host) and urlparse(origin).netloc.lower() == host


def _forward_headers(scope: Scope) -> list[tuple[str, str]]:
    out = []
    for raw_name, raw_value in scope.get("headers", []):
        name = raw_name.decode("latin-1").lower()
        if name in _HOP_BY_HOP or name == "content-length":
            continue
        out.append((name, raw_value.decode("latin-1")))
    client = scope.get("client")
    if client:
        out.append(("x-forwarded-for", client[0]))
    out.append(("x-forwarded-proto", scope.get("scheme", "http")))
    return out


_UNAVAILABLE_PAGE = b"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta http-equiv="refresh" content="5"><title>FAIRsharing Assistant</title></head>
<body style="font-family:sans-serif;max-width:40em;margin:4em auto">
<h1>FAIRsharing Assistant is starting&hellip;</h1>
<p>The chat interface is not available yet. This page retries every 5 seconds.</p>
<p>The MCP endpoint is served independently at <code>/mcp</code>.</p>
</body></html>"""


class StreamlitProxy:
    """ASGI app forwarding HTTP and WebSocket traffic to an upstream (Streamlit)."""

    def __init__(self, upstream: str, client: httpx.AsyncClient | None = None):
        self.upstream = upstream.rstrip("/")
        self.ws_upstream = "ws" + self.upstream[len("http") :]
        self._client = client

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            # No read timeout: Streamlit holds some requests open (e.g. health polls).
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(10.0, read=None), follow_redirects=False
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await self._http(scope, receive, send)
        elif scope["type"] == "websocket":
            await self._websocket(scope, receive, send)

    def _target(self, scope: Scope, base: str) -> str:
        path = scope.get("raw_path") or scope["path"].encode()
        url = base + path.decode("latin-1")
        if scope.get("query_string"):
            url += "?" + scope["query_string"].decode("latin-1")
        return url

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def body():
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                if chunk:
                    yield chunk
                if not message.get("more_body", False):
                    return

        method = scope["method"]
        request = self.client.build_request(
            method,
            self._target(scope, self.upstream),
            headers=_forward_headers(scope),
            content=body() if method not in ("GET", "HEAD", "OPTIONS") else None,
        )
        try:
            response = await self.client.send(request, stream=True)
        except httpx.TransportError as exc:
            logger.warning("Chat UI upstream unavailable: %s", exc)
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [
                        (b"content-type", b"text/html; charset=utf-8"),
                        (b"retry-after", b"5"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": _UNAVAILABLE_PAGE})
            return
        try:
            headers = [
                (k.encode("latin-1"), v.encode("latin-1"))
                for k, v in response.headers.multi_items()
                if k.lower() not in _HOP_BY_HOP and k.lower() != "content-length"
            ]
            await send(
                {"type": "http.response.start", "status": response.status_code, "headers": headers}
            )
            async for chunk in response.aiter_raw():
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b""})
        finally:
            await response.aclose()

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, InvalidHandshake

        first = await receive()  # websocket.connect
        if first["type"] != "websocket.connect":
            return
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        if not origin_allowed(headers):
            logger.warning("Rejected cross-origin WebSocket from %s", headers.get("origin"))
            await send({"type": "websocket.close", "code": 1008})
            return

        # Streamlit passes its XSRF token and session id through the subprotocol list,
        # so forward it verbatim; also forward cookies (the XSRF cookie lives there).
        subprotocols = [p.strip() for p in scope.get("subprotocols", []) if p.strip()]
        extra = [("cookie", headers["cookie"])] if "cookie" in headers else []
        extra.append(("x-forwarded-proto", "wss" if scope.get("scheme") == "wss" else "ws"))
        try:
            upstream = await connect(
                self._target(scope, self.ws_upstream),
                subprotocols=subprotocols or None,
                additional_headers=extra,
                # Same-origin from Streamlit's point of view; the browser's Origin was
                # already checked against its Host above.
                origin=self.upstream,
                max_size=None,
                open_timeout=10,
            )
        except (OSError, InvalidHandshake, asyncio.TimeoutError) as exc:
            logger.warning("Chat UI WebSocket upstream unavailable: %s", exc)
            await send({"type": "websocket.close", "code": 1013})  # try again later
            return

        await send({"type": "websocket.accept", "subprotocol": upstream.subprotocol})

        async def client_to_upstream():
            while True:
                message = await receive()
                if message["type"] == "websocket.disconnect":
                    return
                data = message.get("bytes")
                await upstream.send(data if data is not None else message.get("text", ""))

        async def upstream_to_client():
            with contextlib.suppress(ConnectionClosed):
                async for data in upstream:
                    if isinstance(data, bytes):
                        await send({"type": "websocket.send", "bytes": data})
                    else:
                        await send({"type": "websocket.send", "text": data})

        tasks = [
            asyncio.ensure_future(client_to_upstream()),
            asyncio.ensure_future(upstream_to_client()),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await upstream.close()
            with contextlib.suppress(Exception):
                await send({"type": "websocket.close", "code": 1000})


# ---------------------------------------------------------------------------
# Streamlit child-process supervisor
# ---------------------------------------------------------------------------


class ProcessSupervisor:
    """Run a command, restart it with backoff if it exits, stop it on shutdown."""

    def __init__(self, command: list[str], env: dict[str, str], cwd: str | None = None):
        self.command = command
        self.env = env
        self.cwd = cwd
        self._process: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None
        self._stopping = False

    async def _run(self) -> None:
        delay = 1.0
        while not self._stopping:
            logger.info("Starting chat UI: %s", " ".join(self.command))
            started = asyncio.get_running_loop().time()
            # stdout to stderr: never write to this process's stdout.
            self._process = await asyncio.create_subprocess_exec(
                *self.command, env=self.env, cwd=self.cwd, stdout=sys.stderr, stderr=sys.stderr
            )
            code = await self._process.wait()
            if self._stopping:
                return
            if asyncio.get_running_loop().time() - started > 60:
                delay = 1.0  # it ran fine for a while: restart promptly
            logger.error("Chat UI exited with code %s; restarting in %.0fs", code, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    def start(self) -> None:
        self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        self._stopping = True
        if self._process and self._process.returncode is None:
            self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=10)
            except asyncio.TimeoutError:
                self._process.kill()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task


# ---------------------------------------------------------------------------
# Combined app
# ---------------------------------------------------------------------------


def is_mcp_path(path: str) -> bool:
    return path == MCP_PATH or path.startswith(MCP_PATH + "/")


class CombinedApp:
    """ASGI dispatcher: /mcp -> MCP server, everything else -> chat UI proxy.

    Lifespan events go to the MCP app (it starts its session manager there) and
    also start/stop the optional supervisor for the UI process.
    """

    def __init__(
        self, mcp_app, ui_app, supervisor: ProcessSupervisor | None = None, lifespan_app=None
    ):
        self.mcp_app = mcp_app  # what /mcp requests reach (normally ApiKeyAuth-wrapped)
        self.ui_app = ui_app
        self.supervisor = supervisor
        # The Starlette app that owns the MCP session-manager lifespan.
        self.lifespan_app = lifespan_app if lifespan_app is not None else mcp_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
        elif is_mcp_path(scope.get("path", "")):
            await self.mcp_app(scope, receive, send)
        else:
            await self.ui_app(scope, receive, send)

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        message = await receive()
        assert message["type"] == "lifespan.startup"
        try:
            async with contextlib.AsyncExitStack() as stack:
                await stack.enter_async_context(
                    self.lifespan_app.router.lifespan_context(self.lifespan_app)
                )
                if self.supervisor:
                    self.supervisor.start()
                    stack.push_async_callback(self.supervisor.stop)
                if hasattr(self.ui_app, "aclose"):
                    stack.push_async_callback(self.ui_app.aclose)
                await send({"type": "lifespan.startup.complete"})
                message = await receive()  # lifespan.shutdown
        except Exception as exc:  # pragma: no cover - reported to the server
            logger.exception("Startup failed")
            await send({"type": "lifespan.startup.failed", "message": str(exc)})
            return
        await send({"type": "lifespan.shutdown.complete"})


def build_combined_app(port: int, ui_port: int, start_ui: bool = True) -> CombinedApp:
    """Build the ``both``-mode app. With start_ui=False the UI is assumed running."""

    configure_mcp_http("0.0.0.0", port)
    # The chat reaches /mcp over loopback with its own random key, generated per start
    # and never written anywhere, so the chat needs no configuration and external
    # callers still need one of the MCP_API_KEYS.
    internal_key = secrets.token_urlsafe(32)
    inner, mcp_app = secured_mcp_app(extra_keys=[internal_key])
    proxy = StreamlitProxy(f"http://127.0.0.1:{ui_port}")

    supervisor = None
    if start_ui:
        app_path = find_ui_app()
        if app_path is None:
            logger.error(
                "clients/app.py not found (set APP_DIR or FAIRSHARING_UI_APP): serving /mcp only"
            )
        else:
            env = dict(os.environ)
            # The chat uses this process's /mcp endpoint rather than spawning its own
            # stdio server per session: one shared cache and rate limit toward FAIRsharing.
            env["MCP_TRANSPORT"] = "streamable-http"
            env["MCP_SERVER_URL"] = f"http://127.0.0.1:{port}{MCP_PATH}"
            env["MCP_API_KEY"] = internal_key
            env.pop("DEPLOY_MODE", None)
            supervisor = ProcessSupervisor(
                streamlit_command(app_path, "127.0.0.1", ui_port),
                env=env,
                cwd=str(app_path.parent.parent),
            )
    return CombinedApp(mcp_app, proxy, supervisor, lifespan_app=inner)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        stream=sys.stderr,
    )
    # Load .env from the working directory (startup.sh cd's to the app folder) before
    # reading any setting. app.py's own load_dotenv() searches next to the installed
    # package, which misses the project's .env after a non-editable pip install.
    # Real environment variables always win over .env.
    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True))
    mode = get_deploy_mode()
    port = get_port()
    logger.info("FAIRsharing deploy mode=%s port=%s", mode, port)

    if mode == "ui":
        app_path = find_ui_app()
        if app_path is None:
            sys.exit("clients/app.py not found; set APP_DIR or FAIRSHARING_UI_APP")
        os.execv(sys.executable, streamlit_command(app_path, "0.0.0.0", port))

    if mode == "mcp":
        run_mcp_http(port)
        return

    import uvicorn

    import fairsharing_mcp.tools  # noqa: F401 - registers the tools

    app = build_combined_app(port, get_ui_port())
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info", proxy_headers=True)


if __name__ == "__main__":
    main()
