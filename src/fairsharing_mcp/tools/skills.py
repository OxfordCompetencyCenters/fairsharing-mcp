"""Skill tools: let any MCP client discover and load the bundled playbooks."""

from __future__ import annotations

import json
from typing import Annotated

from mcp.types import ToolAnnotations
from pydantic import Field

from fairsharing_mcp import app
from fairsharing_mcp.skill_library import get_skill, load_skills, skill_text

_FORMAT = Annotated[
    str,
    Field(
        default="markdown",
        pattern="^(markdown|json)$",
        description="Output format: 'markdown' or 'json'",
    ),
]


@app.mcp.tool(
    name="fairsharing_list_skills",
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
)
async def list_skills(output_format: _FORMAT = "markdown") -> str:
    """List the expert playbooks (skills) for answering FAIRsharing questions well.

    Call this at the start of any non-trivial question (counting or filtering records,
    policies and DMPs, curation audits, evaluating or comparing resources), then load the
    matching skill with fairsharing_get_skill and follow it. Skills encode lessons from
    graded answers: stating scope and true totals, naming the records behind a flag,
    and never presenting this server's computed scores as FAIRsharing ratings.
    """
    skills = load_skills().values()
    if output_format == "json":
        return json.dumps(
            {
                "skills": [
                    {"name": s.name, "description": s.description, "tools": list(s.tools)}
                    for s in skills
                ]
            },
            indent=2,
        )
    lines = ["# FAIRsharing skills", ""]
    lines += [f"- **{s.name}**: {s.description}" for s in skills]
    lines += ["", "_Load one with fairsharing_get_skill(name=...)._"]
    return "\n".join(lines)


@app.mcp.tool(
    name="fairsharing_get_skill",
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
)
async def get_skill_tool(
    name: Annotated[
        str,
        Field(min_length=1, max_length=64, description="Skill name from fairsharing_list_skills"),
    ],
    output_format: _FORMAT = "markdown",
) -> str:
    """Load one skill (expert playbook) by name and return its instructions to follow."""
    skill = get_skill(name)
    if skill is None:
        available = ", ".join(load_skills())
        if output_format == "json":
            return json.dumps(
                {"error": f"Unknown skill '{name}'", "available": list(load_skills())}
            )
        return f"Unknown skill '{name}'. Available skills: {available}"
    if output_format == "json":
        return json.dumps(
            {
                "name": skill.name,
                "description": skill.description,
                "tools": list(skill.tools),
                "instructions": skill.body,
            },
            indent=2,
        )
    return f"# Skill: {skill.name}\n\n{skill_text(skill)}"
