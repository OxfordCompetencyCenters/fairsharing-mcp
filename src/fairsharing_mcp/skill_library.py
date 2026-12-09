"""Skills: on-demand playbooks for answering FAIRsharing questions well.

Each skill is a ``skills/<name>/SKILL.md`` file in the open Agent Skills format
(agentskills.io): YAML-style front matter with ``name``, ``description`` and an optional
space-separated ``allowed-tools`` list, followed by the playbook in Markdown.

Skills are delivered the portable way, so they work with any model and any MCP client:
a short index (name + description) is always visible, and the body is loaded only when a
question needs it. The OpenAI shell/skills tool is not used because the deployment's LLM
endpoint does not pass it through.

The skill files are the single source of procedural guidance; the server exposes them via
``fairsharing_list_skills`` / ``fairsharing_get_skill`` and the chat client loads them
directly (``clients/providers/openai_agents.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent / "skills"

# Tools always visible in the chat's "slim" tool set. Measured on the 15-question pilot
# (2026-12-09): these covered ~90% of calls; loading a skill adds its allowed-tools.
CORE_TOOLS: frozenset[str] = frozenset(
    {
        "fairsharing_search_records",
        "fairsharing_count_records",
        "fairsharing_get_record",
        "fairsharing_get_records_batch",
        "fairsharing_list_associations",
        "fairsharing_get_policy_details",
        "fairsharing_resolve_identifier",
        "fairsharing_search_by_doi",
        "fairsharing_get_collection_contents",
        "fairsharing_explain_fairsharing",
    }
)

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)
_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    tools: tuple[str, ...] = field(default_factory=tuple)


def parse_skill(path: Path) -> Skill:
    """Parse one SKILL.md. Raises ValueError on malformed files."""
    m = _FRONT_MATTER.match(path.read_text(encoding="utf-8"))
    if not m:
        raise ValueError(f"{path}: missing '---' front matter")
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta[key.strip()] = value.strip()
    name = meta.get("name", "")
    if not _NAME.match(name) or name != path.parent.name:
        raise ValueError(f"{path}: name '{name}' must be kebab-case and match its folder")
    if not meta.get("description"):
        raise ValueError(f"{path}: description is required")
    return Skill(
        name=name,
        description=meta["description"],
        body=m.group(2).strip(),
        tools=tuple(meta.get("allowed-tools", "").split()),
    )


@lru_cache(maxsize=1)
def load_skills() -> dict[str, Skill]:
    """All bundled skills, keyed by name, in name order."""
    skills = [parse_skill(p) for p in sorted(SKILLS_DIR.glob("*/SKILL.md"))]
    return {s.name: s for s in skills}


def get_skill(name: str) -> Skill | None:
    return load_skills().get(name.strip().lower())


def skills_index(slim: bool = False) -> str:
    """The always-visible part: when to load which skill."""
    lines = [
        "## Skills (load before answering)",
        "You have expert playbooks called skills. Before you start answering, check this "
        "list; if a skill's description matches the question, load it FIRST and follow it. "
        "Load every skill that applies (a DMP question about deprecated repositories needs "
        "both policy-dmp and curation-audit). Skills encode lessons from graded answers, so "
        "following them matters more than speed.",
    ]
    if slim:
        lines.append(
            "Only a core set of tools is visible at the start; loading a skill also makes "
            "its specialist tools available."
        )
    lines.append("")
    lines.extend(f"- **{s.name}**: {s.description}" for s in load_skills().values())
    return "\n".join(lines)


def skill_text(skill: Skill) -> str:
    """What a model receives when it loads a skill."""
    text = skill.body
    if skill.tools:
        text += "\n\nSpecialist tools for this skill: " + ", ".join(skill.tools)
    return text
