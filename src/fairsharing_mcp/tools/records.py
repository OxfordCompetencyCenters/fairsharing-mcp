"""FAIRsharing MCP tools — Individual record operations."""

import asyncio
import json
import logging
from collections import Counter
from typing import Annotated

from mcp.types import ToolAnnotations
from pydantic import Field

from fairsharing_mcp import app, config
from fairsharing_mcp.client import FAIRsharingAuthError, FAIRsharingError
from fairsharing_mcp.constants import (
    MAX_BATCH_RECORDS,
    MAX_USER_LOOKUP,
    MAX_USER_RECORDS_SHOWN,
)
from fairsharing_mcp.formatters import (
    LIST_ASSOCIATIONS_REMEDY,
    build_fairsharing_url,
    escape_md_table,
    extract_record_details,
    format_record_detail,
    format_record_summary,
    truncation_notice,
)
from fairsharing_mcp.graph_utils import GraphParseError, parse_graph
from fairsharing_mcp.helpers import matches_date_range
from fairsharing_mcp.queries import (
    GET_GRAPH_QUERY,
    GET_RECORD_QUERY,
    GET_RECORD_TYPES_QUERY,
    GET_RECORD_WITH_ASSOCIATIONS_QUERY,
    GET_USER_QUERY,
    SEARCH_RECORDS_QUERY,
)
from fairsharing_mcp.validation import validate_record_id

logger = logging.getLogger(__name__)


