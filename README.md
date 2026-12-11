# fairsharing-mcp

An MCP (Model Context Protocol) server that exposes the [FAIRsharing](https://fairsharing.org) GraphQL API as **100 tools** for discovering, analyzing, and comparing data standards, databases, and policies in life sciences research.

[FAIRsharing](https://fairsharing.org) is a curated registry of standards, databases, and data policies used and recommended by journals, funders, and institutions. This MCP server gives AI assistants structured access to its knowledge graph.

## Prerequisites

- Python 3.10+
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- A FAIRsharing API key (free — register at [fairsharing.org](https://fairsharing.org/users/sign_in))

## Installation

```bash
git clone https://github.com/fairsharing/fairsharing-mcp.git
cd fairsharing-mcp
uv sync
```

## Running the Applications

### MCP Server (for Claude Desktop, VS Code, etc.)

```bash
# Set your API key
export FAIRSHARING_API_KEY=your-api-key

# Start the MCP server (stdio transport)
uv run fairsharing-mcp
```

The server communicates over stdout/stdin (stdio transport). It is typically launched automatically by your MCP client (Claude Desktop, VS Code Copilot, etc.) — you do not need to start it manually.

To run it as a remote HTTP endpoint instead, set `MCP_TRANSPORT=streamable-http`. The endpoint is `/mcp` on port `FASTMCP_PORT` (default 8000) and requires an API key (`MCP_API_KEYS`; see "Deploying both together" below).

### Streamlit Chat UI

A browser-based chatbot interface is included in the `clients/` directory.

**Step 1 — Create a `.env` file** in the project root:

```bash
# Required
FAIRSHARING_API_KEY=your-api-key

# Optional: choose LLM provider (default: openai; the only one implemented)
# LLM_PROVIDER=openai
# OPENAI_API_KEY=your-openai-key
# LLM_MODEL=openai/chat-latest
```

**Step 2 — Install client dependencies:**

```bash
uv sync --extra chat   # server + chat (streamlit, openai-agents>=0.27.0)
# or: pip install ".[chat]"
```

**Step 3 — Start the app:**

```bash
streamlit run clients/app.py
```

The app opens at [http://localhost:8501](http://localhost:8501).

**Features:**
- Conversational interface backed by the full MCP tool suite
- Copy-to-clipboard button on every assistant response
- Session conversation logging to `logs/conversations/`
- Clear conversation button

### Deploying both together (one command, one URL)

`fairsharing-serve` starts the chat UI and the remote MCP endpoint on **one port**:

| Path | Serves |
|---|---|
| `/mcp` | MCP endpoint (streamable HTTP) for remote MCP clients |
| everything else | Streamlit chat UI (FAIRsharing Assistant) |

```bash
uv sync --extra chat && uv run fairsharing-serve   # http://localhost:8000
```

On Azure App Service the start command `startup.sh` runs this. The chat connects to the
same process's `/mcp`, so every chat session and every external MCP client share one
FAIRsharing client, cache and rate limit (5 req/s).

`DEPLOY_MODE` selects what is served:

| `DEPLOY_MODE` | Serves | Previously |
|---|---|---|
| `both` (default) | `/` chat UI + `/mcp` | (new) |
| `mcp` | `/mcp` only | `MCP_TRANSPORT=streamable-http` |
| `ui` | chat UI only, each session spawning its own stdio MCP server | the default |

**Authentication.** `/mcp` requires an API key, sent as `X-API-Key: <key>` (or
`Authorization: Bearer <key>`). Accepted keys come from `MCP_API_KEYS`, comma-separated so
a key can be replaced without downtime: add the new key, update the clients, then remove the
old one. Without a key the server **refuses every request** (401) and logs an error, so it
is never accidentally open. Set `MCP_AUTH_DISABLED=true` only for local development. The
chat at `/` is not password-protected; it reaches `/mcp` with a random internal key
generated at each start.

Generate a key with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

`PORT` (else `WEBSITES_PORT`, else 8000) sets the public port. In `both` mode Streamlit
listens privately on `127.0.0.1:UI_INTERNAL_PORT` (default 8501). Requests reach it only
through the built-in proxy, which refuses cross-origin WebSocket connections. If the chat
process exits it is restarted, and `/mcp` keeps serving meanwhile.

### REPL (Command-line)

For quick terminal-based interaction:

```bash
python -m clients.repl
```

## MCP Client Configuration

### Claude Desktop

Add to your Claude Desktop config (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS, `%APPDATA%\Claude\claude_desktop_config.json` on Windows):

```json
{
  "mcpServers": {
    "fairsharing": {
      "command": "uv",
      "args": ["--directory", "/path/to/fairsharing-mcp", "run", "fairsharing-mcp"],
      "env": {
        "FAIRSHARING_API_KEY": "your-api-key"
      }
    }
  }
}
```

### VS Code (Copilot / Claude Code)

Add to `.vscode/settings.json`:

```json
{
  "mcp": {
    "servers": {
      "fairsharing": {
        "command": "uv",
        "args": ["--directory", "/path/to/fairsharing-mcp", "run", "fairsharing-mcp"],
        "env": {
          "FAIRSHARING_API_KEY": "your-api-key"
        }
      }
    }
  }
}
```

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `FAIRSHARING_API_KEY` | Yes | API key from [fairsharing.org](https://fairsharing.org/users/sign_in) |
| `FAIRSHARING_API_URL` | No | GraphQL endpoint (default: `https://api.fairsharing.org/graphql/`) |
| `FAIRSHARING_MAX_SCAN` | No | Max records to scan for date filtering (default: 2000, max: 50000) |
| `FAIRSHARING_MAX_PER_PAGE` | No | Max results per page (default: 50, API cap: 50) |
| `FAIRSHARING_TRUNCATION_WARNING` | No | Show truncation warnings (default: true, set to 0 to disable) |
| `FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS` | No | Associations shown per direction in `get_record` markdown (default: 20, 0 = all) |
| `FAIRSHARING_DISPLAY_MAX_JSON_ASSOCIATIONS` | No | Associations embedded in `get_record` JSON (default: 100, 0 = all; counts always exact) |
| `FAIRSHARING_DISPLAY_MAX_ECOSYSTEM_GROUP` | No | Records per relationship group in `analyze_record_ecosystem` (default: 15, 0 = all) |
| `DEPLOY_MODE` | No | `fairsharing-serve` / `startup.sh`: `both` (default), `mcp` or `ui` |
| `PORT` | No | Public port for `fairsharing-serve` (default: `WEBSITES_PORT`, else 8000) |
| `UI_INTERNAL_PORT` | No | Private Streamlit port in `both` mode (default: 8501) |
| `MCP_API_KEYS` | Yes, for `/mcp` | Comma-separated API keys accepted on `/mcp` (header `X-API-Key`). Unset = every request refused |
| `MCP_AUTH_DISABLED` | No | `true` opens `/mcp` without a key. Local development only |
| `MCP_API_KEY` | No | Key the chat clients send to a remote `MCP_SERVER_URL` (set automatically in `both` mode) |
| `CHAT_TOOLSET` | No | Chat: `slim` (default; 10 core tools, skills unlock more) or `full` (every tool on every call) |
| `FAIRSHARING_ASK_ENABLED` | No | `true` registers `fairsharing_ask`. Needs `openai-agents` and `OPENAI_API_KEY` (plus `OPENAI_BASE_URL`, `LLM_MODEL` for Lagrange) |
| `FAIRSHARING_ASK_TIMEOUT_SECONDS` | No | Time budget per `fairsharing_ask` call (default 100; Copilot Studio gives up at 120) |
| `FAIRSHARING_ASK_MAX_CONCURRENCY` | No | Simultaneous `fairsharing_ask` calls (default 2; others wait) |
| `FAIRSHARING_ASK_MAX_TURNS` | No | Model turns per `fairsharing_ask` call (default 30) |

See `.env.example` for the full list including display limits.

## Tools (100 total, plus optional `fairsharing_ask`)

All tools are prefixed with `fairsharing_` and support both `markdown` (default) and `json` output formats via the `output_format` parameter.

### Search & Discovery (6 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_search_records` | Search records with filters (registry, subjects, domains, countries, etc.) |
| `fairsharing_search_records_by_license` | Search records filtered by licence type |
| `fairsharing_count_records` | Count matching records with filters |
| `fairsharing_count_fair_records` | Count records matching FAIR indicator criteria |
| `fairsharing_advanced_filter_records` | Search with all filters including FAIR indicators |
| `fairsharing_search_by_doi` | Look up a record by DOI or FAIRsharing URL |

### Records (9 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_get_record` | Get detailed information about a record, including maintainers, organisation relations (ROR, grants), support links, data access points, certifications, cross-references and contacts |
| `fairsharing_list_associations` | Enumerate ALL of a record's associations, paginated, with exact relationship labels |
| `fairsharing_get_record_graph` | Get a record's relationship graph |
| `fairsharing_get_record_types` | List all record types |
| `fairsharing_filter_records_by_date` | Find records by creation/update year range |
| `fairsharing_get_records_batch` | Bulk fetch 2-60 records by ID list, with maintainer counts and IDs |
| `fairsharing_find_referencing_records` | Reverse-lookup records that reference a given record |
| `fairsharing_resolve_identifier` | Resolve a FAIRsharing DOI, URL, or abbreviation to a record ID |
| `fairsharing_get_users` | Look up 1-50 users by ID (e.g. maintainer IDs): username, ORCID, deactivated flag and the records they maintain. No email or account data |

### Taxonomy (11 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_list_subjects` | List scientific subjects (paginated) |
| `fairsharing_search_subjects` | Search subjects by name |
| `fairsharing_get_subject` | Get subject details with hierarchy |
| `fairsharing_list_domains` | List technical domains (paginated) |
| `fairsharing_search_domains` | Search domains by name |
| `fairsharing_get_domain` | Get domain details with hierarchy |
| `fairsharing_list_taxonomies` | List species taxonomies (paginated) |
| `fairsharing_search_taxonomies` | Search taxonomies by name |
| `fairsharing_browse_subject_hierarchy` | Browse subject parent/child relationships |
| `fairsharing_analyze_subject_landscape` | Analyze records distribution for a subject |
| `fairsharing_analyze_taxonomy_landscape` | Analyze records distribution for taxonomies |

### Organisations & Countries (6 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_list_organisations` | List organisations (paginated) |
| `fairsharing_search_organisations` | Search organisations by name |
| `fairsharing_get_records_by_organisation` | Get records associated with an organisation |
| `fairsharing_list_countries` | List countries |
| `fairsharing_analyze_country_landscape` | Analyze records for a country |
| `fairsharing_analyze_regional_distribution` | Compare records across regions |

### Standards (7 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_find_standards_for_database` | Find standards used by a database |
| `fairsharing_find_databases_for_standard` | Find databases implementing a standard |
| `fairsharing_analyze_standard_adoption` | Adoption of a standard: databases that implement, output or relate to it (distinct counts), policies, collections |
| `fairsharing_get_standard_quality_profile` | Quality scorecard for a standard |
| `fairsharing_compute_maturity_index` | Platform-wide Standards Maturity Index |
| `fairsharing_find_emerging_standards` | Discover emerging/recently-created standards |
| `fairsharing_find_endorsed_but_unadopted` | Find policy-endorsed standards lacking implementations |

### Quality & FAIR Indicators (7 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_assess_database_indicators` | Search databases filtered by FAIR indicators |
| `fairsharing_get_database_quality_profile` | Detailed FAIR quality profile for a database |
| `fairsharing_compare_databases_quality` | Side-by-side quality comparison of 2-90 databases |
| `fairsharing_rank_databases_by_quality` | Rank databases by FAIR score |
| `fairsharing_get_unified_quality_score` | Normalized 0-100 quality score (any record type) |
| `fairsharing_compare_unified_quality` | Compare quality across mixed record types |
| `fairsharing_get_comprehensive_quality_profile` | Domain-specific comprehensive scoring |

### Policies (7 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_get_policy_details` | Get policy details with mandates |
| `fairsharing_get_policy_quality_profile` | Quality scorecard for a policy |
| `fairsharing_analyze_policy_mandates` | Analyze mandates across policies |
| `fairsharing_compare_policies_by_country` | Compare policies between 2-30 countries (countries × max_per_country ≤ 150) |
| `fairsharing_trace_policy_impact` | Trace standards/databases linked to a policy |
| `fairsharing_find_policy_gaps` | Find gaps in policy coverage for a subject |
| `fairsharing_detect_policy_conflicts` | Detect conflicts between 2-55 policies |

### Graph Structure (7 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_get_relationship_types` | List available relationship types |
| `fairsharing_get_collection_contents` | Get records in a collection |
| `fairsharing_find_graph_hubs` | Find highly-connected nodes in a record's graph |
| `fairsharing_analyze_record_ecosystem` | Analyze a record's associations by type |
| `fairsharing_find_record_connections` | Find path between two records in a graph |
| `fairsharing_detect_circular_dependencies` | Detect cycles in a record's graph |
| `fairsharing_trace_influence_chain` | Trace upstream/downstream influence chains |

### Graph Analysis (13 tools)

Advanced algorithms operating on a record's local neighborhood graph. Pure Python, no networkx dependency.

| Tool | Description |
|------|-------------|
| `fairsharing_find_semantic_path` | Weighted shortest path (Dijkstra) |
| `fairsharing_compute_pagerank` | Weighted PageRank influence ranking |
| `fairsharing_detect_communities` | Label propagation community detection |
| `fairsharing_find_similar_records` | Bipartite projection similarity (Jaccard) |
| `fairsharing_find_multiple_paths` | Yen's K-shortest paths |
| `fairsharing_compute_betweenness_centrality` | Brandes' betweenness centrality |
| `fairsharing_find_dependency_clusters` | Tarjan's strongly connected components |
| `fairsharing_find_cross_graph_path` | Path finding across two merged graphs |
| `fairsharing_analyze_path_criticality` | Path finding + betweenness annotation |
| `fairsharing_analyze_graph_comprehensive` | Combined PageRank + communities + centrality |
| `fairsharing_find_path_across_graphs` | Multi-record graph path finding |
| `fairsharing_explore_expanded_graph` | Multi-hop expanded neighborhood analysis |
| `fairsharing_build_topic_graph` | Topic-level graph from search results |

### Comparison & Compliance (9 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_compare_records` | Side-by-side comparison of two records |
| `fairsharing_compare_multiple_records` | Compare 2-35 records at once |
| `fairsharing_compare_subject_landscapes` | Compare record distributions across 2-75 subjects |
| `fairsharing_compare_collections` | Compare two collections |
| `fairsharing_check_policy_database_compliance` | Check if a database complies with a policy |
| `fairsharing_analyze_deprecation_impact` | Analyze impact of deprecating a record |
| `fairsharing_find_compliant_standards` | Find standards satisfying 2-75 policies, optionally checked against up to 75 databases |
| `fairsharing_assess_dmp_compliance` | Full DMP compliance assessment against 1-75 databases |
| `fairsharing_analyze_transitive_impact` | Multi-hop BFS impact analysis |

### Discovery & Utilities (14 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_get_statistics` | Platform-wide statistics |
| `fairsharing_aggregate_by_field` | Aggregate records by field (registry, subject, etc.) |
| `fairsharing_search_publications` | Search publications linked to records |
| `fairsharing_find_orphan_records` | Find records missing relationships |
| `fairsharing_suggest_graph_starting_points` | Suggest records with rich graphs |
| `fairsharing_get_registries` | List registry types |
| `fairsharing_list_licences` | List available licences |
| `fairsharing_check_api_health` | Verify API connectivity and auth |
| `fairsharing_find_databases_by_standard` | Find databases by standard name/ID |
| `fairsharing_find_deprecated_resources` | Find deprecated resources with fallback search |
| `fairsharing_suggest_related_resources` | Suggest related records |
| `fairsharing_recommend_tools` | Get tool recommendations for a query |
| `fairsharing_suggest_workflow` | Get step-by-step workflow for an intent |
| `fairsharing_explain_fairsharing` | Static reference docs (no API call) |

### Curator (2 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_audit_metadata_completeness` | Audit a record for missing metadata |
| `fairsharing_batch_audit_metadata` | Batch audit metadata for multiple records |

### Skills (2 tools)

| Tool | Description |
|------|-------------|
| `fairsharing_list_skills` | List the expert playbooks (skills) and when to use each |
| `fairsharing_get_skill` | Load one skill's step-by-step instructions |

### Ask (1 tool, optional, off by default)

| Tool | Description |
|------|-------------|
| `fairsharing_ask` | Answer a whole question with our own agent and skills, inside the server. For clients such as Copilot Studio. Registered only when `FAIRSHARING_ASK_ENABLED=true`; spends the operator's LLM key |

## Skills (expert playbooks)

Four **skills** tell the model *how* to answer the hard question types well. They are
`SKILL.md` files in the open Agent Skills format, in `src/fairsharing_mcp/skills/`:

| Skill | Use it for |
|-------|------------|
| `registry-counting` | Counts, filtered sets, landscapes, dashboards: state the scope, give true totals and the baseline, name the records behind every flag |
| `policy-dmp` | Funder/journal policies and DMPs: exact policy records, requirements at their stated level, complete recommendation lists, several policies at once |
| `curation-audit` | Maintainers, unclaimed and deprecated records, collection audits, what still points to deprecated records |
| `resource-evaluation` | Comparing or choosing databases, repositories and standards: recorded facts first, computed scores only as labelled estimates, non-existent records handled honestly |

**How they are delivered.** The model always sees a short index (name + description) and
loads a skill's body only when a question needs it. This works with any model and any MCP
client. OpenAI's built-in skills (the shell tool) are not used, because the Lagrange
endpoint does not pass that tool through.

- **Chat (Streamlit / REPL):** the index is part of the system prompt and the model calls
  `load_skill`. With `CHAT_TOOLSET=slim` (default) the model starts with 10 core tools and
  each loaded skill unlocks its specialist tools; `full` shows every tool on every call.
- **Other MCP clients (Claude, VS Code, Copilot Studio):** the server instructions tell the
  model to call `fairsharing_list_skills` and `fairsharing_get_skill`.
- **Copilot Studio, optional:** `fairsharing_ask` (see below) runs our own agent, with the
  skills, inside the server.

**Measured effect** (15 test questions, graded blind, 9 Dec 2026). Today's setup passed 6
and was partial on 9. With skills it passed 12 and was partial on 3, and no answer
presented a computed score as FAIRsharing's. The slim toolset used 39% fewer tokens than
before (69k vs 112k per question).

**Editing a skill:** change the `SKILL.md`, keep `name` equal to its folder, and list only
real tool names in `allowed-tools` (a test checks both). Don't put answers to the test
questions in a skill; describe the method instead.

## Usage Examples

### Search for genomics databases

```
Use fairsharing_search_records with subjects=["Genomics"] and registry=["Database"]
```

### DMP compliance check

```
Use fairsharing_assess_dmp_compliance with a policy ID and list of database IDs to check
if your databases meet a funder's data management requirements.
```

### Explore a record's ecosystem

```
1. fairsharing_get_record to get details
2. fairsharing_analyze_record_ecosystem to see relationships
3. fairsharing_compute_pagerank to find influential neighbors
```

### Compare policies across countries

```
Use fairsharing_compare_policies_by_country with countries=["United Kingdom", "United States"]
to compare data sharing mandates.
```

### Standards maturity assessment

```
Use fairsharing_compute_maturity_index to see the platform-wide Standards Maturity Index,
ranking standards by adoption, policy endorsement, and stability.
```

## Output Formats

All tools accept `output_format` parameter:

- **`"markdown"`** (default) — Human-readable formatted output
- **`"json"`** — Machine-readable structured data, suitable for programmatic chaining between tools

## Architecture

```
server.py -> tools/__init__.py -> tools/*.py -> app.py -> client.py -> FAIRsharing GraphQL API
```

- **FastMCP** framework; stdio transport by default, streamable HTTP when `MCP_TRANSPORT=streamable-http`
- **`serve.py`** deployment launcher: chat UI at `/` and MCP at `/mcp` on one port (`DEPLOY_MODE`)
- **Async GraphQL client** with token bucket rate limiting (5 RPS), LRU response cache (500 entries), connection pooling
- **100 tools** across 14 modules, plus optional `fairsharing_ask`, with MCP annotations (`readOnlyHint`, `idempotentHint`, `openWorldHint`)
- **Pydantic Field validation** on all tool parameters (range constraints, patterns, descriptions)
- **Pure Python** graph algorithms (no networkx) — CPU-bound work offloaded to `asyncio.to_thread()`
- **28 GraphQL query constants** including `advancedSearch` for server-side FAIR indicator filtering

See `CLAUDE.md` for detailed architecture documentation.

## Development

pytest is not a declared dependency, so it is not in the project `.venv`; `uv run --with
pytest` adds it for the run. `FAIRSHARING_API_KEY` must be set to some value (a local
`.env` is enough; otherwise `FAIRSHARING_API_KEY=dummy`) because four tests do not mock
the client. No test makes a real API call.

```bash
# Run all tests (expected: 378 passed)
uv run --with pytest python -m pytest tests/test_server.py

# Run specific tests
uv run --with pytest python -m pytest tests/test_server.py -k "pagerank" -v

# Lint
ruff check src/ tests/

# Format
ruff format src/ tests/
```

## Limitations

- **Local graph scope**: Graph analysis tools operate on a single record's local neighborhood, not the full platform graph. Use `fairsharing_explore_expanded_graph` or `fairsharing_build_topic_graph` for broader analysis.
- **No server-side date filtering**: The FAIRsharing API has no date range filter. Date filtering is done client-side by scanning pages (configurable via `FAIRSHARING_MAX_SCAN`).
- **Rate limiting**: The client rate-limits to 5 requests/second with burst of 3. Large batch operations may take time.
- **FAIR indicator coverage**: Not all records have complete FAIR indicator data. Quality scores include confidence ratings when data is sparse.

## License

GNU GENERAL PUBLIC LICENSE
