"""fairsharing_ask: answer a whole question with our own agent (for Copilot Studio etc.).

Some MCP clients (e.g. Microsoft Copilot Studio) cannot load skills and drive 100 tools
well. This tool lets them hand over the whole question: an OpenAI Agents SDK agent runs
inside this server, loads the bundled skills, calls this server's tools in-process (one
shared cache and one 5 req/s budget towards FAIRsharing) and returns a finished answer.

Off by default because every call spends the operator's LLM key. Enable with
FAIRSHARING_ASK_ENABLED=true plus OPENAI_API_KEY (and OPENAI_BASE_URL / LLM_MODEL for a
proxy such as Lagrange). Requires the ``openai-agents`` package.

Settings (env):
  FAIRSHARING_ASK_TIMEOUT_SECONDS  default 100; Copilot Studio's tool timeout is 120 s
  FAIRSHARING_ASK_MAX_CONCURRENCY  default 2; extra calls wait for a free slot
  FAIRSHARING_ASK_MAX_TURNS        default 30, as in the chat
Every call is logged (seconds, model calls, tokens, skills loaded) for cost monitoring.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Annotated, Any

from mcp.types import ToolAnnotations
from pydantic import Field

from fairsharing_mcp import app
from fairsharing_mcp.app import FAIRSHARING_INSTRUCTIONS
from fairsharing_mcp.skill_library import (
    CORE_TOOLS,
    get_skill,
    load_skills,
    skill_text,
    skills_index,
)

logger = logging.getLogger(__name__)

ASK_TOOL_NAME = "fairsharing_ask"
MAX_QUESTION_CHARS = 4000
# Tools the inner agent never sees: itself (no recursion) and the skill tools it gets
# through load_skill instead.
_HIDDEN = frozenset({ASK_TOOL_NAME, "fairsharing_list_skills", "fairsharing_get_skill"})

ANSWER_FORMAT = """
## Answer format (your answer is relayed by another assistant)
Another AI assistant will pass your answer on to the user, possibly rephrased. Make it
survive that: start with a one- or two-sentence direct answer, then the supporting table or
list, then caveats (scope, partial data, deprecated records, estimates). Link every record
with the FAIRsharing URL returned by the tools. Do not ask the user follow-up questions; if
the question is ambiguous, state the interpretation you used and answer it.
"""


def ask_enabled() -> bool:
    return os.environ.get("FAIRSHARING_ASK_ENABLED", "").strip().lower() in ("1", "true", "yes")


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.environ.get(name, default))))
    except ValueError:
        return default


def _content_to_text(result: Any) -> str:
    """Flatten FastMCP.call_tool output (content blocks, tuple or dict) to text."""
    if isinstance(result, tuple):
        result = result[0]
    if isinstance(result, dict):
        return json.dumps(result)
    parts = []
    for block in result or []:
        text = getattr(block, "text", None)
        parts.append(text if text is not None else str(block))
    return "\n".join(parts)


class _AskRun:
    """State for one question: which skills are loaded, hence which tools are visible."""

    def __init__(self) -> None:
        self.loaded: list[str] = []

    def visible(self, name: str) -> bool:
        if name in _HIDDEN:
            return False
        if name in CORE_TOOLS:
            return True
        return any(name in load_skills()[s].tools for s in self.loaded)


async def _build_agent(run: _AskRun):
    from agents import Agent, FunctionTool, OpenAIResponsesModel, function_tool
    from openai import AsyncOpenAI

    async def make_tool(tool) -> FunctionTool:
        async def invoke(ctx, args_json: str, _name: str = tool.name) -> str:
            if not run.visible(_name):
                return f"Tool {_name} is not available; load the matching skill first."
            try:
                args = json.loads(args_json) if args_json else {}
                return _content_to_text(await app.mcp.call_tool(_name, args))
            except Exception as exc:  # returned to the model, which can correct its call
                return f"Error calling {_name}: {exc}"

        return FunctionTool(
            name=tool.name,
            description=tool.description or "",
            params_json_schema=tool.inputSchema,
            on_invoke_tool=invoke,
            strict_json_schema=False,
            is_enabled=lambda ctx, agent, _name=tool.name: run.visible(_name),
        )

    @function_tool
    def load_skill(name: str) -> str:
        """Load a skill (expert playbook) by name and return its instructions.

        Args:
            name: One of the skill names listed in the Skills section of your instructions.
        """
        skill = get_skill(name)
        if skill is None:
            return f"Unknown skill '{name}'. Available: {', '.join(load_skills())}"
        if skill.name not in run.loaded:
            run.loaded.append(skill.name)
        return skill_text(skill)

    mcp_tools = [t for t in await app.mcp.list_tools() if t.name not in _HIDDEN]
    tools = [load_skill] + [await make_tool(t) for t in mcp_tools]
    client = AsyncOpenAI(
        api_key=os.environ.get("OPENAI_API_KEY"),
        base_url=os.environ.get("OPENAI_BASE_URL") or None,
    )
    model = OpenAIResponsesModel(
        model=os.environ.get("LLM_MODEL", "openai/chat-latest"), openai_client=client
    )
    instructions = FAIRSHARING_INSTRUCTIONS + "\n" + skills_index(slim=True) + ANSWER_FORMAT
    return Agent(name="FAIRsharing Ask", instructions=instructions, model=model, tools=tools)


_semaphore: asyncio.Semaphore | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(_int_env("FAIRSHARING_ASK_MAX_CONCURRENCY", 2, 1, 16))
    return _semaphore


async def fairsharing_ask(
    question: Annotated[
        str,
        Field(
            min_length=3,
            max_length=MAX_QUESTION_CHARS,
            description="The user's question about FAIRsharing, in their own words",
        ),
    ],
) -> str:
    """Answer a complete question about FAIRsharing and return a finished, sourced answer.

    Use this when you want FAIRsharing's own expert agent to do the whole job: it picks
    the right playbooks, runs the lookups (records, policies, standards, databases,
    maintainers, counts) and returns a direct answer, supporting table and caveats with
    record links. Pass the user's question as asked; include any constraints (funder,
    subject, country). Takes 10-100 seconds.
    """
    if not os.environ.get("OPENAI_API_KEY"):
        return "fairsharing_ask is not configured on this server (no LLM key)."
    from agents import Runner, set_tracing_disabled

    set_tracing_disabled(True)
    timeout = _int_env("FAIRSHARING_ASK_TIMEOUT_SECONDS", 100, 10, 600)
    max_turns = _int_env("FAIRSHARING_ASK_MAX_TURNS", 30, 3, 60)
    run = _AskRun()
    start = time.monotonic()
    usage = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}
    outcome = "ok"
    try:
        async with _get_semaphore():
            agent = await _build_agent(run)
            result = await asyncio.wait_for(
                Runner.run(agent, input=question, max_turns=max_turns), timeout=timeout
            )
        for resp in getattr(result, "raw_responses", []) or []:
            usage["model_calls"] += 1
            u = getattr(resp, "usage", None)
            usage["input_tokens"] += int(getattr(u, "input_tokens", 0) or 0)
            usage["output_tokens"] += int(getattr(u, "output_tokens", 0) or 0)
        return str(result.final_output)
    except (asyncio.TimeoutError, TimeoutError):
        outcome = "timeout"
        return (
            f"The question could not be answered within {timeout} seconds. Ask a narrower "
            "question (one policy, subject or collection at a time) or split it into parts."
        )
    except Exception as exc:
        outcome = f"error: {type(exc).__name__}"
        logger.exception("fairsharing_ask failed")
        return f"fairsharing_ask failed: {type(exc).__name__}. Try again or rephrase."
    finally:
        logger.info(
            "fairsharing_ask %s in %.1fs: %d model calls, %d input / %d output tokens, skills %s",
            outcome,
            time.monotonic() - start,
            usage["model_calls"],
            usage["input_tokens"],
            usage["output_tokens"],
            run.loaded,
        )


def register() -> bool:
    """Register fairsharing_ask if enabled and openai-agents is installed."""
    if not ask_enabled():
        return False
    try:
        import agents  # noqa: F401
    except ImportError:
        logger.error("FAIRSHARING_ASK_ENABLED is set but openai-agents is not installed")
        return False
    app.mcp.tool(
        name=ASK_TOOL_NAME,
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=False, openWorldHint=True),
    )(fairsharing_ask)
    return True


register()