@app.mcp.tool(
    name="fairsharing_get_record",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def get_record(
    record_id: Annotated[int, Field(ge=1, description="FAIRsharing record ID")],
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """Get detailed information about a specific FAIRsharing record.

    Returns the record's basic fields, subjects, domains, taxonomies, countries,
    publications, licences (with relation type), user-defined tags, relationships,
    and these curated details:
      - organisations with relation type (maintains/funds/...), lead flag, ROR ID, grant
      - maintainers (count and user IDs/usernames; no emails)
      - support links (type, name, URL)
      - data access points / processes (access method e.g. REST, SPARQL; read/write)
      - associated tools
      - certifications and community badges
      - cross-references to other registries (e.g. re3data)
      - contacts (name, email, ORCID) and deprecation date/reason
    Both formats carry the same data. Empty categories are listed explicitly
    (markdown "Not recorded" line; [] in JSON), so an empty value means the
    record has none, not that it could not be retrieved.

    Args:
        record_id: The FAIRsharing record ID (integer)
        output_format: Output format: "markdown" (default) for human-readable output,
            "json" for machine-readable structured data suitable for programmatic chaining.

    Returns:
        Comprehensive record details as described above.
    """
    try:
        record_id = validate_record_id(record_id)
    except ValueError as e:
        return f"Validation error: {e}"

    client = app.get_client()

    try:
        data = await client.query(GET_RECORD_QUERY, {"id": record_id})
        record = data.get("fairsharingRecord")

        if not record:
            return f"No record found with ID {record_id}."

        if output_format == "json":
            _doi = record.get("doi")
            details = extract_record_details(record)

            # Associations used to be omitted from JSON entirely, which made the
            # machine-readable format strictly less informative than the markdown one.
            # They are included here but capped, because a single record can carry
            # 1,000+ associations; fairsharing_list_associations pages through them all.
            assoc_cap = config.get_display_limit("json_associations")
            raw_out = record.get("recordAssociations") or []
            raw_in = record.get("reverseRecordAssociations") or []

            def _assoc_json(assocs: list, key: str) -> list[dict]:
                capped = assocs[:assoc_cap] if assoc_cap else assocs
                rows = []
                for assoc in capped:
                    linked = assoc.get(key) or {}
                    linked_doi = linked.get("doi")
                    rows.append(
                        {
                            "id": linked.get("id"),
                            "name": linked.get("name"),
                            "abbreviation": linked.get("abbreviation", ""),
                            "registry": linked.get("registry"),
                            "type": linked.get("type"),
                            "status": linked.get("status", ""),
                            "fairsharing_url": build_fairsharing_url(linked_doi),
                            "label": assoc.get("recordAssocLabel", "related_to"),
                        }
                    )
                return rows

            assoc_truncated = bool(assoc_cap) and (
                len(raw_out) > assoc_cap or len(raw_in) > assoc_cap
            )

            # Return the raw API record data as structured JSON
            return json.dumps(
                {
                    "id": record.get("id"),
                    "name": record.get("name"),
                    "abbreviation": record.get("abbreviation"),
                    "registry": record.get("registry"),
                    "type": record.get("type"),
                    "status": record.get("status"),
                    "doi": _doi,
                    "fairsharing_url": build_fairsharing_url(_doi),
                    "homepage": record.get("homepage"),
                    "description": record.get("description"),
                    "created_at": record.get("createdAt"),
                    "updated_at": record.get("updatedAt"),
                    "is_approved": record.get("isApproved"),
                    "is_maintained": record.get("isMaintained"),
                    "is_recommended": record.get("isRecommended"),
                    "object_types": [
                        o.get("label")
                        for o in record.get("objectTypes") or []
                        if o.get("label") and o["label"] != "object type not found"
                    ],
                    "subjects": [
                        s.get("label") for s in record.get("subjects", []) if s.get("label")
                    ],
                    "domains": [
                        d.get("label") for d in record.get("domains", []) if d.get("label")
                    ],
                    "taxonomies": [
                        t.get("label") for t in record.get("taxonomies", []) if t.get("label")
                    ],
                    "countries": [
                        c.get("name") for c in record.get("countries", []) if c.get("name")
                    ],
                    "licence_links": [
                        {
                            "name": ll.get("licence", {}).get("name"),
                            "url": ll.get("licence", {}).get("url"),
                            "relation": ll.get("relation"),
                        }
                        for ll in record.get("licenceLinks", [])
                        if ll.get("licence")
                    ],
                    "publications": [
                        {
                            "title": p.get("title"),
                            "doi": p.get("doi"),
                            "year": p.get("year"),
                        }
                        for p in record.get("publications", [])
                    ],
                    "association_counts": {
                        "outgoing": len(raw_out),
                        "incoming": len(raw_in),
                    },
                    "record_associations": _assoc_json(raw_out, "linkedRecord"),
                    "reverse_record_associations": _assoc_json(raw_in, "fairsharingRecord"),
                    "associations_truncated": assoc_truncated,
                    "associations_note": (
                        f"Association lists capped at {assoc_cap} per direction. "
                        "Call fairsharing_list_associations for the complete, paginated set."
                        if assoc_truncated
                        else "Complete: all associations for this record are included above."
                    ),
                    # null = not fetched; 0 / [] = the record has none.
                    "maintainer_count": details["maintainer_count"],
                    "maintainer_ids": (
                        [m["id"] for m in details["maintainers"]]
                        if details["maintainer_count"] is not None
                        else None
                    ),
                    "maintainers": details["maintainers"],
                    "organisations": details["organisation_links"],
                    "user_defined_tags": details["user_defined_tags"],
                    "support_links": details["support_links"],
                    "access_points": details["access_points"],
                    "associated_tools": details["associated_tools"],
                    "certifications_and_badges": details["certifications_and_badges"],
                    "cross_references": details["cross_references"],
                    "contacts": details["contacts"],
                    "deprecation": details["deprecation"],
                    "year_creation": details["year_creation"],
                    "recorded_conditions": details["recorded_conditions"],
                },
                indent=2,
            )

        out = format_record_detail(record)
        if config.get_truncation_warning():
            n_out = len(record.get("recordAssociations") or [])
            n_in = len(record.get("reverseRecordAssociations") or [])
            shown = config.get_display_limit("associations")
            note = "\n\n_Nested lists (associations, subjects, publications) are truncated for display."
            if shown and (n_out > shown or n_in > shown):
                note += (
                    f" This record has {n_out} outgoing and {n_in} incoming associations;"
                    f" at most {shown} of each are shown above."
                    " Call `fairsharing_list_associations` to enumerate them all."
                )
            note += "_"
            out += note
        return out

    except FAIRsharingError as e:
        return f"Error fetching record: {e}"


@app.mcp.tool(
    name="fairsharing_list_associations",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def list_associations(
    record_id: Annotated[int, Field(ge=1, description="FAIRsharing record ID")],
    direction: Annotated[
        str,
        Field(
            default="outgoing",
            pattern="^(outgoing|incoming|both)$",
            description="Which associations to list: 'outgoing', 'incoming', or 'both'",
        ),
    ] = "outgoing",
    label: Annotated[
        list[str] | None,
        Field(
            default=None,
            description="Filter by relationship label, e.g. ['has_associated_metric', 'implements']",
        ),
    ] = None,
    registry: Annotated[
        list[str] | None,
        Field(default=None, description="Filter by the linked record's registry"),
    ] = None,
    page: Annotated[int, Field(default=1, ge=1, description="Page number")] = 1,
    per_page: Annotated[
        int, Field(default=50, ge=1, le=200, description="Results per page (max 200)")
    ] = 50,
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """List a record's associations completely, with exact labels and pagination.

    Use this when you need EVERY association for a record rather than a preview.
    `fairsharing_get_record` truncates its relationship lists for display, and the
    graph tools infer relationship types from edge colours, which cannot distinguish
    every label. This tool paginates over the authoritative `recordAssocLabel` values,
    so nothing is silently dropped and nothing is mislabelled.

    The response always reports `available_labels` — the full label breakdown for the
    chosen direction, computed before any filtering — so you can see everything that
    exists even while viewing a single page. Page through until `has_next_page` is
    false to enumerate the complete set.

    Args:
        record_id: The FAIRsharing record ID (integer)
        direction: "outgoing" (this record points to others), "incoming" (others point
            to this record), or "both". Outgoing and incoming are reported separately
            and never merged.
        label: Optional relationship-label filter, e.g. ["has_associated_metric"].
            Valid labels: implements, accepts, outputs, related_to, shares_code_with,
            shares_data_with, profiles, extends, deprecates, collects, recommends,
            part_of, measures_principle, has_associated_metric.
        registry: Optional filter on the linked record's registry (Standard, Database,
            Policy, Collection, FAIRassist)
        page: Page number (default 1)
        per_page: Results per page (default 50, max 200)
        output_format: "markdown" (default) or "json" for structured output

    Returns:
        A complete, paginated list of associations with labels, IDs and FAIRsharing URLs.
    """
    try:
        record_id = validate_record_id(record_id)
    except ValueError as e:
        return f"Validation error: {e}"

    client = app.get_client()

    try:
        data = await client.query(GET_RECORD_WITH_ASSOCIATIONS_QUERY, {"id": record_id})
        record = data.get("fairsharingRecord")

        if not record:
            return f"No record found with ID {record_id}."

        def _entries(assocs: list, key: str, direction_label: str) -> list[dict]:
            rows = []
            for assoc in assocs or []:
                linked = assoc.get(key) or {}
                linked_doi = linked.get("doi")
                rows.append(
                    {
                        "id": linked.get("id"),
                        "name": linked.get("name", "Unknown"),
                        "abbreviation": linked.get("abbreviation", ""),
                        "registry": linked.get("registry", "Unknown"),
                        "type": linked.get("type", ""),
                        "status": linked.get("status", ""),
                        "doi": linked_doi,
                        "fairsharing_url": build_fairsharing_url(linked_doi),
                        "label": assoc.get("recordAssocLabel", "related_to"),
                        "direction": direction_label,
                    }
                )
            return rows

        selected: list[dict] = []
        if direction in ("outgoing", "both"):
            selected += _entries(record.get("recordAssociations"), "linkedRecord", "outgoing")
        if direction in ("incoming", "both"):
            selected += _entries(
                record.get("reverseRecordAssociations"), "fairsharingRecord", "incoming"
            )

        # Breakdown over the unfiltered selection, so a caller on page 1 can still see
        # everything that exists. Reported per direction to avoid conflating the two.
        available_labels: dict[str, dict[str, int]] = {}
        for entry in selected:
            available_labels.setdefault(entry["direction"], {})
            bucket = available_labels[entry["direction"]]
            bucket[entry["label"]] = bucket.get(entry["label"], 0) + 1

        filtered = selected
        if label:
            wanted = {ll.lower() for ll in label}
            filtered = [e for e in filtered if str(e["label"]).lower() in wanted]
        if registry:
            wanted_reg = {r.lower() for r in registry}
            filtered = [e for e in filtered if str(e["registry"]).lower() in wanted_reg]

        total_count = len(filtered)
        total_pages = max(1, (total_count + per_page - 1) // per_page)
        start = (page - 1) * per_page
        page_items = filtered[start : start + per_page]
        has_next = page < total_pages

        name = record.get("name", "Unknown")

        if output_format == "json":
            return json.dumps(
                {
                    "record_id": record_id,
                    "name": name,
                    "registry": record.get("registry"),
                    "direction": direction,
                    "filters": {"label": label, "registry": registry},
                    "available_labels": available_labels,
                    "total_outgoing": len(record.get("recordAssociations") or []),
                    "total_incoming": len(record.get("reverseRecordAssociations") or []),
                    "total_count": total_count,
                    "page": page,
                    "per_page": per_page,
                    "total_pages": total_pages,
                    "has_next_page": has_next,
                    "returned": len(page_items),
                    "associations": page_items,
                },
                indent=2,
            )

        lines = [
            f"# Associations: {name} (ID: {record_id})",
            "",
            f"**Total outgoing:** {len(record.get('recordAssociations') or [])} | "
            f"**Total incoming:** {len(record.get('reverseRecordAssociations') or [])}",
            "",
        ]

        for dir_name in ("outgoing", "incoming"):
            if dir_name in available_labels:
                breakdown = ", ".join(
                    f"{k}={v}"
                    for k, v in sorted(available_labels[dir_name].items(), key=lambda x: -x[1])
                )
                lines.append(f"**All {dir_name} labels:** {breakdown}")
        lines.append("")

        if label or registry:
            applied = []
            if label:
                applied.append(f"label={label}")
            if registry:
                applied.append(f"registry={registry}")
            lines.append(f"_Filtered by {', '.join(applied)} → {total_count} matching._")
            lines.append("")

        if not page_items:
            lines.append("_No associations match on this page._")
            return "\n".join(lines)

        lines.append(f"## Results (page {page} of {total_pages})")
        lines.append("")
        lines.append("| # | Relationship | Record | Registry | Type | Status | ID |")
        lines.append("|---|---|---|---|---|---|---|")
        for i, e in enumerate(page_items, start=start + 1):
            display = e["name"]
            if e["abbreviation"]:
                display = f"{display} ({e['abbreviation']})"
            display = escape_md_table(display)
            if e["fairsharing_url"]:
                display = f"[{display}]({e['fairsharing_url']})"
            arrow = "→" if e["direction"] == "outgoing" else "←"
            lines.append(
                f"| {i} | {arrow} {escape_md_table(str(e['label']))} | {display} | "
                f"{escape_md_table(str(e['registry']))} | {escape_md_table(str(e['type']))} | "
                f"{escape_md_table(str(e['status']))} | {e['id']} |"
            )
        lines.append("")
        lines.append(
            f"_Showing {len(page_items)} of {total_count} "
            f"(page {page}/{total_pages})._"
            + (
                f" Call again with page={page + 1} for the rest."
                if has_next
                else " This is the last page — the list is complete."
            )
        )
        return "\n".join(lines)

    except FAIRsharingError as e:
        return f"Error fetching associations: {e}"


@app.mcp.tool(
    name="fairsharing_get_record_graph",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def get_record_graph(
    record_id: Annotated[int, Field(ge=1, description="FAIRsharing record ID")],
    summary_mode: Annotated[
        bool, Field(default=False, description="Return summary instead of full details")
    ] = False,
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """Get and analyze the knowledge graph around a record.

    Returns a structural analysis of the network: node counts by registry/type/status,
    hub nodes (most connected), edge distribution, and the record's direct neighbors.
    The graph can contain thousands of nodes and edges spanning multiple registries.

    Args:
        record_id: The FAIRsharing record ID (integer)
        summary_mode: If True, output is condensed (top 10 hubs, no full neighbor lists)
            to reduce context size for very large graphs. Use when graph has 500+ nodes.
        output_format: Output format: "markdown" (default) for human-readable output,
            "json" for machine-readable structured data suitable for programmatic chaining.

    Returns:
        Analyzed graph summary with hub nodes, distribution stats, and direct connections
    """
    try:
        record_id = validate_record_id(record_id)
    except ValueError as e:
        return f"Validation error: {e}"

    client = app.get_client()

    try:
        data = await client.query(GET_GRAPH_QUERY, {"id": record_id})
        graph_container = data.get("fairsharingGraph", {})
        graph_data = graph_container.get("data")

        if not graph_data:
            return f"No graph data available for record ID {record_id}."

        try:
            parsed = parse_graph(graph_data)
        except GraphParseError as e:
            return f"Error parsing graph data for record ID {record_id}: {e}"

        node_map = {
            k: {
                "label": n.label,
                "registry": n.registry,
                "record_type": n.record_type,
                "status": n.status,
            }
            for k, n in parsed.nodes.items()
        }
        graph_registry = (
            parsed.nodes.get(str(record_id)).registry
            if str(record_id) in parsed.nodes
            else "Unknown"
        )

        n_nodes = len(parsed.nodes)
        n_edges = len(parsed.edges)
        use_summary = summary_mode or (n_nodes > 500)

        if output_format == "json":
            # Build degree map for hub data
            node_degree: Counter = Counter()
            for s, t, _ in parsed.edges:
                node_degree[s] += 1
                node_degree[t] += 1

            source_key = str(record_id)
            direct_out = [
                {"target": t, "relationship": rel} for s, t, rel in parsed.edges if s == source_key
            ]
            direct_in = [
                {"source": s, "relationship": rel} for s, t, rel in parsed.edges if t == source_key
            ]

            return json.dumps(
                {
                    "record_id": record_id,
                    "name": parsed.name,
                    "registry": graph_registry,
                    "node_count": n_nodes,
                    "edge_count": n_edges,
                    "nodes": node_map,
                    "edges": [
                        {"source": s, "target": t, "relationship": rel}
                        for s, t, rel in parsed.edges
                    ],
                    "registry_distribution": dict(
                        Counter(n["registry"] for n in node_map.values())
                    ),
                    "record_type_distribution": dict(
                        Counter(n["record_type"] for n in node_map.values())
                    ),
                    "status_distribution": dict(Counter(n["status"] for n in node_map.values())),
                    "relationship_distribution": dict(Counter(rel for _, _, rel in parsed.edges)),
                    "top_hubs": [
                        {
                            "node_id": nid,
                            "label": node_map.get(nid, {}).get("label", nid),
                            "registry": node_map.get(nid, {}).get("registry", "?"),
                            "degree": deg,
                        }
                        for nid, deg in node_degree.most_common(20)
                    ],
                    "direct_connections": {
                        "outgoing": direct_out,
                        "incoming": direct_in,
                    },
                },
                indent=2,
            )

        lines = [
            f"# Knowledge Graph: {parsed.name}",
            f"**Registry:** {graph_registry}",
            f"**Network Size:** {n_nodes:,} nodes, {n_edges:,} edges",
            "",
        ]
        if use_summary:
            lines.append("_(Summary mode — condensed output for large graph.)_")
            lines.append("")

        # --- Registry distribution ---
        registries = Counter(n["registry"] for n in node_map.values())
        lines.append("## Node Distribution by Registry")
        for reg, count in registries.most_common():
            lines.append(f"- **{reg.title()}:** {count:,}")
        lines.append("")

        # --- Record type distribution ---
        record_types = Counter(n["record_type"] for n in node_map.values())
        lines.append("## Node Distribution by Record Type")
        max_types = 5 if use_summary else 10
        for rt, count in record_types.most_common(max_types):
            lines.append(f"- **{rt}:** {count:,}")
        if len(record_types) > max_types:
            lines.append(
                truncation_notice(max_types, len(record_types), "record types", indent="- ")
            )
        lines.append("")

        # --- Status distribution ---
        statuses = Counter(n["status"] for n in node_map.values())
        lines.append("## Status Distribution")
        for st, count in statuses.most_common():
            lines.append(f"- **{st}:** {count:,}")
        lines.append("")

        # --- Edge distribution (relationship types) ---
        rel_meaning = {
            "implements": "database uses standard (implements)",
            "related_to": "standard-standard or cross-type (related_to)",
            "collects": "collection membership (collects)",
            "recommends": "policy references (recommends)",
            "extends": "extension (extends)",
            "deprecates": "deprecation/self",
            "shares_data_with": "shares data with",
            "other": "other relationship",
            "outputs": "outputs",
            "profiles": "profiles",
        }
        rel_counts = Counter(rel for _, _, rel in parsed.edges)
        lines.append("## Edge Distribution (Relationship Types)")
        for rel, count in rel_counts.most_common():
            meaning = rel_meaning.get(rel, rel)
            lines.append(f"- **{meaning}**: {count:,}")
        lines.append("")

        # --- Hub analysis ---
        node_degree: Counter = Counter()
        for s, t, _ in parsed.edges:
            node_degree[s] += 1
            node_degree[t] += 1

        hub_count = 10 if use_summary else 20
        lines.append(f"## Top {hub_count} Hub Nodes (Most Connected)")
        for node_id, degree in node_degree.most_common(hub_count):
            info = node_map.get(node_id, {})
            label = info.get("label", node_id)
            reg = info.get("registry", "?")
            lines.append(f"- **{label}** (ID: {node_id}, {reg}): {degree} connections")
        lines.append("")

        # --- Direct neighbors of the queried record ---
        source_key = str(record_id)
        direct_out = [(t, rel) for s, t, rel in parsed.edges if s == source_key]
        direct_in = [(s, rel) for s, t, rel in parsed.edges if t == source_key]

        if direct_out or direct_in:
            lines.append(f"## Direct Connections of Record {record_id}")
            lines.append(f"- **Outgoing edges:** {len(direct_out)}")
            lines.append(f"- **Incoming edges:** {len(direct_in)}")
            lines.append("")

            if not use_summary:
                if direct_out:
                    out_by_reg: dict[str, list] = {}
                    for target_key, _ in direct_out:
                        target_info = node_map.get(target_key, {})
                        reg = target_info.get("registry", "unknown")
                        out_by_reg.setdefault(reg, []).append(target_info.get("label", target_key))
                    lines.append("### Outgoing by Registry")
                    for reg in sorted(out_by_reg):
                        items = out_by_reg[reg]
                        lines.append(f"- **{reg.title()}** ({len(items)}): {', '.join(items[:10])}")
                        if len(items) > 10:
                            lines.append(
                                truncation_notice(
                                    10,
                                    len(items),
                                    "neighbours",
                                    remedy=LIST_ASSOCIATIONS_REMEDY,
                                    indent="  ",
                                )
                            )
                    lines.append("")

                if direct_in:
                    in_by_reg: dict[str, list] = {}
                    for source_key_in, _ in direct_in:
                        source_info = node_map.get(source_key_in, {})
                        reg = source_info.get("registry", "unknown")
                        in_by_reg.setdefault(reg, []).append(
                            source_info.get("label", source_key_in)
                        )
                    lines.append("### Incoming by Registry")
                    for reg in sorted(in_by_reg):
                        items = in_by_reg[reg]
                        lines.append(f"- **{reg.title()}** ({len(items)}): {', '.join(items[:10])}")
                        if len(items) > 10:
                            lines.append(
                                truncation_notice(
                                    10,
                                    len(items),
                                    "neighbours",
                                    remedy=LIST_ASSOCIATIONS_REMEDY,
                                    indent="  ",
                                )
                            )
                    lines.append("")
            else:
                lines.append("_(Use summary_mode=False for full neighbor lists.)_")
                lines.append("")

        return "\n".join(lines)

    except FAIRsharingError as e:
        return f"Error fetching graph: {e}"


@app.mcp.tool(
    name="fairsharing_get_record_types",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def get_record_types(
    bypass_cache: Annotated[
        bool, Field(default=False, description="Bypass response cache")
    ] = False,
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """Get all record types with descriptions.

    Record types are more specific classifications within each registry,
    such as "Knowledgebase", "Terminology artefact", "Model/format", etc.

    Args:
        bypass_cache: If True, fetch fresh data from the API (default: use 5-min cache).
        output_format: Output format: "markdown" (default) for human-readable output,
            "json" for machine-readable structured data suitable for programmatic chaining.

    Returns:
        List of record types organized by registry
    """
    client = app.get_client()

    try:
        data = await client.query(GET_RECORD_TYPES_QUERY, cache=not bypass_cache)
        result = data.get("recordTypes", {})
        record_types = result.get("records", [])

        if not record_types:
            return "No record type information available."

        # Group by registry
        by_registry: dict[str, list] = {}
        for rt in record_types:
            reg = rt.get("fairsharingRegistry", {})
            registry = reg.get("name", "Other") if reg else "Other"
            if registry not in by_registry:
                by_registry[registry] = []
            by_registry[registry].append(rt)

        if output_format == "json":
            return json.dumps(
                {
                    "record_types": [
                        {
                            "name": rt.get("name", "Unknown"),
                            "description": rt.get("description", ""),
                            "registry": (
                                rt.get("fairsharingRegistry", {}).get("name", "Other")
                                if rt.get("fairsharingRegistry")
                                else "Other"
                            ),
                        }
                        for rt in record_types
                    ],
                },
                indent=2,
            )

        lines = [
            "## FAIRsharing Record Types",
            "",
        ]

        for registry, types in sorted(by_registry.items()):
            lines.append(f"### {registry}")
            for rt in types:
                name = rt.get("name", "Unknown")
                desc = rt.get("description", "")
                lines.append(f"- **{name}**" + (f": {desc}" if desc else ""))
            lines.append("")

        return "\n".join(lines)

    except FAIRsharingError as e:
        return f"Error fetching record types: {e}"


@app.mcp.tool(
    name="fairsharing_filter_records_by_date",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def filter_records_by_date(
    query: Annotated[str, Field(default="*", max_length=500, description="Search query")] = "*",
    min_year: Annotated[
        int | None,
        Field(default=None, ge=1990, le=2030, description="Minimum creation year (inclusive)"),
    ] = None,
    max_year: Annotated[
        int | None,
        Field(default=None, ge=1990, le=2030, description="Maximum creation year (inclusive)"),
    ] = None,
    registry: Annotated[
        list[str] | None,
        Field(default=None, description="Registry filter (Standard, Database, Policy)"),
    ] = None,
    limit: Annotated[
        int, Field(default=10, ge=1, le=200, description="Maximum records to return")
    ] = 10,
    use_updated_at: Annotated[
        bool, Field(default=False, description="Use updatedAt instead of createdAt")
    ] = False,
    max_scan: Annotated[
        int | None, Field(default=None, ge=1, le=2000, description="Maximum records to scan")
    ] = None,
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """Filter records by creation or update year (client-side filtering).

    Since the API does not support date range queries, this tool searches
    for records and filters them locally. Scanning is best-effort up to
    max_scan records (default from FAIRSHARING_MAX_SCAN, typically 2000).

    Args:
        query: Search query (default: "*").
        min_year: Minimum year (inclusive).
        max_year: Maximum year (inclusive).
        registry: Optional filter (Standard, Database, Policy).
        limit: Max records to return (default: 10, max: 200).
        use_updated_at: If True, filter by 'updatedAt' instead of 'createdAt'.
        max_scan: Maximum records to scan (default: from env, cap from FAIRSHARING_MAX_SCAN).

    Returns:
        List of matching records with their dates.
    """
    client = app.get_client()

    # Validate years
    if min_year and max_year and min_year > max_year:
        return f"Error: min_year ({min_year}) cannot be greater than max_year ({max_year})."

    limit = min(max(1, limit), 200)
    _max_scan = config.get_max_scan()
    max_scan = min(max(50, max_scan or _max_scan), _max_scan)
    per_page = config.get_max_per_page()
    max_scan_pages = max_scan // per_page

    try:
        matches = []
        page = 1
        total_scanned = 0
        skipped_parse = 0

        while len(matches) < limit and page <= max_scan_pages:
            vars = {
                "q": query if query != "*" else None,
                "registry": registry,
                "page": page,
                "perPage": per_page,
            }

            data = await client.query(SEARCH_RECORDS_QUERY, vars)
            result = data.get("searchFairsharingRecords", {})
            records = result.get("records", [])

            if not records:
                break

            total_scanned += len(records)

            date_field = "updatedAt" if use_updated_at else "createdAt"
            for rec in records:
                date_str = rec.get(date_field)
                if not matches_date_range(date_str, min_year, max_year):
                    continue

                try:
                    year = int(date_str[:4])
                except (ValueError, IndexError):
                    skipped_parse += 1
                    continue

                matches.append(
                    {
                        "name": rec.get("name"),
                        "id": rec.get("id"),
                        "year": year,
                        "registry": rec.get("registry"),
                        "date_type": "Updated" if use_updated_at else "Created",
                    }
                )

                if len(matches) >= limit:
                    break

            page += 1

        # Count index matches for additional context
        date_field = "updatedAt" if use_updated_at else "createdAt"
        index_size = 0
        index_date_matches = 0
        if hasattr(client, "_date_index"):
            index_size = len(client._date_index)
            if index_size > 0 and (min_year is not None or max_year is not None):
                for _rid, dates in client._date_index.items():
                    if matches_date_range(dates.get(date_field), min_year, max_year):
                        index_date_matches += 1

        if output_format == "json":
            return json.dumps(
                {
                    "query": query,
                    "min_year": min_year,
                    "max_year": max_year,
                    "date_type": date_field,
                    "total_scanned": total_scanned,
                    "total_matches": len(matches),
                    "date_index_size": index_size,
                    "date_index_matches": index_date_matches,
                    "records": matches,
                },
                indent=2,
            )

        lines = [
            f"# Date Filter Results (Query: '{query}', Range: {min_year}-{max_year}, Type: {'Updated' if use_updated_at else 'Created'})",
            f"Evaluated {total_scanned} records, found {len(matches)} matches.",
            "",
            "| Year | Date Type | Record | Registry | ID |",
            "|------|-----------|--------|----------|----|",
        ]
        if config.get_truncation_warning() and total_scanned > 0:
            lines.insert(2, f"Scanned {total_scanned:,} records (scan limit: {max_scan:,}).")
            lines.insert(3, "")

        for m in matches:
            lines.append(
                f"| {m['year']} | {m['date_type']} | {m['name']} | {m['registry']} | {m['id']} |"
            )

        if not matches:
            lines.append(
                f"\n_No records matched the date criteria in the scanned sample ({total_scanned} records)._"
            )
        if skipped_parse > 0:
            lines.append("")
            lines.append(f"_Skipped {skipped_parse} records due to parse errors._")
        if config.get_truncation_warning() and total_scanned >= max_scan:
            lines.append("")
            lines.append(f"_Scan limited to {max_scan} records; more may exist._")
        if index_size > 0:
            lines.append("")
            lines.append(
                f"_Date index: {index_date_matches:,} of {index_size:,} indexed records "
                f"match the date range._"
            )

        return "\n".join(lines)

    except FAIRsharingError as e:
        return f"Error filtering by date: {e}"


@app.mcp.tool(
    name="fairsharing_get_records_batch",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def get_records_batch(
    record_ids: Annotated[
        list[int],
        Field(
            min_length=2,
            max_length=MAX_BATCH_RECORDS,
            description=f"List of 2-{MAX_BATCH_RECORDS} record IDs",
        ),
    ],
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """Fetch multiple records by ID in a single call.

    Retrieves records in parallel (chunked to avoid rate limit bursts)
    and returns them as a combined summary. Use this instead of calling
    get_record in a loop. Each record includes its maintainer count and
    maintainer user IDs, so this is the tool for "which of these records have
    maintainers?" — for more records than the record_ids maximum, call it
    repeatedly.

    Args:
        record_ids: FAIRsharing record IDs (maximum given in the parameter schema).
        output_format: "markdown" (default) or "json" for structured data.

    Returns:
        Combined record summaries or JSON array of record data, including
        maintainer_count and maintainer_ids per record.
    """
    if len(record_ids) < 2:
        return "Please provide at least 2 record IDs."
    if len(record_ids) > MAX_BATCH_RECORDS:
        return f"Please provide at most {MAX_BATCH_RECORDS} record IDs."

    client = app.get_client()
    results: list[dict | None] = []
    failed_ids: list[int] = []
    chunk_size = 5

    try:
        for i in range(0, len(record_ids), chunk_size):
            chunk = record_ids[i : i + chunk_size]
            chunk_data = await asyncio.gather(
                *[client.query(GET_RECORD_QUERY, {"id": rid}) for rid in chunk],
                return_exceptions=True,
            )
            for rid, data in zip(chunk, chunk_data):
                if isinstance(data, Exception):
                    logger.warning(f"Failed to fetch record {rid}: {data}")
                    failed_ids.append(rid)
                    results.append(None)
                else:
                    record = data.get("fairsharingRecord")
                    if record:
                        results.append(record)
                    else:
                        failed_ids.append(rid)
                        results.append(None)

        fetched = [r for r in results if r is not None]

        if not fetched:
            return "No records could be retrieved for the given IDs."

        if output_format == "json":
            json_records = []
            for record in fetched:
                _doi = record.get("doi")
                details = extract_record_details(record)
                json_records.append(
                    {
                        "id": record.get("id"),
                        "name": record.get("name"),
                        "abbreviation": record.get("abbreviation"),
                        "registry": record.get("registry"),
                        "type": record.get("type"),
                        "status": record.get("status"),
                        "doi": _doi,
                        "fairsharing_url": build_fairsharing_url(_doi),
                        "homepage": record.get("homepage"),
                        "description": record.get("description"),
                        "created_at": record.get("createdAt"),
                        "updated_at": record.get("updatedAt"),
                        "maintainer_count": details["maintainer_count"],
                        "maintainer_ids": (
                            [m["id"] for m in details["maintainers"]]
                            if details["maintainer_count"] is not None
                            else None
                        ),
                    }
                )
            return json.dumps({"records": json_records, "failed_ids": failed_ids}, indent=2)

        lines = [
            f"# Batch Record Retrieval ({len(fetched)} of {len(record_ids)} fetched)",
            "",
        ]
        if failed_ids:
            lines.append(
                f"**Warning:** Could not fetch {len(failed_ids)} record(s): "
                f"{', '.join(str(i) for i in failed_ids)}"
            )
            lines.append("")

        for record in fetched:
            lines.append(format_record_summary(record))
            lines.append("")

        return "\n".join(lines)

    except FAIRsharingError as e:
        return f"Error fetching records batch: {e}"


@app.mcp.tool(
    name="fairsharing_find_referencing_records",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def find_referencing_records(
    record_id: Annotated[int, Field(ge=1, description="FAIRsharing record ID")],
    relationship: Annotated[
        str | None, Field(default=None, description="Relationship type filter")
    ] = None,
    registry: Annotated[
        str | None, Field(default=None, description="Registry filter (Standard, Database, Policy)")
    ] = None,
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """Find records that reference (point to) a given record — reverse lookup.

    Answers questions like "which databases implement this standard?",
    "which policies recommend this database?", or "who collects this record?".

    Uses the record's reverse associations. For outgoing associations
    (what this record points to), use get_record instead.

    Args:
        record_id: The FAIRsharing record ID to look up.
        relationship: Optional filter by relationship label (case-insensitive
            substring match). Common labels include "implements", "recommends",
            "collects", "related to", "extends", "deprecates".
        registry: Optional filter by referencing record's registry
            ("Standard", "Database", "Policy", "Collection").
        output_format: "markdown" (default) or "json" for structured data.

    Returns:
        List of records that reference the target, grouped by relationship type.
    """
    try:
        record_id = validate_record_id(record_id)
    except ValueError as e:
        return f"Validation error: {e}"

    client = app.get_client()

    try:
        data = await client.query(GET_RECORD_WITH_ASSOCIATIONS_QUERY, {"id": record_id})
        record = data.get("fairsharingRecord")
        if not record:
            return f"No record found with ID {record_id}."

        reverse_assocs = record.get("reverseRecordAssociations") or []

        # Apply filters
        filtered = []
        for assoc in reverse_assocs:
            ref_record = assoc.get("fairsharingRecord") or {}
            label = assoc.get("recordAssocLabel") or ""

            if relationship and relationship.lower() not in label.lower():
                continue
            if registry and (ref_record.get("registry") or "").lower() != registry.lower():
                continue

            filtered.append(
                {
                    "id": ref_record.get("id"),
                    "name": ref_record.get("name", "Unknown"),
                    "abbreviation": ref_record.get("abbreviation", ""),
                    "registry": ref_record.get("registry", "Unknown"),
                    "type": ref_record.get("type", ""),
                    "status": ref_record.get("status", ""),
                    "relationship": label,
                }
            )

        record_name = record.get("name", f"Record {record_id}")

        if output_format == "json":
            return json.dumps(
                {
                    "record_id": record_id,
                    "record_name": record_name,
                    "total_reverse_associations": len(reverse_assocs),
                    "filtered_count": len(filtered),
                    "filters": {
                        "relationship": relationship,
                        "registry": registry,
                    },
                    "referencing_records": filtered,
                },
                indent=2,
            )

        # Markdown output grouped by relationship
        lines = [
            f"# Records Referencing: {record_name} (ID: {record_id})",
            "",
        ]

        filter_parts = []
        if relationship:
            filter_parts.append(f"relationship='{relationship}'")
        if registry:
            filter_parts.append(f"registry='{registry}'")
        if filter_parts:
            lines.append(f"**Filters:** {', '.join(filter_parts)}")

        lines.append(f"**Found:** {len(filtered)} of {len(reverse_assocs)} reverse associations")
        lines.append("")

        if not filtered:
            lines.append("_No matching reverse associations found._")
            return "\n".join(lines)

        # Group by relationship label
        by_rel: dict[str, list[dict]] = {}
        for item in filtered:
            rel = item["relationship"] or "Unknown"
            by_rel.setdefault(rel, []).append(item)

        for rel_label, items in sorted(by_rel.items()):
            lines.append(f"## {rel_label} ({len(items)})")
            lines.append("")
            lines.append("| Record | Registry | Type | Status | ID |")
            lines.append("|--------|----------|------|--------|----|")
            for item in items:
                name = escape_md_table(item["name"])
                abbr = item["abbreviation"]
                display = f"{name} ({abbr})" if abbr else name
                lines.append(
                    f"| {display} | {item['registry']} | "
                    f"{item['type']} | {item['status']} | {item['id']} |"
                )
            lines.append("")

        return "\n".join(lines)

    except FAIRsharingError as e:
        return f"Error fetching reverse associations: {e}"


@app.mcp.tool(
    name="fairsharing_resolve_identifier",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def resolve_identifier(
    identifier: Annotated[
        str,
        Field(
            min_length=1,
            max_length=500,
            description="FAIRsharing numeric ID, DOI (10.25504/FAIRsharing.xxx), or FAIRsharing URL",
        ),
    ],
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """Resolve any FAIRsharing identifier to its canonical URL, DOI, and numeric ID.

    Accepts any of the three identifier forms:
    - Numeric ID: e.g. "1398" or 1398
    - DOI: e.g. "10.25504/FAIRsharing.1943d4"
    - FAIRsharing URL: e.g. "https://fairsharing.org/FAIRsharing.1943d4"

    Makes one API call to validate the record exists and returns all three
    identifier forms plus basic record metadata.

    Args:
        identifier: A numeric ID, DOI, or FAIRsharing URL.
        output_format: "markdown" (default) or "json".

    Returns:
        The canonical FAIRsharing URL, DOI, and numeric ID for the record.
    """
    import re

    identifier = identifier.strip()
    record_id: int | None = None

    # Detect identifier type and extract numeric ID or DOI suffix for lookup
    # Form 1: plain integer ID
    if re.fullmatch(r"\d+", identifier):
        try:
            record_id = int(identifier)
        except ValueError:
            return f"Invalid numeric ID: {identifier}"

    # Form 2: FAIRsharing URL → extract DOI suffix, search by DOI text
    fs_match = re.match(r"https?://(?:www\.)?fairsharing\.org/(FAIRsharing\.\w+)", identifier)
    if fs_match:
        # Reconstruct full DOI for search
        identifier = f"10.25504/{fs_match.group(1)}"

    # Form 2b: numeric-ID URL, e.g. https://fairsharing.org/7162
    # Not a canonical citation form, but the site serves it and users paste it, so
    # resolving it is exactly this tool's job — returning the canonical URL for it.
    if record_id is None and not fs_match:
        num_url_match = re.match(
            r"https?://(?:www\.)?fairsharing\.org/(\d+)/?(?:[?#].*)?$", identifier
        )
        if num_url_match:
            record_id = int(num_url_match.group(1))

    # Form 3: DOI URL → strip to bare DOI
    doi_url_match = re.match(r"https?://doi\.org/(10\.\d+/.+)", identifier)
    if doi_url_match:
        identifier = doi_url_match.group(1)

    client = app.get_client()

    try:
        if record_id is not None:
            data = await client.query(GET_RECORD_QUERY, {"id": record_id})
            record = data.get("fairsharingRecord")
            if not record:
                return f"No record found with ID {record_id}."
        else:
            # Search by DOI text
            from fairsharing_mcp.queries import SEARCH_RECORDS_QUERY

            data = await client.query(
                SEARCH_RECORDS_QUERY, {"q": identifier, "page": 1, "perPage": 5}
            )
            result = data.get("searchFairsharingRecords", {})
            records = result.get("records", [])
            # Filter to exact DOI match
            ident_lower = identifier.lower()
            exact = [r for r in records if ident_lower in (r.get("doi") or "").lower()]
            if not exact:
                if output_format == "json":
                    return json.dumps(
                        {
                            "identifier": identifier,
                            "error": f"No record found matching '{identifier}'.",
                        },
                        indent=2,
                    )
                return f"No record found matching '{identifier}'."
            record = exact[0]

        rec_id = record.get("id")
        rec_doi = record.get("doi")
        fs_url = build_fairsharing_url(rec_doi)
        name = record.get("name", "Unknown")
        registry = record.get("registry", "")
        rec_type = record.get("type", "")
        status = record.get("status", "")

        if output_format == "json":
            return json.dumps(
                {
                    "id": rec_id,
                    "name": name,
                    "doi": rec_doi,
                    "fairsharing_url": fs_url,
                    "registry": registry,
                    "type": rec_type,
                    "status": status,
                },
                indent=2,
            )

        lines = [f"## Resolved: {name}", ""]
        if fs_url and rec_doi:
            suffix = rec_doi.split("FAIRsharing.", 1)[1]
            lines.append(f"- **FAIRsharing URL:** [FAIRsharing.{suffix}]({fs_url})")
            lines.append(f"- **DOI:** {rec_doi}")
        elif rec_doi:
            lines.append(f"- **DOI:** {rec_doi}")
        lines.append(f"- **Numeric ID:** {rec_id}")
        lines.append(f"- **Registry:** {registry} | **Type:** {rec_type}")
        lines.append(f"- **Status:** {status}")
        return "\n".join(lines)

    except FAIRsharingError as e:
        return f"Error resolving identifier: {e}"


@app.mcp.tool(
    name="fairsharing_get_users",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
async def get_users(
    user_ids: Annotated[
        list[int],
        Field(
            min_length=1,
            max_length=MAX_USER_LOOKUP,
            description=f"List of 1-{MAX_USER_LOOKUP} FAIRsharing user IDs",
        ),
    ],
    output_format: Annotated[
        str,
        Field(
            default="markdown",
            pattern="^(markdown|json)$",
            description="Output format: 'markdown' or 'json'",
        ),
    ] = "markdown",
) -> str:
    """Look up FAIRsharing users by ID: public profile and the records they maintain.

    Use this after `fairsharing_get_record` or `fairsharing_get_records_batch`, which
    return maintainer user IDs, to learn who a maintainer is and what else they
    maintain. Returns only public profile fields: user ID, username, ORCID, whether
    the account is deactivated (a record whose only maintainers are deactivated is
    effectively unmaintained), and the maintained records. Email addresses and other
    account data are never retrieved.

    With one user ID every maintained record is listed. With several, each user's
    list is capped (the count stays exact); look a user up alone for the full list.

    Args:
        user_ids: FAIRsharing user IDs (maximum given in the parameter schema).
        output_format: "markdown" (default) or "json" for structured data.

    Returns:
        Per-user profile and maintained records, plus the IDs that were not found.
    """
    if not user_ids:
        return "Please provide at least 1 user ID."
    if len(user_ids) > MAX_USER_LOOKUP:
        return f"Please provide at most {MAX_USER_LOOKUP} user IDs."

    client = app.get_client()
    unique_ids = list(dict.fromkeys(user_ids))
    cap = None if len(unique_ids) == 1 else MAX_USER_RECORDS_SHOWN
    users: list[dict] = []
    not_found: list[int] = []
    errors: list[str] = []
    chunk_size = 5

    for i in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[i : i + chunk_size]
        responses = await asyncio.gather(
            *[client.query(GET_USER_QUERY, {"id": uid}) for uid in chunk],
            return_exceptions=True,
        )
        for uid, data in zip(chunk, responses):
            if isinstance(data, FAIRsharingAuthError):
                return f"Error looking up users: {data}"
            if isinstance(data, Exception):
                if "not found" in str(data).lower():
                    not_found.append(uid)
                else:
                    logger.warning(f"Failed to fetch user {uid}: {data}")
                    errors.append(f"{uid}: {data}")
                continue
            user = (data or {}).get("user")
            if not user:
                not_found.append(uid)
                continue
            maintained = [
                {
                    "id": r.get("id"),
                    "name": r.get("name"),
                    "abbreviation": r.get("abbreviation"),
                    "registry": r.get("registry"),
                    "type": r.get("type"),
                    "status": r.get("status"),
                }
                for r in (user.get("maintainedRecords") or [])
            ]
            users.append(
                {
                    "id": user.get("id"),
                    "username": user.get("username"),
                    "orcid": user.get("orcid"),
                    "orcid_url": (
                        f"https://orcid.org/{user['orcid']}" if user.get("orcid") else None
                    ),
                    "deactivated": user.get("deactivated"),
                    "maintained_record_count": len(maintained),
                    "maintained_records": maintained if cap is None else maintained[:cap],
                }
            )

    if output_format == "json":
        return json.dumps(
            {
                "users": users,
                "not_found_ids": not_found,
                "failed": errors,
                "records_shown_per_user": cap,
            },
            indent=2,
        )

    if not users:
        msg = "No users found for the given IDs."
        if errors:
            msg += " Errors: " + "; ".join(errors)
        return msg

    lines = [f"# FAIRsharing Users ({len(users)} of {len(unique_ids)} found)", ""]
    if not_found:
        lines += [f"**Not found:** {', '.join(str(i) for i in not_found)}", ""]
    if errors:
        lines += [f"**Could not fetch:** {'; '.join(errors)}", ""]
    for u in users:
        lines.append(f"## {escape_md_table(u['username'] or '(no username)')} (user {u['id']})")
        lines.append(f"- **ORCID:** {u['orcid_url'] or 'Not recorded'}")
        lines.append(f"- **Account deactivated:** {'yes' if u['deactivated'] else 'no'}")
        lines.append(f"- **Maintains:** {u['maintained_record_count']} record(s)")
        if u["maintained_records"]:
            lines += ["", "| ID | Name | Registry | Type | Status |", "|---|---|---|---|---|"]
            for r in u["maintained_records"]:
                name = r["name"] or ""
                if r["abbreviation"]:
                    name += f" ({r['abbreviation']})"
                lines.append(
                    f"| {r['id']} | {escape_md_table(name)} | {r['registry'] or ''} "
                    f"| {r['type'] or ''} | {r['status'] or ''} |"
                )
            if len(u["maintained_records"]) < u["maintained_record_count"]:
                lines.append(
                    truncation_notice(
                        len(u["maintained_records"]),
                        u["maintained_record_count"],
                        "maintained records",
                        f"Call fairsharing_get_users with user_ids=[{u['id']}] alone "
                        "for the full list.",
                    )
                )
        lines.append("")
    return "\n".join(lines)
