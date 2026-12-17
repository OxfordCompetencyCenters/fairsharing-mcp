"""Graph analysis: the most influential records around one record. Mirrors graph_utils.py and
tools/graph_analysis.py. Here it is a plain function; in the real server, tools call it.

Records are the nodes of a graph and their relationships are the edges. FAIRsharing's graph gives
each edge a colour, not a relationship name, so we map colours to weights.
"""

import asyncio

import app
from queries import GRAPH_QUERY

COLOUR_WEIGHT = {"pink": 1.0, "orange": 0.8, "#e6e600": 0.4}  # implements, recommends, collects; others 0.3


def pagerank(nodes, edges):
    """Score each node by how much importance flows into it. edges: (from, to, weight)."""
    outgoing = {node: sum(weight for source, _, weight in edges if source == node) for node in nodes}
    score = {node: 1 / len(nodes) for node in nodes}  # everyone starts equal
    for _ in range(20):  # repeat until the scores settle
        new_score = {node: 0.15 / len(nodes) for node in nodes}
        for source, target, weight in edges:
            new_score[target] += 0.85 * score[source] * weight / outgoing[source]
        score = new_score
    return score


async def top_records(record_id, top=10):
    """The `top` highest-scoring records in one record's neighbourhood (not all of FAIRsharing)."""
    graph = (await app.get_client().query(GRAPH_QUERY, {"id": record_id}))["fairsharingGraph"]["data"]
    names = {node["key"]: node["attributes"]["label"] for node in graph["nodes"]}
    edges = [(e["source"], e["target"], COLOUR_WEIGHT.get(e["attributes"]["color"], 0.3)) for e in graph["edges"]
             if e["source"] in names and e["target"] in names]
    scores = await asyncio.to_thread(pagerank, list(names), edges)  # in a thread, so it cannot block requests
    return [(names[node], round(scores[node], 5)) for node in sorted(names, key=scores.get, reverse=True)[:top]]
