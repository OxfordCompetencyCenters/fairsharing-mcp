"""Graph analysis: which records matter most around one record.

Mirrors graph_utils.py, tools/graph.py and tools/graph_analysis.py. FAIRsharing gives us a graph:
records are the nodes, and relationships between records are the edges.
"""

import asyncio

from pydantic import Field

import app

GRAPH_QUERY = "query ($id: Int!) { fairsharingGraph(id: $id) { data } }"

# Edges come with a colour, not a relationship name. This table was measured and is not perfect,
# so whenever the record itself tells us the exact relationship name, we use that instead.
COLOUR_TO_RELATIONSHIP = {"pink": "implements", "orange": "recommends", "#e6e600": "collects"}
# How much importance passes along each kind of relationship (used by PageRank below).
RELATIONSHIP_WEIGHT = {"implements": 1.0, "recommends": 0.8, "collects": 0.4}
OTHER_WEIGHT = 0.3  # for any other relationship


def pagerank(nodes, edges):
    """Score each node by how much importance flows into it. edges: (from, to, weight)."""
    outgoing_weight = {node: 0.0 for node in nodes}
    for source, target, weight in edges:
        outgoing_weight[source] += weight

    score = {node: 1 / len(nodes) for node in nodes}  # everyone starts equal
    for _ in range(20):  # repeat until the scores settle
        new_score = {node: 0.15 / len(nodes) for node in nodes}
        for source, target, weight in edges:
            share = weight / outgoing_weight[source]  # a node splits its score among its edges
            new_score[target] += 0.85 * score[source] * share
        score = new_score
    return score


@app.mcp.tool(name="fairsharing_record_pagerank")
async def record_pagerank(
    record_id: int = Field(ge=1, description="The numeric FAIRsharing record id"),
    top: int = Field(10, ge=1, le=app.MAX_PER_PAGE),
) -> str:
    """The most influential records in one record's neighbourhood (not all of FAIRsharing)."""
    data = await app.get_client().query(GRAPH_QUERY, {"id": record_id})
    graph = data["fairsharingGraph"]["data"]
    names = {node["key"]: node["attributes"]["label"] for node in graph["nodes"]}  # id -> name

    exact_relationships = {}  # the record's own relationships, with their real names
    record = await app.fetch_record(record_id)
    if record is not None:
        for relationship in record.get("recordAssociations", []):
            other_id = str(relationship["linkedRecord"]["id"])
            exact_relationships[other_id] = relationship["recordAssocLabel"]

    edges = []
    for edge in graph["edges"]:
        source, target = edge["source"], edge["target"]
        if source not in names or target not in names:
            continue  # skip edges that point outside this graph
        if source == str(record_id) and target in exact_relationships:
            relationship = exact_relationships[target]  # exact name: always preferred
        else:
            relationship = COLOUR_TO_RELATIONSHIP.get(edge["attributes"]["color"], "other")
        edges.append((source, target, RELATIONSHIP_WEIGHT.get(relationship, OTHER_WEIGHT)))

    # PageRank is pure number crunching. In a separate thread, it cannot block other requests.
    scores = await asyncio.to_thread(pagerank, list(names), edges)
    best_first = sorted(names, key=lambda node: scores[node], reverse=True)[:top]  # by score
    lines = []
    for node in best_first:
        lines.append(f"- {names[node]} (id {node}): {scores[node]:.5f}")
    lines.append(app.truncation_notice(len(best_first), len(names), "records", "Raise `top`."))
    lines.append("_These scores are computed by this server. They are not FAIRsharing ratings._")
    return "\n".join(lines)
