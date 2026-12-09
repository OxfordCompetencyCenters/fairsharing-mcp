"""Configuration loading and validation for the LLM client."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class ClientConfig:
    """Immutable configuration for the LLM client."""

    fairsharing_api_key: str
    mcp_server_command: str
    mcp_server_args: list[str]
    mcp_transport: str
    mcp_server_url: str | None
    provider: str
    model: str
    openai_api_key: str | None
    openai_base_url: str | None
    anthropic_api_key: str | None
    conversation_log_dir: str
    # Sent as X-API-Key when connecting to an HTTP MCP server that requires one.
    mcp_api_key: str | None = None
    # "slim": core tools + tools unlocked by loaded skills (measured: same answer quality,
    # ~40% fewer tokens). "full": every MCP tool visible on every model call.
    chat_toolset: str = "slim"


def load_config() -> ClientConfig:
    """Load configuration from environment variables and .env file.

    Exits with a clear error message if required variables are missing.
    """
    # Load .env from project root (two levels up from this file, or cwd)
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if env_path.exists():
        load_dotenv(env_path)
    else:
        load_dotenv()  # try cwd

    fairsharing_api_key = os.environ.get("FAIRSHARING_API_KEY", "")
    if not fairsharing_api_key:
        print("Error: FAIRSHARING_API_KEY is required. Set it in .env or environment.", file=sys.stderr)
        sys.exit(1)

    provider = os.environ.get("LLM_PROVIDER", "openai").lower()
    # "openai/chat-latest" is the OpenAI latest-chat alias on the Lagrange endpoint
    # (OPENAI_BASE_URL); "gpt-5.3-chat-latest" is not served there and returns 404.
    model = os.environ.get("LLM_MODEL", "openai/chat-latest")

    mcp_server_command = os.environ.get("MCP_SERVER_COMMAND", "uv")
    raw_args = os.environ.get("MCP_SERVER_ARGS", "run,fairsharing-mcp")
    mcp_server_args = [a.strip() for a in raw_args.split(",") if a.strip()]

    mcp_transport = os.environ.get("MCP_TRANSPORT", "stdio").lower()
    mcp_server_url = os.environ.get("MCP_SERVER_URL")

    if mcp_transport == "streamable-http" and not mcp_server_url:
        print(
            "Error: MCP_SERVER_URL is required when MCP_TRANSPORT=streamable-http.",
            file=sys.stderr,
        )
        sys.exit(1)

    openai_api_key = os.environ.get("OPENAI_API_KEY")
    openai_base_url = os.environ.get("OPENAI_BASE_URL")
    anthropic_api_key = os.environ.get("ANTHROPIC_API_KEY")
    conversation_log_dir = os.environ.get("CONVERSATION_LOG_DIR", "")

    # Validate provider-specific keys
    if provider == "openai" and not openai_api_key:
        print("Error: OPENAI_API_KEY is required when LLM_PROVIDER=openai.", file=sys.stderr)
        sys.exit(1)
    elif provider == "anthropic" and not anthropic_api_key:
        print("Error: ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic.", file=sys.stderr)
        sys.exit(1)

    return ClientConfig(
        fairsharing_api_key=fairsharing_api_key,
        mcp_server_command=mcp_server_command,
        mcp_server_args=mcp_server_args,
        mcp_transport=mcp_transport,
        mcp_server_url=mcp_server_url,
        provider=provider,
        model=model,
        openai_api_key=openai_api_key,
        openai_base_url=openai_base_url,
        anthropic_api_key=anthropic_api_key,
        conversation_log_dir=conversation_log_dir,
        mcp_api_key=os.environ.get("MCP_API_KEY") or None,
        chat_toolset=_chat_toolset(),
    )


def _chat_toolset() -> str:
    value = (os.environ.get("CHAT_TOOLSET") or "slim").strip().lower()
    if value not in ("slim", "full"):
        print(f"Warning: CHAT_TOOLSET={value!r} is not 'slim' or 'full'; using 'slim'.", file=sys.stderr)
        return "slim"
    return value
