# FAIRsharing MCP Server — Technical Documentation

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [System Architecture](#2-system-architecture)
3. [Core Infrastructure](#3-core-infrastructure)
4. [GraphQL API Layer](#4-graphql-api-layer)
5. [Tool Modules — Complete Reference](#5-tool-modules--complete-reference)
6. [Graph Analysis Engine](#6-graph-analysis-engine)
7. [Quality Scoring System](#7-quality-scoring-system)
8. [Output Format System](#8-output-format-system)
9. [Configuration Reference](#9-configuration-reference)
10. [Test Infrastructure](#10-test-infrastructure)
11. [Deployment](#11-deployment)
12. [Design Decisions & Trade-offs](#12-design-decisions--trade-offs)

---

## 1. Executive Summary

The FAIRsharing MCP Server is a Model Context Protocol (MCP) server that exposes the [FAIRsharing](https://fairsharing.org) GraphQL API as **100 structured tools** across **14 tool modules** (plus the optional `fairsharing_ask`). FAIRsharing is a curated registry of data standards, databases, and policies for the life sciences, used by researchers, funders, and journal publishers to discover and evaluate FAIR (Findable, Accessible, Interoperable, Reusable) resources.

### Key Metrics

| Metric | Value |
|--------|-------|
| Total MCP tools | 100 (101 with `FAIRSHARING_ASK_ENABLED=true`) |
| Tool modules | 14 |
| Supporting modules | 13 |
| Skills (`SKILL.md` playbooks) | 4 |
| Lines of code (source) | 23,543 |
| Lines of code (tests) | 9,995 |
| Test count | 398 |
| GraphQL query constants | 28 |
| Graph algorithms | 8 (pure Python, no networkx) |
| Python version | 3.10+ |
| Dependencies | 4 (mcp, httpx, websockets, python-dotenv); optional extra `chat` (streamlit, openai-agents>=0.27.0) for the chat UI and `fairsharing_ask` |

### Technology Stack

| Component | Technology |
|-----------|------------|
| Language | Python 3.10+ |
| MCP framework | FastMCP (`mcp[cli] >= 1.2.0`) |
| Transport | STDIO (JSON-RPC over stdin/stdout) |
| HTTP client | httpx (`>= 0.27.0`) with persistent connection pooling |
| API protocol | GraphQL |
| Build system | Hatchling |
| Linter/Formatter | Ruff (target: py310, line-length: 100) |
| Test framework | unittest + IsolatedAsyncioTestCase |
| Package manager | uv |

---

## 2. System Architecture

### 2.1 High-Level Data Flow

```
┌─────────────┐     STDIO (JSON-RPC)     ┌──────────────────┐
│  LLM Client ├──────────────────────────►│   server.py      │
│  (Claude,   │◄──────────────────────────┤   (entry point)  │
│   GPT, etc) │                           └────────┬─────────┘
└─────────────┘                                    │
                                                   │ imports
                                          ┌────────▼─────────┐
                                          │ tools/__init__.py │
                                          │ (registers all    │
                                          │  95 @mcp.tool()   │
                                          │  decorators)      │
                                          └────────┬─────────┘
                                                   │
                              ┌─────────────────────┼─────────────────────┐
                              │                     │                     │
                    ┌─────────▼──────┐   ┌─────────▼──────┐   ┌─────────▼──────┐
                    │  11 tool       │   │  formatters.py │   │  helpers.py    │
                    │  modules       │   │  constants.py  │   │  graph_utils.py│
                    │  (search,      │   │  config.py     │   │  validation.py │
                    │   records, ..) │   │  queries.py    │   │                │
                    └────────┬───────┘   └────────────────┘   └────────────────┘
                             │
                             │ app.get_client() at call time
                    ┌────────▼───────┐
                    │   app.py       │
                    │   (FastMCP     │
                    │    instance +  │
                    │    client      │
                    │    singleton)  │
                    └────────┬───────┘
                             │
                    ┌────────▼───────┐
                    │  client.py     │
                    │  (rate limit,  │
                    │   cache, retry,│     HTTPS + GraphQL
                    │   date index)  ├────────────────────────►  api.fairsharing.org
                    └────────────────┘
```

### 2.2 Module Dependency Graph

```
server.py
  └── tools/__init__.py
       ├── tools/search.py        ──┐
       ├── tools/records.py        │
       ├── tools/taxonomy.py       │
       ├── tools/organisations.py  │
       ├── tools/standards.py      ├──► app.py (mcp instance + get_client)
       ├── tools/quality.py        │         └── client.py (FAIRsharingClient)
       ├── tools/policies.py       │
       ├── tools/graph.py          │
       ├── tools/graph_analysis.py │
       ├── tools/comparison.py     │
       ├── tools/discovery.py      │
       └── tools/curator.py       ──┘
             │
             ├── formatters.py     (output formatting, scoring)
             ├── helpers.py        (fallback fetchers, mandate extraction)
             ├── graph_utils.py    (ParsedGraph, merge, thread offloading)
             ├── queries.py        (28 GraphQL query constants)
             ├── constants.py      (validation sets, weights, thresholds)
             ├── config.py         (environment-based configuration)
             └── validation.py     (input sanitization)
```

### 2.3 Critical Design Constraint: Circular Import Avoidance

`app.py` must **never** import from `tools/`. All tool modules import `app.get_client()` at call time (not at import time). This enables:

1. **Clean registration**: `tools/__init__.py` imports all 14 modules (`ask.py` registers its tool only when `FAIRSHARING_ASK_ENABLED=true`), triggering `@mcp.tool()` decorators
2. **Single mock target**: Every test that reaches the API patches one location — `fairsharing_mcp.app.get_client` (four input-validation tests do not patch it; see 10.6)
3. **No import cycles**: The `_compute_quality_for_record()` helper lives in `tools/quality.py` (not `helpers.py`) specifically to avoid a tools → helpers → tools dependency cycle

### 2.4 STDIO Protocol Constraint

The MCP protocol uses stdout for JSON-RPC communication. **`print()` must never be used.** All diagnostic output goes to stderr via Python's `logging` module. Every module configures:

```python
logger = logging.getLogger(__name__)
```

---

## 3. Core Infrastructure

### 3.1 Entry Point — `server.py` (18 lines)

The thinnest possible entry point:

```python
import fairsharing_mcp.tools  # triggers @mcp.tool() registration
from fairsharing_mcp.app import mcp

def main():
    mcp.run(transport="stdio")
```

### 3.2 Application State — `app.py` (61 lines)

Manages two singletons:

| Singleton | Type | Purpose |
|-----------|------|---------|
| `mcp` | `FastMCP("fairsharing")` | MCP server instance; tools register via `@mcp.tool()` |
| `_client` | `FAIRsharingClient` | Lazy-initialized GraphQL client singleton |

**`get_client()`** reads `FAIRSHARING_API_KEY` from the environment on first call, creates the client, and returns it for all subsequent calls.

**Shutdown hook**: `atexit.register(_shutdown_client)` ensures the persistent HTTP connection pool is closed on process exit.

### 3.3 GraphQL Client — `client.py` (393 lines)

The `FAIRsharingClient` class is the single point of contact with the FAIRsharing API. It implements five cross-cutting concerns:

#### 3.3.1 Rate Limiting — Token Bucket

```
Class: _TokenBucket
Default: 5.0 requests/sec, burst of 3
Mechanism: Token accumulation with async lock coordination
```

The token bucket allows brief bursts after idle periods (up to 3 immediate requests), then throttles to the sustained rate. This is more robust than a simple delay when `asyncio.gather()` issues concurrent requests.

#### 3.3.2 Response Cache — LRU with TTL

```
Class: _CacheEntry
Default TTL: 300 seconds (5 minutes)
Max entries: 500
Eviction: LRU (oldest entries evicted when maxsize exceeded)
Cache key: MD5 hash of query + JSON-serialized variables
```

Caching is opt-in per call via `cache=True`. It is used for reference data (subjects, domains, registries, record types) that changes rarely.

#### 3.3.3 Retry Logic — Exponential Backoff

| Error Type | Retries | Backoff |
|------------|---------|---------|
| HTTP 429/402 (rate limit) | Up to 3 | `2^(attempt+1)` + jitter, or `Retry-After` header |
| HTTP 5xx (server error) | Up to 3 | `2^attempt` + jitter |
| Timeout | Up to 3 | `2^attempt` + jitter |
| Network error | Up to 3 | `2^attempt` + jitter |
| HTTP 401 (auth) | 0 | Raises `FAIRsharingAuthError` immediately |
| GraphQL errors | 0 | Raises `FAIRsharingError` immediately |

Jitter: random multiplier in [0.8, 1.2] to prevent thundering herd.

**Per-call overrides:** `client.query()` accepts `timeout: float | None` and `max_retries: int | None` keyword arguments that override the instance defaults for that single call. Used by `advancedSearch` calls which use `timeout=90, max_retries=1` (single long attempt instead of 3 retries) to stay within the MCP client's 120-second limit.

#### 3.3.4 Connection Pooling

The client lazily creates a persistent `httpx.AsyncClient` instance, reusing TCP connections across requests. Headers (`Accept`, `Content-Type`, `X-GraphQL-Key`) are configured at client construction, not per-request.

#### 3.3.5 Opportunistic Date Indexing

Every API response is scanned for `createdAt` and `updatedAt` fields. Indexed records are stored in `_date_index: dict[int, dict[str, str | None]]`. This powers client-side date filtering without extra API calls.

Response types handled:
- `searchFairsharingRecords` → iterates `records` list
- `multiTagFilter` → iterates flat list
- `fairsharingRecord` → single record
- `advancedSearch` → iterates flat list

#### 3.3.6 Error Hierarchy

```
FAIRsharingError (base)
├── FAIRsharingAuthError   (HTTP 401 — invalid API key)
└── FAIRsharingRateLimitError (HTTP 429/402 — rate limit exceeded)
```

Auth errors are **never swallowed** — they propagate through fallback helpers to the tool layer, surfacing configuration problems immediately.

#### 3.3.7 Input Sanitization

`sanitize_variables()` recursively cleans all string values in GraphQL variables:
- Removes Unicode line separators (U+2028, U+2029) that break JSON
- Strips leading/trailing whitespace

### 3.4 Configuration — `config.py` (92 lines)

All configuration is environment-based, read via `os.getenv()` after `load_dotenv()`.

| Function | Env Variable | Default | Range | Purpose |
|----------|-------------|---------|-------|---------|
| `get_max_per_page()` | `FAIRSHARING_MAX_PER_PAGE` | 50 | 1–50 | API page size cap |
| `get_max_scan()` | `FAIRSHARING_MAX_SCAN` | 2000 | 50–50,000 | Max records scanned for date filtering |
| `get_display_limit(key)` | `FAIRSHARING_DISPLAY_MAX_<KEY>` | varies | 0 = unlimited | Per-field display truncation |
| `get_truncation_warning()` | `FAIRSHARING_TRUNCATION_WARNING` | true | bool | Show/hide truncation messages |

**Display limit defaults:**

| Key | Default | Controls |
|-----|---------|----------|
| `associations` | 20 | Record associations per direction |
| `organisations` | 10 | Organisations shown |
| `publications` | 10 | Publications shown |
| `taxonomies` | 20 | Taxonomies shown |
| `subjects` | 5 | Subjects in summaries |
| `domains` | 5 | Domains in summaries |
| `children` | 30 | Hierarchy children |
| `recommended` | 30 | Recommended items |
| `description_chars` | 300 | Description truncation |

### 3.5 Validation — `validation.py` (68 lines)

| Function | Input | Output | Behavior |
|----------|-------|--------|----------|
| `validate_record_id(id)` | `int` | `int` | Raises `ValueError` if ≤ 0 |
| `validate_page_params(page, per_page)` | `int, int` | `(int, int)` | Clamps page ≥ 1, per_page to [1, max_per_page] |
| `validate_query_length(query, max)` | `str, int` | `(str\|None, bool)` | Returns (trimmed, was_truncated); logs warning if truncated |

### 3.6 Helpers — `helpers.py` (163 lines)

| Function | Purpose |
|----------|---------|
| `extract_policy_mandates(record)` | Extracts mandate data from nested `metadata` JSON blob into flat keys |
| `fetch_policy_with_fallback(record_id)` | Tries `GET_POLICY_DETAIL_QUERY`, falls back to `GET_RECORD_QUERY`; re-raises auth errors |
| `fetch_database_quality_with_fallback(record_id)` | Tries `GET_DATABASE_QUALITY_QUERY`, falls back to `GET_RECORD_QUERY`; re-raises auth errors |
| `matches_date_range(date_str, min_year, max_year)` | Pure function: parses ISO date, returns `True` if year in range |
| `build_advanced_search_where(**kwargs)` | Maps snake_case FAIR indicator params → camelCase `AdvancedSearchAttributes` dict; wraps string values in lists for LIST-type fields; omits `None` values |

### 3.7 Graph Utilities — `graph_utils.py` (215 lines)

#### Data Structures

**`NodeInfo`** (dataclass):
```python
key: str          # Node identifier (record ID as string)
label: str        # Human-readable name
registry: str     # "Database", "Standard", "Policy", "Collection"
record_type: str  # Specific type (e.g., "repository", "model/format")
status: str       # "ready", "deprecated", etc.
```

**`ParsedGraph`** (dataclass):
```python
nodes: dict[str, NodeInfo]                 # Node lookup by key
edges: list[tuple[str, str, str]]          # (source, target, relationship)
adj: dict[str, set[str]]                   # Undirected adjacency
out_adj: dict[str, list[tuple[str, str]]]  # Directed outgoing: node → [(neighbor, rel)]
in_adj: dict[str, list[tuple[str, str]]]   # Directed incoming: node → [(neighbor, rel)]
name: str                                   # Graph metadata label
```

#### Functions

| Function | Purpose |
|----------|---------|
| `parse_graph(data)` | Parses raw JSON from `GET_GRAPH_QUERY`, maps edge colors → relationships |
| `edge_weight(rel_type)` | Lookup semantic distance from `RELATIONSHIP_WEIGHTS` (default: 5.0) |
| `fetch_and_parse_graph(record_id)` | Async: fetch + parse in one call |
| `merge_graphs(a, b)` | Merge two ParsedGraphs; deduplicate nodes/edges; rebuild adjacency |
| `merge_multiple_graphs(graphs)` | Reduce-merge a list of graphs |
| `run_in_thread(fn, *args)` | Offload CPU-bound function to `asyncio.to_thread()` |

### 3.8 Formatters — `formatters.py` (832 lines)

| Function | Purpose |
|----------|---------|
| `escape_md_table(value)` | Escapes `\|` and newlines for safe markdown table cells |
| `format_record_summary(record)` | Compact markdown: name, type, status, truncated description, subjects, DOI |
| `format_record_detail(record)` | Full markdown: all fields including associations, licences, tags |
| `format_hierarchy_item(item)` | Formats subjects/domains: label, ID, IRI, parents, children, ancestors |
| `format_policy_detail(record)` | Policy-specific: mandate extraction status, mandate fields |
| `format_database_quality_profile(record, score, output_format)` | FAIR indicator breakdown with scoring components |
| `normalize_quality_score(registry, score, max_score)` | Normalizes registry-specific scores to 0–100 unified scale |
| `compute_fair_score_detailed(record)` | Counts FAIR indicators present; returns score, grade, confidence |

---

## 4. GraphQL API Layer

### 4.1 API Endpoint

```
URL:    https://api.fairsharing.org/graphql/
Auth:   X-GraphQL-Key header
Method: POST (JSON body with query + variables)
```

### 4.2 Query Constants (`queries.py` — 437 lines)

The server defines 28 GraphQL query constants, grouped by domain:

#### Record Queries

| Constant | GraphQL Operation | Key Fields |
|----------|------------------|------------|
| `SEARCH_RECORDS_QUERY` | `searchFairsharingRecords` | Full filter set; returns `{records, totalCount, totalPages}` |
| `SEARCH_RECORDS_COMPACT_QUERY` | `searchFairsharingRecords` | Lightweight (no licences/journals); includes `createdAt` |
| `GET_RECORD_QUERY` | `fairsharingRecord` | Full detail: subjects, domains, taxonomies, countries, orgs, publications, licences, associations |
| `GET_RECORD_WITH_ASSOCIATIONS_QUERY` | `fairsharingRecord` | Associations + reverse associations with relationship labels |
| `MULTI_TAG_FILTER_QUERY` | `multiTagFilter` | FAIR indicators, boolean flags, subjects, domains; **returns flat list** (not paginated) |
| `GET_GRAPH_QUERY` | `fairsharingGraph` | Raw JSON graph data (nodes + edges) |
| `GET_RECORD_TYPES_QUERY` | `recordTypes` | Record type definitions per registry |
| `GET_USER_QUERY` | `user` | Public profile only: id, username, orcid, deactivated, maintained records. Never email, graphqlKey, role or names |

#### Taxonomy Queries

| Constant | GraphQL Operation |
|----------|------------------|
| `LIST_SUBJECTS_QUERY` | `subjects` (paginated) |
| `SEARCH_SUBJECTS_QUERY` | `subjects` (text search) |
| `GET_SUBJECT_QUERY` | `subject` (by ID with hierarchy) |
| `LIST_DOMAINS_QUERY` | `domains` (paginated) |
| `SEARCH_DOMAINS_QUERY` | `domains` (text search) |
| `GET_DOMAIN_QUERY` | `domain` (by ID with hierarchy) |
| `LIST_TAXONOMIES_QUERY` | `taxonomies` (paginated) |
| `SEARCH_TAXONOMIES_QUERY` | `taxonomies` (text search) |
| `BROWSE_SUBJECTS_QUERY` | `browseSubjects` (full hierarchy tree) |

#### Organisation & Reference Queries

| Constant | GraphQL Operation |
|----------|------------------|
| `LIST_ORGANISATIONS_QUERY` | `organisations` (with countries) |
| `SEARCH_ORGANISATIONS_QUERY` | `organisations` (text search) |
| `LIST_COUNTRIES_QUERY` | `countries` |
| `LIST_LICENCES_QUERY` | `licences` |
| `GET_REGISTRIES_QUERY` | `registries` |
| `GET_LATEST_STATS_QUERY` | `latestStats` |
| `SEARCH_PUBLICATIONS_QUERY` | `publications` (text search) |
| `GET_RELATIONSHIP_LABELS_QUERY` | `recordAssociationLabels` |

#### Policy & Quality Queries

| Constant | GraphQL Operation | Special Fields |
|----------|------------------|----------------|
| `GET_POLICY_DETAIL_QUERY` | `fairsharingRecord` | Includes `metadata` field for mandate extraction |
| `GET_DATABASE_QUALITY_QUERY` | `fairsharingRecord` | Includes all 9 FAIR indicator fields |

#### Advanced Search Queries

| Constant | GraphQL Operation | Key Behaviour |
|----------|------------------|---------------|
| `ADVANCED_SEARCH_QUERY` | `advancedSearch` | Variable `$where: AdvancedSearchAttributes!` + `$q: String`; **returns flat list**; supports 50+ server-side filters (FAIR indicators, `objectTypes`, `registry`, `type`, boolean flags); no `metadata` field (avoid large payloads) |

### 4.3 API Quirks

1. **`multiTagFilter` returns a flat list**, not `{records, totalCount, totalPages}` like `searchFairsharingRecords`. Client-side pagination is required.
2. **`advancedSearch` also returns a flat list.** It supports `$where: AdvancedSearchAttributes!` for server-side FAIR indicator filtering, but the response has no pagination envelope. Three tools use it as primary path with `multiTagFilter` fallback: `assess_database_indicators`, `count_fair_records`, `advanced_filter_records`.
3. **No server-side date filtering.** Date ranges are implemented via client-side scanning (configurable via `max_scan`).
4. **Policy mandate data** lives in a nested `metadata` JSON blob, not flat fields. The `extract_policy_mandates()` helper denormalizes this.
5. **Graph data** is returned as a JSON string (or dict) with `nodes` and `edges` arrays. Edge "colors" encode relationship types.

---

## 5. Tool Modules — Complete Reference

All tools are async functions decorated with `@app.mcp.tool()`. Every tool:
- Returns `str` (either markdown or JSON)
- Accepts `output_format: str = "markdown"` parameter
- Calls `app.get_client()` at invocation time (not import time)

### 5.1 Search Tools — `search.py` (1,459 lines, 6 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 1 | `search_records` | query, registry, record_type, status, subjects, domains, taxonomies, countries, organisations, user_defined_tags, licences, journals, is_recommended, is_approved, is_maintained, has_publication, is_implemented, search_and, page, per_page, fallback_on_empty, output_format | Full-featured record search with progressive filter fallback on empty results |
| 2 | `search_records_by_license` | licence, registry, record_type, status, subjects, page, per_page, output_format | Search records by licence name (delegates to `search_records`) |
| 3 | `count_records` | query, registry, record_type, status, subjects, domains, taxonomies, countries, organisations, is_recommended, is_maintained, has_publication, is_implemented, search_and, min_year, max_year, output_format | Count matching records with client-side date filtering |
| 4 | `count_fair_records` | query, registry, record_type, subjects, domains, uses_persistent_identifier, has_preservation_policy, has_resource_sustainability, data_access, data_curation, recommends_database, recommends_standard, is_maintained, is_recommended, min_year, max_year, output_format | Count records matching FAIR quality indicator filters |
| 5 | `advanced_filter_records` | query, registry, record_type, status, subjects, domains, taxonomies, user_defined_tags, is_recommended, is_approved, is_maintained, has_publication, is_implemented, uses_persistent_identifier, has_preservation_policy, has_resource_sustainability, data_access, data_curation, data_deposition_condition, citation_to_publications, data_contact_info, data_versioning, recommends_database, recommends_standard, page, per_page, output_format | All `multiTagFilter` parameters exposed |
| 6 | `search_by_doi` | doi, output_format | DOI lookup with URL normalization (handles doi.org URLs and fairsharing.org URLs) |

### 5.2 Record Tools — `records.py` (1,587 lines, 9 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 7 | `get_record` | record_id, output_format | Full record detail. Also returns maintainers (id/username), organisations with relation / lead / ROR / grant, and from the `metadata` blob: support links, data access points & processes, associated tools, certifications & badges, cross-references, contacts, deprecation. Both formats carry the same data (shared `formatters.extract_record_details()`); empty categories are `[]` in JSON and listed in a markdown "Not recorded" line |
| 8 | `list_associations` | record_id, direction, label, registry, page, per_page, output_format | Complete, paginated list of a record's associations with exact `recordAssocLabel` labels (the API returns all associations in one response; pagination is client-side) |
| 9 | `get_record_graph` | record_id, summary_mode, output_format | Parse and analyze record's knowledge graph |
| 10 | `get_record_types` | bypass_cache, output_format | List all record types per registry |
| 11 | `filter_records_by_date` | query, min_year, max_year, registry, limit, use_updated_at, max_scan, output_format | Client-side date filtering with configurable scan depth |
| 12 | `get_records_batch` | record_ids (2–60), output_format | Bulk fetch multiple records by ID, with `maintainer_count` / `maintainer_ids` per record |
| 13 | `find_referencing_records` | record_id, relationship, registry, output_format | Reverse lookup: who references this record? |
| 14 | `resolve_identifier` | identifier, output_format | Resolve a FAIRsharing DOI, URL, or abbreviation to a record ID and canonical URL |
| 15 | `get_users` | user_ids (1–50), output_format | Public profile of FAIRsharing users by ID (username, ORCID, deactivated flag) and the records each maintains. One user: full list; several: 10 records each with exact `maintained_record_count`. Never retrieves email or other account data |

### 5.3 Taxonomy Tools — `taxonomy.py` (1,004 lines, 11 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 16 | `list_subjects` | page, per_page, bypass_cache, output_format | Paginated subject listing |
| 17 | `search_subjects` | query, output_format | Subject text search |
| 18 | `get_subject` | subject_id, output_format | Subject detail with hierarchy (parents, children, ancestors) |
| 19 | `list_domains` | page, per_page, bypass_cache, output_format | Paginated domain listing |
| 20 | `search_domains` | query, output_format | Domain text search |
| 21 | `get_domain` | domain_id, output_format | Domain detail with hierarchy |
| 22 | `list_taxonomies` | page, per_page, bypass_cache, output_format | Paginated species taxonomy listing |
| 23 | `search_taxonomies` | query, output_format | Taxonomy text search |
| 24 | `browse_subject_hierarchy` | output_format | Full hierarchical subject tree |
| 25 | `analyze_subject_landscape` | subject, include_deprecated, output_format | Resource distribution for a subject across registries |
| 26 | `analyze_taxonomy_landscape` | taxonomies, output_format | Compare resource coverage across species |

### 5.4 Organisation Tools — `organisations.py` (791 lines, 6 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 27 | `list_organisations` | page, per_page, bypass_cache, output_format | Paginated organisation listing |
| 28 | `search_organisations` | query, output_format | Organisation text search |
| 29 | `get_records_by_organisation` | organisation, registry, page, per_page, output_format | Records linked to an organisation |
| 30 | `list_countries` | page, per_page, bypass_cache, output_format | Country listing |
| 31 | `analyze_country_landscape` | country, subject, include_deprecated, output_format | Single country's FAIRsharing profile |
| 32 | `analyze_regional_distribution` | regions, subject, output_format | Compare resource counts across countries |

### 5.5 Standards Tools — `standards.py` (1,936 lines, 7 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 33 | `find_standards_for_database` | record_id, output_format | Standards used/implemented by a database |
| 34 | `find_databases_for_standard` | record_id, countries, output_format | Databases implementing a standard |
| 35 | `analyze_standard_adoption` | record_id, output_format | Adoption breakdown: databases split by relationship (implements / outputs / related) with distinct counts, policies, collections, standards |
| 36 | `get_standard_quality_profile` | record_id, output_format | Detailed quality scoring (0–10) with component breakdown |
| 37 | `compute_maturity_index` | subjects, min_adoption, damping, output_format | Platform-wide Standard Maturity Index with configurable weights |
| 38 | `find_emerging_standards` | subject, max_age_years, output_format | 3-category classification: emerging, recently-created-unadopted, old-unadopted |
| 39 | `find_endorsed_but_unadopted` | subjects, output_format | Standards recommended by policies but not implemented by databases |
| 37–39 | *(3 additional tools)* | | Standard trends and analysis |

### 5.6 Quality Tools — `quality.py` (1,407 lines, 7 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 40 | `assess_database_indicators` | query, subjects, domains, data_access, data_curation, ..., output_format | Find databases matching specific FAIR indicator criteria |
| 41 | `get_database_quality_profile` | record_id, output_format | Individual database FAIR indicator scorecard |
| 42 | `compare_databases_quality` | record_ids (2–90), output_format | Side-by-side FAIR score comparison |
| 43 | `rank_databases_by_quality` | subjects, domains, countries, max_results, output_format | Ranked databases by FAIR quality score |
| 44 | `get_unified_quality_score` | record_id, output_format | Any record type → normalized 0–100 score |
| 45 | `compare_unified_quality` | record_ids (2–100), output_format | Cross-registry quality comparison on unified 0–100 scale |
| 46 | `get_comprehensive_quality_profile` | record_id, output_format | Domain-specific comprehensive scoring with weighted components |

*Private helper:* `_compute_quality_for_record(record_id)` — dispatches to the appropriate registry scorer, normalizes to 0–100. Lives in `quality.py` (not `helpers.py`) to avoid circular import.

### 5.7 Policy Tools — `policies.py` (1,784 lines, 7 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 47 | `get_policy_details` | record_id, output_format | Full policy with mandate extraction |
| 48 | `compare_policies_by_country` | countries (2–30), policy_type, subject, max_per_country (1–50; countries × max_per_country ≤ 150), output_format | Cross-country policy comparison with mandate aggregation |
| 49 | `analyze_policy_mandates` | countries, subject, policy_type, max_policies, output_format | Mandate level distribution across filtered policy set |
| 50 | `trace_policy_impact` | policy_id, output_format | Transitive impact: policy → standards → databases |
| 51 | `find_policy_gaps` | policy_ids, output_format | Identify missing mandate coverage areas |
| 52 | `get_policy_quality_profile` | record_id, output_format | Policy quality scoring (0–10) with component breakdown |
| 53 | `detect_policy_conflicts` | policy_ids (2–55), output_format | Compare policies across 11 mandate/coverage/timing fields with severity ratings |

### 5.8 Graph Tools — `graph.py` (1,194 lines, 7 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 54 | `analyze_record_ecosystem` | record_id, output_format | Group relationships by type and registry |
| 55 | `find_record_connections` | record_id_1, record_id_2, output_format | How two records connect in the knowledge graph |
| 56 | `find_graph_hubs` | record_id, top_n, output_format | Identify hub nodes by degree centrality |
| 57 | `get_relationship_types` | output_format | All relationship type labels |
| 58 | `get_collection_contents` | record_id, output_format | Records contained in a Collection |
| 59 | `trace_influence_chain` | record_id, max_depth, output_format | BFS relationship traversal tracking chains by depth |
| 60 | `detect_circular_dependencies` | record_id, output_format | Cycle detection in the relationship graph |

### 5.9 Graph Analysis Tools — `graph_analysis.py` (3,039 lines, 13 tools)

*See [Section 6: Graph Analysis Engine](#6-graph-analysis-engine) for detailed algorithm documentation.*

| # | Tool | Parameters | Algorithm | Summary |
|---|------|-----------|-----------|---------|
| 61 | `find_semantic_path` | record_id_1, record_id_2, prefer, output_format | Dijkstra | Shortest weighted path |
| 62 | `compute_pagerank` | record_id, top_n, damping, iterations, output_format | PageRank | Influence ranking |
| 63 | `detect_communities` | record_id, max_iterations, min_community_size, seed, output_format | Label Propagation | Cluster detection |
| 64 | `find_similar_records` | record_id, projection_side, top_n, output_format | Bipartite Projection | Jaccard similarity |
| 65 | `find_multiple_paths` | record_id_1, record_id_2, k, output_format | Yen's K-Shortest | Alternative paths |
| 66 | `compute_betweenness_centrality` | record_id, output_format | Brandes' Algorithm | Bridge node detection |
| 67 | `find_dependency_clusters` | record_id, output_format | Tarjan's SCC | Strongly connected components |
| 68 | `find_cross_graph_path` | record_id_a, record_id_b, output_format | Merge + Dijkstra | Paths across two neighborhoods |
| 69 | `analyze_path_criticality` | record_id_1, record_id_2, output_format | Dijkstra + Brandes | Critical node identification |
| 70 | `analyze_graph_comprehensive` | record_id, additional_seed_ids (≤50), output_format | Combined | PageRank + communities + centrality in one call |
| 71 | `find_path_across_graphs` | record_ids, output_format | Multi-merge + Dijkstra | Paths across N neighborhoods |
| 72 | `explore_expanded_graph` | record_id, depth (1–3), max_seeds, output_format | Multi-hop BFS + merge | Progressive graph expansion |
| 73 | `build_topic_graph` | subject, registry, max_seeds, output_format | Search + merge + analyze | Topic-level aggregate graph |

### 5.10 Comparison Tools — `comparison.py` (2,062 lines, 9 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 74 | `compare_records` | record_id_1, record_id_2, output_format | Side-by-side: shared/unique subjects, domains, taxonomies, orgs |
| 75 | `compare_multiple_records` | record_ids (2–35), output_format | Multi-record comparison matrix |
| 76 | `compare_subject_landscapes` | subjects (2–75), include_deprecated, output_format | Registry distribution comparison across subjects |
| 77 | `analyze_deprecation_impact` | record_id, output_format | Downstream impact of deprecation |
| 78 | `check_policy_database_compliance` | policy_id, database_ids, output_format | Standards compliance per database |
| 79 | `compare_collections` | collection_ids, output_format | Collection content overlap (Jaccard similarity) |
| 80 | `find_compliant_standards` | policy_ids (2–75), database_ids (≤75), output_format | Multi-policy multi-database standards intersection |
| 81 | `assess_dmp_compliance` | policy_id, database_ids (1–75), output_format | Full DMP compliance workflow with gap analysis and recommendations |
| 82 | `analyze_transitive_impact` | record_id, max_depth (1–5), output_format | Multi-hop BFS impact analysis (capped at 100 API calls) |
| 83–85 | *(3 additional tools)* | | Cross-record analysis |

### 5.11 Discovery Tools — `discovery.py` (2,374 lines, 14 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 83 | `recommend_tools` | query, max_suggestions, output_format | Token-based tool recommendation with synonym expansion |
| 84 | `suggest_workflow` | intent, output_format | Multi-step workflow template matching (7 templates) |
| 85 | `find_orphan_records` | registry, orphan_type, subjects, countries, min_year, max_year, max_results, output_format | Find unconnected records |
| 86 | `search_publications` | query, output_format | Publication search |
| 87 | `get_registries` | output_format | Registry types and descriptions |
| 88 | `aggregate_by_field` | field, status, max_values, output_format | Record counts by dimension (registry, subject, domain, country) |
| 89 | `list_licences` | page, per_page, output_format | Available licences |
| 90 | `get_statistics` | detailed, output_format | Platform-level statistics |
| 91 | `suggest_related_resources` | record_id, output_format | Find similar records by shared metadata |
| 92 | `find_databases_by_standard` | standard_id, standard_name, max_results, output_format | Reverse lookup: databases implementing a standard |
| 93 | `suggest_graph_starting_points` | query, registry, subjects, max_candidates, output_format | Rank records by graph richness for analysis |
| 94 | `find_deprecated_resources` | query, registry, output_format | 3-tier progressive fallback for deprecated records |
| 95 | `check_api_health` | output_format | API key + connectivity + response time verification |
| 96 | `explain_fairsharing` | topic, output_format | Static reference docs (6 topics, no API call) |

**Static data structures in discovery.py:**
- `TOOL_CATALOG`: ~100 entries of `(tool_name, description)` for keyword matching
- `TOOL_SYNONYMS`: 12 synonym groups for query expansion
- `WORKFLOW_TEMPLATES`: 7 predefined multi-step workflows

### 5.12 Curator Tools — `curator.py` (367 lines, 2 tools)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 97 | `audit_metadata_completeness` | record_id, output_format | Single-record metadata audit scorecard |
| 98 | `batch_audit_metadata` | query, registry, limit (2–100), min_year, max_year, output_format | Bulk metadata audit with failure tracking |

*Private helper:* `_audit_record_completeness(record)` — registry-specific completeness checklists.

### 5.13 Skill Tools — `skills.py` (2 tools) and `skill_library.py`

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 99 | `list_skills` | output_format | Index of the bundled skills: name, when to use, specialist tools |
| 100 | `get_skill` | name, output_format | One skill's playbook (Markdown body of its `SKILL.md`) |

Skills live in `src/fairsharing_mcp/skills/<name>/SKILL.md` (Agent Skills format: front
matter `name`, `description`, `allowed-tools`, then Markdown). `skill_library.py` parses
them (`load_skills`, `get_skill`), renders the always-visible index (`skills_index`) and
defines `CORE_TOOLS`, the chat's slim starting toolset. They are the single source of
procedural guidance for every consumer:

| Consumer | How it gets skills |
|----------|--------------------|
| Streamlit chat / REPL (`clients/providers/openai_agents.py`) | Index in the system prompt; a local `load_skill` function tool; with `CHAT_TOOLSET=slim` the MCP `tool_filter` shows `CORE_TOOLS` plus the `allowed-tools` of loaded skills (re-evaluated every turn). The server's own skill tools are hidden from the chat. |
| Any MCP client (Claude, VS Code, Copilot Studio) | `FAIRSHARING_INSTRUCTIONS` tells the model to call `fairsharing_list_skills` / `fairsharing_get_skill` |
| `fairsharing_ask` | Same index and `load_skill`, slim toolset, in-process |

The OpenAI Agents SDK does **not** pass MCP server `instructions` to the model, so guidance
added only to `FAIRSHARING_INSTRUCTIONS` never reaches our own chat; that is why the chat
carries the skills index itself.

Computed scores and grades (FAIR score, unified/comprehensive quality, standard and policy
quality profiles, adoption health, metadata completeness) are printed with
`formatters.ESTIMATE_NOTE` next to them, and JSON carries `score_note`. In graded tests
models quoted these as FAIRsharing's own ratings when the caveat sat at the end.

### 5.14 Ask Tool — `ask.py` (1 tool, optional)

| # | Tool | Parameters | Summary |
|---|------|-----------|---------|
| 101 | `ask` | question (3–4000 chars) | Our own agent answers the whole question: loads skills, calls this server's tools in-process, returns a direct answer, table, caveats and record links |

Registered only when `FAIRSHARING_ASK_ENABLED=true` and `openai-agents` is installed. It
uses `OPENAI_API_KEY`, `OPENAI_BASE_URL` and `LLM_MODEL` (default `openai/chat-latest`) via
the Responses API. Tools are called with `app.mcp.call_tool`, so the agent shares the
server's cache and 5 req/s budget. The agent never sees `fairsharing_ask` itself. Limits:
`FAIRSHARING_ASK_TIMEOUT_SECONDS` (default 100, below Copilot Studio's 120 s),
`FAIRSHARING_ASK_MAX_CONCURRENCY` (default 2) and `FAIRSHARING_ASK_MAX_TURNS` (default 30).
Every call logs its outcome, seconds, model calls, tokens and skills to stderr. Measured
live: 17 s and about 76k tokens for a three-skill curation question.

---

## 6. Graph Analysis Engine

### 6.1 Architecture

All graph analysis operates on **local neighborhood graphs** — the graph visible from a single record's perspective (1 API call). This is a fundamental architectural constraint: the FAIRsharing API does not expose a global graph endpoint.

Tools include prominent scope caveats in their output:
> *"Scope: This analysis covers only the local neighborhood graph of the seed record. Metrics like PageRank and betweenness reflect local structure, not platform-wide importance."*

Multi-seed tools (`explore_expanded_graph`, `build_topic_graph`, `analyze_graph_comprehensive` with `additional_seed_ids`) mitigate this by fetching and merging multiple neighborhoods.

### 6.2 Algorithms

All CPU-bound algorithms are offloaded to thread pool via `asyncio.to_thread()` to avoid blocking the event loop.

#### Dijkstra — Weighted Shortest Path (`find_semantic_path`)

Uses `RELATIONSHIP_WEIGHTS` for edge costs (lower = stronger relationship):

| Relationship | Weight | Semantic Meaning |
|-------------|--------|-----------------|
| implements | 1.0 | Direct adoption (strongest) |
| recommends | 1.5 | Policy endorsement |
| extends | 1.8 | Technical extension |
| profiles | 2.0 | Profiling relationship |
| outputs | 2.0 | Output generation |
| collects | 2.5 | Data collection |
| shares_data_with | 2.5 | Data sharing |
| deprecates | 3.0 | Supersession |
| related_to | 4.0 | Generic association |
| other | 5.0 | Unclassified (weakest) |

#### PageRank — Influence Ranking (`compute_pagerank`)

Uses `RELATIONSHIP_INFLUENCE_WEIGHTS` for edge transfer (higher = more influence):

| Relationship | Weight |
|-------------|--------|
| implements | 1.0 |
| recommends | 0.8 |
| extends | 0.7 |
| profiles | 0.6 |
| outputs | 0.5 |
| shares_data_with | 0.5 |
| collects | 0.4 |
| related_to | 0.3 |
| deprecates | 0.2 |
| other | 0.2 |

Default parameters: `damping=0.85`, `iterations=20`.

#### Label Propagation — Community Detection (`detect_communities`)

Weighted label propagation with:
- Deterministic seeding (default `seed=42`) for reproducible results
- Modularity Q computation (Newman-Girvan) for community quality assessment
- Configurable `min_community_size` to filter noise

#### Bipartite Projection — Similarity (`find_similar_records`)

Projects the standard-database bipartite network onto one side to compute Jaccard similarity between records sharing common neighbors.

#### Yen's K-Shortest Paths (`find_multiple_paths`)

Finds the top K alternative paths between two nodes, each progressively longer/weaker than the previous.

#### Brandes' Algorithm — Betweenness Centrality (`compute_betweenness_centrality`)

Identifies bridge nodes — records that appear on many shortest paths and whose removal would fragment the network.

#### Tarjan's SCC — Dependency Clusters (`find_dependency_clusters`)

Iterative (non-recursive) implementation of Tarjan's strongly connected components algorithm. Identifies groups of records with mutual dependencies.

### 6.3 Multi-Seed Graph Operations

| Tool | Mechanism | Use Case |
|------|-----------|----------|
| `analyze_graph_comprehensive` | Merges seed + additional_seed_ids | Combined analysis of related records |
| `explore_expanded_graph` | Multi-hop BFS expansion (depth 1–3) | Progressive neighborhood discovery |
| `build_topic_graph` | Search by subject → fetch graphs → merge | Topic-level network structure |
| `find_cross_graph_path` | Merge 2 neighborhoods → pathfind | Find connections across records |
| `find_path_across_graphs` | Merge N neighborhoods → pathfind | Multi-record connectivity |

---

## 7. Quality Scoring System

### 7.1 Three-Tier Scoring Architecture

```
Tier 1: Basic Scoring (per-registry)
  _score_standard()     → 0–10 (identity, maintenance, adoption)
  _score_policy()       → 0–10 (mandates, coverage, recommendations)
  FAIR indicators       → 0–9  (9 database indicators)

Tier 2: Comprehensive Scoring (per-registry)
  _score_standard_comprehensive()   → 0–14 (5 weighted components)
  _score_policy_comprehensive()     → 0–12 (5 weighted components)
  _score_database_comprehensive()   → 0–14 (4 weighted components)

Tier 3: Unified Scoring (cross-registry)
  normalize_quality_score()  → 0–100 (any registry to common scale)
  Letter grades: A+(≥90), A(≥80), B(≥65), C(≥50), D(≥35), F(<35)
```

### 7.2 Database FAIR Indicators (9 fields)

| Indicator | API Field | Measures |
|-----------|-----------|----------|
| Data access condition | `dataAccessCondition` | How data can be accessed |
| Data curation | `dataCuration` | Manual/automated curation |
| Data deposition condition | `dataDepositionCondition` | How data is deposited |
| Citation to publications | `citationToRelatedPublications` | Publication linkage |
| Data contact information | `dataContactInformation` | Findability of contacts |
| Data versioning | `dataVersioning` | Version management |
| Data preservation policy | `dataPreservationPolicy` | Long-term preservation |
| Resource sustainability | `resourceSustainability` | Ongoing viability |
| Persistent identifier | `usesPersistentIdentifier` | DOI/handle usage |

### 7.3 Comprehensive Weights

**Standard Comprehensive (max 14.0):**

| Component | Weight | Measures |
|-----------|--------|----------|
| `adoption_breadth` | 4.0 | Implementers + recommenders |
| `identity_access` | 3.0 | Homepage, DOI, description |
| `maintenance` | 3.0 | Status, isMaintained |
| `temporal_health` | 2.0 | Recency of updates |
| `community_engagement` | 2.0 | Publications, subject breadth |

**Policy Comprehensive (max 12.0):**

| Component | Weight | Measures |
|-----------|--------|----------|
| `mandate_specificity` | 4.0 | Mandate fields defined |
| `recommendation_coverage` | 3.0 | Standards + databases recommended |
| `compliance_infrastructure` | 2.0 | Monitoring, guidance, timing |
| `geographic_coverage` | 1.5 | Countries covered |
| `temporal_health` | 1.5 | Recency of updates |

**Database Comprehensive (max 14.0):**

| Component | Weight | Measures |
|-----------|--------|----------|
| `fair_indicators` | 9.0 | All 9 FAIR indicator fields |
| `community_trust` | 2.0 | Policy recommendations + standard implementations |
| `temporal_health` | 1.5 | Update recency |
| `metadata_completeness` | 1.5 | Publications, description, DOI, licences |

### 7.4 Confidence Metadata

`compute_fair_score_detailed()` returns confidence levels:

| Confidence | Condition |
|------------|-----------|
| `high` | All 9 indicators present |
| `medium` | 5–8 indicators present |
| `low` | < 5 indicators present |

---

## 8. Output Format System

All tools support dual output via the `output_format` parameter:

### 8.1 Markdown Output (default)

Human-readable formatted text with:
- Headers (`##`, `###`)
- Tables (`| Column | ... |`)
- Bold/italic emphasis
- Numbered lists for ranked results
- Pagination hints (`Page X of Y`)
- Scope caveats and methodology disclaimers

### 8.2 JSON Output (`output_format="json"`)

Machine-readable structured data via `json.dumps(data, indent=2)`. Each tool defines its own schema. Typical pattern:

```python
@app.mcp.tool()
async def some_tool(record_id: int, output_format: str = "markdown") -> str:
    # ... gather data ...

    if output_format == "json":
        return json.dumps({
            "record_id": record_id,
            "data": structured_data,
        }, indent=2)

    # ... format markdown ...
    return "\n".join(lines)
```

**Design decisions:**
- JSON branches placed **before** markdown assembly (early return)
- Error/validation messages always return plain text (not JSON)
- Serialization helpers: `_subject_to_dict()`, `_domain_to_dict()`, `_org_to_dict()`, etc.

---

## 9. Configuration Reference

### 9.1 Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `FAIRSHARING_API_KEY` | Yes | — | API key from https://fairsharing.org |
| `FAIRSHARING_API_URL` | No | `https://api.fairsharing.org/graphql/` | Custom API endpoint |
| `FAIRSHARING_MAX_PER_PAGE` | No | 50 | Results per API page (1–50) |
| `FAIRSHARING_MAX_SCAN` | No | 2000 | Max records scanned for date filtering (50–50,000) |
| `FAIRSHARING_TRUNCATION_WARNING` | No | true | Show truncation warnings |
| `FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS` | No | 20 | Max associations shown |
| `FAIRSHARING_DISPLAY_MAX_ORGANISATIONS` | No | 10 | Max organisations shown |
| `FAIRSHARING_DISPLAY_MAX_PUBLICATIONS` | No | 10 | Max publications shown |
| `FAIRSHARING_DISPLAY_MAX_TAXONOMIES` | No | 20 | Max taxonomies shown |
| `FAIRSHARING_DISPLAY_MAX_SUBJECTS` | No | 5 | Max subjects in summaries |
| `FAIRSHARING_DISPLAY_MAX_DOMAINS` | No | 5 | Max domains in summaries |
| `FAIRSHARING_DISPLAY_MAX_CHILDREN` | No | 30 | Max hierarchy children |
| `FAIRSHARING_DISPLAY_MAX_RECOMMENDED` | No | 30 | Max recommended items |
| `FAIRSHARING_DISPLAY_MAX_DESCRIPTION_CHARS` | No | 300 | Description character limit |
| `CHAT_TOOLSET` | No | `slim` | Chat clients: `slim` (core tools + skill-unlocked tools) or `full` |
| `FAIRSHARING_ASK_ENABLED` | No | off | `true` registers `fairsharing_ask` |
| `FAIRSHARING_ASK_TIMEOUT_SECONDS` | No | 100 | Time budget per `fairsharing_ask` call (10–600) |
| `FAIRSHARING_ASK_MAX_CONCURRENCY` | No | 2 | Simultaneous `fairsharing_ask` calls (1–16) |
| `FAIRSHARING_ASK_MAX_TURNS` | No | 30 | Model turns per `fairsharing_ask` call (3–60) |

### 9.2 Client Defaults

| Setting | Default | Configurable Via |
|---------|---------|-----------------|
| Rate limit | 5.0 RPS | `FAIRsharingClient(rate_limit_rps=...)` |
| Burst size | 3 | `FAIRsharingClient(rate_limit_burst=...)` |
| Cache TTL | 300s | `FAIRsharingClient(cache_ttl=...)` |
| Cache max entries | 500 | `FAIRsharingClient(cache_maxsize=...)` |
| Request timeout | 30s | `FAIRsharingClient(timeout=...)` |
| Max retries | 3 | `FAIRsharingClient(max_retries=...)` |

**Per-call overrides** (passed to `client.query()`):

| Parameter | Type | Purpose |
|-----------|------|---------|
| `timeout` | `float \| None` | Override timeout for this call only |
| `max_retries` | `int \| None` | Override retry count for this call only |

`advancedSearch` calls use `timeout=90, max_retries=1` to fit within the MCP client's 120-second hard limit while allowing enough time for large result sets.

---

## 10. Test Infrastructure

### 10.1 Overview

| Metric | Value |
|--------|-------|
| Test file | `tests/test_server.py` |
| Shared fixtures | `tests/conftest.py` |
| Test class | `TestFAIRsharingServer(unittest.IsolatedAsyncioTestCase)` |
| Total tests | 398 |
| Test runner | pytest (not a declared dependency — see 10.6) |
| CI | GitHub CodeQL default setup only; the test suite is **not** run in CI |

### 10.2 Universal Mock Pattern

Every test that reaches the API patches the single dependency injection point (the four exceptions are listed in 10.6):

```python
@patch("fairsharing_mcp.app.get_client")
async def test_example(self, mock_get_client):
    mock_client = AsyncMock()
    mock_get_client.return_value = mock_client

    # Configure response(s)
    mock_client.query.return_value = {"searchFairsharingRecords": {...}}
    # Or for multi-call workflows:
    mock_client.query.side_effect = [response1, response2, response3]

    # Call tool
    result = await some_tool(param1)

    # Assert
    self.assertIn("expected text", result)
```

### 10.3 Shared Fixtures (`conftest.py`)

| Factory | Purpose | Key Fields |
|---------|---------|------------|
| `make_record(**overrides)` | Base record factory | id, name, abbreviation, registry, type, status, doi, subjects, domains, associations |
| `make_standard(**overrides)` | Standard record | registry="Standard", type="model/format" |
| `make_policy(**overrides)` | Policy record | 15 mandate fields pre-populated |
| `make_search_result(records, total, pages)` | Search response envelope | `searchFairsharingRecords: {records, totalCount, totalPages}` |
| `make_advanced_search_result(records)` | advancedSearch response envelope | `advancedSearch: [...]` flat list |

### 10.4 Graph Test Helpers

```python
@staticmethod
def _make_graph(nodes_spec, edges_spec, name="TestGraph"):
    """Build graph data from compact specs.
    nodes_spec: [(key, label, registry, record_type), ...]
    edges_spec: [(source, target, color), ...]
    """

def _graph_mock(self, graph_data):
    """Pre-configured mock returning {"fairsharingGraph": {"data": graph_data}}"""
```

### 10.5 Assertion Strategy

Tests validate **semantic content** via substring matching rather than exact output formatting:

```python
self.assertIn("Page 1 of 3", result)   # Pagination
self.assertIn("GenBank", result)        # Record presence
self.assertIn("implements", result)     # Relationship decoded
self.assertIn("60.0%", result)          # Score computation
```

This approach tolerates layout changes while catching logic regressions.

### 10.5a List-parameter limits

Every list-parameter limit lives in `constants.py` (`MAX_*`) and is used for both the
published schema (`maxItems` / `maximum`, which MCP clients enforce) and the in-code
check. `TestListLimitSchemaMatchesCode` fails if they diverge. Before this, several
schemas advertised more than the code accepted (e.g. 50 vs 10), and two silently cut
input short (graph seeds to 10, `max_per_country` to 25).

Values are the largest that fit two budgets, measured against the live API (Dec 2026,
5 req/s, cache off): **≤ ~60 s per call** (half the 120 s tool timeout in `clients/`) and
**≤ ~60,000 characters** in the larger output format (under the 25,000-token MCP output
cap). At the limits, measured: 15–50 s, ≤ 17,100 tokens (o200k proxy). The rationale per
tool is in the comment above the constants. Re-measure before raising any limit.

### 10.6 Running Tests

pytest is **not** declared in `pyproject.toml` or `requirements.txt`, so the project
virtual environment (`.venv`, created by `uv sync`) does not contain it. A bare
`python -m pytest` only works if the `python` on your PATH has both pytest and this
package installed; otherwise it fails with `No module named pytest` or
`No module named 'fairsharing_mcp'`. The reliable form adds pytest for the run only:

**`FAIRSHARING_API_KEY` must be set (any value).** Four tests call `app.get_client()`
without patching it, so they fail with *"FAIRSHARING_API_KEY environment variable is not
set"* when no key is available: `test_compare_policies_by_country_too_few`,
`test_search_organisations_empty_query`, `test_search_subjects_empty_query`,
`test_suggest_graph_starting_points_clamping`. A local `.env` satisfies this (`app.py`
calls `load_dotenv()`); in a fresh clone or CI use `FAIRSHARING_API_KEY=dummy`. No test
makes a real network call.

```bash
# Full suite (expected: 398 passed)
uv run --with pytest python -m pytest tests/test_server.py

# Single test
uv run --with pytest python -m pytest tests/test_server.py::TestFAIRsharingServer::test_search_records -v

# By keyword
uv run --with pytest python -m pytest tests/test_server.py -k "pagerank" -v

# Lint + format
ruff check src/ tests/
ruff format src/ tests/
```

---

## 11. Deployment

### 11.1 Local Development

```bash
# Install
uv sync

# Run the MCP server (stdio transport — typically launched by MCP client)
uv run fairsharing-mcp

# Or as a remote HTTP MCP endpoint (/mcp on FASTMCP_HOST:FASTMCP_PORT, default 0.0.0.0:8000)
MCP_TRANSPORT=streamable-http uv run fairsharing-mcp

# Or via Python entry point
python -m fairsharing_mcp.server

# Or chat UI at / and MCP endpoint at /mcp together on one port (what Azure runs)
uv run --with streamlit --with openai-agents fairsharing-serve
```

### 11.1a Streamlit Chat UI

A browser-based conversational interface ships in the `clients/` package.

**Prerequisites:**

```bash
# Create .env in project root
echo "FAIRSHARING_API_KEY=your-key" > .env
# If using the OpenAI Agents provider:
# echo "OPENAI_API_KEY=your-key" >> .env
```

**Start:**

```bash
streamlit run clients/app.py
```

Opens at `http://localhost:8501`.

**Client package structure:**

```
clients/
├── app.py                  # Streamlit entry point
├── base.py                 # AbstractProvider base class
├── config.py               # Provider configuration loader (.env / env vars)
├── history.py              # ConversationHistory (message list wrapper)
├── conversation_logger.py  # Logs turns to logs/conversations/
├── repl.py                 # Terminal REPL alternative to Streamlit
├── requirements.txt        # Client-only dependencies (streamlit, etc.)
└── providers/
    ├── __init__.py         # Provider registry / factory
    └── openai_agents.py    # OpenAI Agents SDK provider with FAIRsharing SYSTEM_PROMPT
```

**Provider:** `openai_agents.py` connects to the local MCP server via the OpenAI Agents SDK (`openai-agents`). The `SYSTEM_PROMPT` instructs the model to:
- Always include FAIRsharing URLs as markdown hyperlinks
- Cite the specific tool used for each fact
- Self-verify output before responding

**Environment variables for client:**

| Variable | Default | Description |
|----------|---------|-------------|
| `LLM_PROVIDER` | `openai` | Provider to use (`openai` is the only one implemented) |
| `OPENAI_API_KEY` | — | OpenAI API key (required for openai_agents) |
| `LLM_MODEL` | `openai/chat-latest` | Model id; must be served by `OPENAI_BASE_URL` (check `GET <base>/models`) |
| `FAIRSHARING_MCP_COMMAND` | `uv` | Command to launch MCP server |
| `FAIRSHARING_API_KEY` | — | Passed to the MCP subprocess |
| `CONVERSATION_LOG_DIR` | `logs/conversations/` | Where to write conversation logs |

### 11.2 MCP Client Configuration

**Local (stdio):** the client starts the server itself. Add to your MCP client's
configuration (e.g., Claude Desktop `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "fairsharing": {
      "command": "uv",
      "args": ["run", "fairsharing-mcp"],
      "env": {
        "FAIRSHARING_API_KEY": "your-api-key-here"
      }
    }
  }
}
```

**Remote (Streamable HTTP):** connect to a deployed server, e.g. the production one at
`https://mcp.fairsharing.org/mcp`, with a key from `MCP_API_KEYS` (see 11.3b). For
example, VS Code `mcp.json`:

```json
{ "servers": { "fairsharing": {
    "type": "http",
    "url": "https://mcp.fairsharing.org/mcp",
    "headers": { "X-API-Key": "<key>" } } } }
```

Setups for Copilot Studio and Codex are in 11.3c.

### 11.3 Deployment and CI

There are **no GitHub Actions workflows** in the repository. The earlier workflows were
removed: `.github/workflows/deploy.yml` in commit `87f9383` ("Remove manual workflow, using
Deployment Center") and `.github/workflows/main_fairsharing.yml` in commit `3251681`.

- **Deployment** is configured in Azure App Service **Deployment Center** (outside this
  repository). The App Service build (Oryx) installs dependencies and runs `startup.sh`.
- **`startup.sh`** installs `requirements.txt` and the package, then runs
  `python -m fairsharing_mcp.serve` (see 11.3b). By default this serves **both** the chat UI
  and the MCP endpoint from one App Service on port 8000.
- **Production** (`https://mcp.fairsharing.org`) runs on FAIRsharing's own Linux server,
  not Azure: systemd + nginx, deployed from `main` (see 11.3b, "Production setup").
  Test changes locally and merge them into `main` before they are deployed; the server
  should not run unmerged feature branches.
- **CI checks:** GitHub CodeQL *default setup* (configured in the repository settings, not
  a workflow file) runs on pull requests. **Nothing runs the test suite or ruff
  automatically** — run them locally before merging (see 10.6).

### 11.3b Combined deployment (`fairsharing_mcp/serve.py`)

One command deploys both services. `DEPLOY_MODE` (an App Service application setting)
selects what is served:

| `DEPLOY_MODE` | `/` | `/mcp` | Equivalent before this change |
|---|---|---|---|
| `both` (default) | chat UI | MCP endpoint | (new) |
| `mcp` | 404 | MCP endpoint | `MCP_TRANSPORT=streamable-http` |
| `ui` | chat UI, per-session stdio MCP server | (Streamlit page) | the default |

How `both` works:

- One uvicorn process listens on `PORT` (else `WEBSITES_PORT`, else 8000). An ASGI router
  sends `/mcp` to FastMCP's streamable-HTTP app and **every other path** to a reverse proxy.
- The proxy forwards HTTP and WebSockets to Streamlit. Streamlit runs as a supervised child
  process on `127.0.0.1:UI_INTERNAL_PORT` (default 8501), so it is not reachable from
  outside. If it exits, the supervisor restarts it with backoff while `/mcp` keeps serving.
  Until it is back, `/` returns a 503 "starting" page that retries itself.
- **The chat uses the shared `/mcp`.** The child gets `MCP_TRANSPORT=streamable-http` and
  `MCP_SERVER_URL=http://127.0.0.1:<PORT>/mcp`. Before, each chat session spawned its own
  stdio MCP server with its own cache and rate limit. Now all chat sessions and external MCP
  clients share **one** client, cache and 5 req/s budget toward FAIRsharing. That is gentler
  on FAIRsharing, but heavy concurrent use queues on the same budget.
- **WebSocket security:** Streamlit sees every proxied connection as coming from loopback,
  so it can no longer compare the browser's Origin with its Host itself. The proxy does
  that check instead (honouring `X-Forwarded-Host`) and refuses cross-origin connections
  (close code 1008). Streamlit's XSRF token and session id travel in the WebSocket
  subprotocol list and cookies, which are forwarded unchanged.
- DNS-rebinding protection stays **off** on `/mcp`, as in the previous HTTP deployment,
  because Azure's front end presents several host names.

**Authentication on `/mcp`** (every mode that serves it, including
`MCP_TRANSPORT=streamable-http uv run fairsharing-mcp`):

- A request must carry a key from `MCP_API_KEYS` in `X-API-Key: <key>` or
  `Authorization: Bearer <key>`. Otherwise it gets **401** with a JSON message. Keys are
  compared in constant time.
- `MCP_API_KEYS` is comma-separated, so a key can be rotated without downtime.
- **Fails closed:** with no key configured, every `/mcp` request is refused and an error is
  logged at startup. `MCP_AUTH_DISABLED=true` opens it, for local development only.
- The chat at `/` is not password-protected. In `both` mode it reaches `/mcp` with a random
  key generated at each start and passed only to its own process (`MCP_API_KEY`), so it
  needs no setup. Anyone who can open the chat page can still use the tools *through the
  chat*; the key protects direct MCP access.

**Setting it up on Azure (maintainer steps):**

1. Generate a key: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
   Store it in your password manager.
2. Azure portal → the App Service → **Settings → Environment variables → App settings →
   + Add**. Name `MCP_API_KEYS`, value the key → **Apply**, then **Apply** → **Confirm**.
   The app restarts.
3. The server URL is the App Service's **Default domain** (Overview page) or its custom
   domain, plus `/mcp`: `https://<your-app>.azurewebsites.net/mcp`.
4. Check: `curl -i -X POST https://<your-app>.azurewebsites.net/mcp` returns `401`;
   the same request with `-H "X-API-Key: <key>"` no longer returns 401.

**Setting it up on a self-hosted Linux server:** the same settings are plain environment
variables.

1. Put them in the project folder's `.env` (or in the service's environment, e.g. a systemd
   `Environment=` / `EnvironmentFile=` line), for example `MCP_API_KEYS=<key>`. Variables
   set in the environment take precedence over `.env`.
2. Start from the project folder: `./startup.sh`, or `fairsharing-serve` with that folder as
   the working directory. The launcher reads `.env` from the **working directory**, so this
   also works when the package was installed with `pip install .`.
3. The server URL is `https://<server-host>/mcp`. If it sits behind nginx or another reverse
   proxy, the proxy must pass `/mcp` and WebSocket upgrades (for the chat) through to
   `PORT`, forward `Host` or `X-Forwarded-Host`, and preferably terminate HTTPS. The API key
   must not travel over plain HTTP outside the server.
4. Restart the service after changing `.env`.

**Production setup at `mcp.fairsharing.org`** (confirmed December 2026):

- A systemd service runs, from `/home/fairsharing/fairsharing-mcp`:
  `ExecStart=/bin/bash -lc 'cd /home/fairsharing/fairsharing-mcp && . ./.venv/bin/activate && uv run --extra chat python -m fairsharing_mcp.serve'`.
  It does **not** use `startup.sh`, which is written for Azure and runs `pip install` on
  every start. Previously the service ran `streamlit run clients/app.py`, which serves the
  chat but no `/mcp`.
- `.env` sets `PORT=8000` and `MCP_API_KEYS`; `DEPLOY_MODE` is unset (so `both`).
- nginx's `proxy_pass` points at port **8000** (the combined server), not 8501. Pointing it
  at 8501 sends every path, including `/mcp`, to Streamlit: `/mcp` then returns the chat
  page to a GET and **405** to an MCP POST. The nginx block also needs the WebSocket upgrade
  headers (for the chat) and `proxy_buffering off;` (so MCP responses stream).
- `--extra chat` matters: without it `uv` does not install `openai-agents`, and an old
  version left over from a manual install fails with "InputTokensDetails cache_write_tokens
  Field required" once `openai` is newer.
- Updating: `git checkout main && git pull && uv sync --extra chat`, then restart the
  service (`systemctl --user restart <name>`, or the `sudo` system form).
- Check: `curl -i -X POST https://mcp.fairsharing.org/mcp` returns **401** with
  "Missing or invalid API key"; the chat at `/` answers a question.

**Connecting Copilot Studio (Research Companion Copilot):** in the agent → **Tools →
Add a tool → New tool → Model Context Protocol**. Fill in Server name, Server description
and **Server URL** = `https://<your-app>.azurewebsites.net/mcp`. For Authentication choose
**API key**, Type **Header**, header name **`X-API-Key`** → **Create**. When the connection
is created, paste the key. Other MCP clients (Claude Desktop, VS Code) send the same header.

**Two ways for Copilot to use the server.** (a) Copilot's model drives the tools itself,
guided by the server instructions and the skill tools. (b) Set
`FAIRSHARING_ASK_ENABLED=true` (with `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `LLM_MODEL` and
`openai-agents` installed) and Copilot can hand the whole question to `fairsharing_ask`,
where our own agent and skills answer it. (b) gives our tested answer quality, but every
Copilot question then spends **our** LLM key and FAIRsharing request budget: watch the
`fairsharing_ask` log lines. Copilot can see both; to make it prefer (b), say so in the
Copilot agent's instructions.

**Rotating a key:** set `MCP_API_KEYS=<new>,<old>`, update every client to `<new>`, then
set `MCP_API_KEYS=<new>`. Giving each client (Copilot, Codex, …) its own key lets you
revoke one without affecting the others.

- The launcher depends on `websockets` (bounded `<18`, matching Streamlit). It never imports
  Streamlit or `clients/`; the UI is a separate process.

**Moving the two existing App Services over.** Both currently run `startup.sh`, so a
redeploy switches each one to `both` and **both existing URLs keep working**. Each URL then
serves the chat at `/` and the MCP endpoint at `/mcp`. Per app:

- **Chat app** (currently `MCP_TRANSPORT` unset): no setting change is needed. It gains `/mcp`.
- **Before redeploying either app, set `MCP_API_KEYS`** (steps above). Otherwise `/mcp`
  answers 401 to every external client until it is set. The chat keeps working either way.
- **MCP app** (currently `MCP_TRANSPORT=streamable-http`): `/mcp` keeps its URL but now needs the key. To serve the
  chat there too it needs the chat's settings (`OPENAI_API_KEY`, `OPENAI_BASE_URL`,
  `LLM_MODEL`) and **Web sockets = On** (Configuration → General settings). To keep it
  MCP-only, set `DEPLOY_MODE=mcp`.
- To consolidate on one App Service later, point the second custom domain at the first app
  and retire the second. Nothing in this repository needs to change for that.
- `MCP_TRANSPORT` is now ignored by `startup.sh`; only `DEPLOY_MODE` selects the mode.

### 11.3c Connecting Copilot Studio and Codex

**Copilot Studio (Research Practice Companion).** The connection is set up as in 11.3b
(API key, Header, `X-API-Key`). Two things to know:

- **Copilot Studio uses at most 70 tools from one MCP server** and silently drops the rest
  (the activity trace shows `"reasonCode":"LimitTools"`). The server lists 100, and the
  dropped ones included core tools such as `search_records` and `get_record`, so the bot
  answered from memory. Fix used on the Research Practice Companion: on the tool's page,
  turn **Allow all** off and switch off these 32 tools, leaving 68 (every core and skill
  tool stays on): `get_record_graph`, `analyze_transitive_impact`,
  `suggest_graph_starting_points`, `find_record_connections`, `find_graph_hubs`,
  `get_relationship_types`, `trace_influence_chain`, `detect_circular_dependencies`,
  `find_semantic_path`, `compute_pagerank`, `detect_communities`, `find_similar_records`,
  `find_multiple_paths`, `find_cross_graph_path`, `find_path_across_graphs`,
  `compute_betweenness_centrality`, `analyze_path_criticality`,
  `find_dependency_clusters`, `analyze_graph_comprehensive`, `explore_expanded_graph`,
  `build_topic_graph`, `compare_collections`, `list_domains`, `search_domains`,
  `get_domain`, `list_taxonomies`, `search_taxonomies`, `analyze_taxonomy_landscape`,
  `recommend_tools`, `suggest_workflow`, `check_api_health`, `find_databases_by_standard`
  (all prefixed `fairsharing_`). Then **Save** and **Publish**.
- With **Allow all** off, tools added to the server later start **switched off** in Copilot
  Studio, and only 2 more fit under 70. Switch one off for each one switched on.
- Copilot cites only its knowledge sources, never tool output. Tell it in the agent's
  instructions to use the FAIRsharing tool for FAIRsharing questions and to cite the
  record link from the tool result.

**Codex.** Settings → MCP servers → **Connect to a custom MCP**: Name `fairsharing`, Type
**Streamable HTTP**, URL `https://mcp.fairsharing.org/mcp`, then **either** a header
`X-API-Key` = the key **or** "Bearer token env var" = the name of an environment variable
holding the key (the server accepts `Authorization: Bearer`). Use only one of the two: an
env var that is not set can break the connection. A header stores the key in Codex's
settings in plain text.

In both cases the client's own model calls our tools, so **our OpenAI key is not used**
unless `fairsharing_ask` is enabled and called.

### 11.3a Committed build artifacts

Two archives committed in `87f9383` (February 2026) are still tracked at the repo root.
Nothing in the repository references them, and `startup.sh` does not use them:

| File | Size | Contents |
|------|------|----------|
| `deploy.zip` | ~20 MB (60 MB unpacked, 1,919 files) | A February 2026 snapshot of the project: 1,838 files are a bundled `.venv`; also `src/`, `clients/`, `tests/`, caches, and `.claude/` (including `settings.local.json` and an agent definition). It contains **no** `.env` and no API keys (checked — only the `.env.example` placeholders). |
| `logs.zip` | ~23 KB (21 files) | Azure App Service log files (`LogFiles/kudu`, `LogFiles/webssh`) from 9 February 2026. |

They make every clone ~20 MB larger. Removing them with `git rm` stops tracking them
going forward but leaves them in history.

### 11.4 Project Structure

```
fairsharing-mcp/
├── pyproject.toml                    # Build config, dependencies, linting rules
├── CLAUDE.md                         # Developer guidance for AI assistants
├── .env.example                      # Environment variable template
├── src/
│   └── fairsharing_mcp/
│       ├── __init__.py               # Package init
│       ├── server.py                 # Entry point (25 lines)
│       ├── serve.py                  # Deployment launcher: UI at /, MCP at /mcp (DEPLOY_MODE)
│       ├── app.py                    # FastMCP instance + client singleton (271 lines)
│       ├── client.py                 # GraphQL client with rate limiting, cache, retry (407 lines)
│       ├── config.py                 # Environment-based configuration (100 lines)
│       ├── validation.py             # Input validation utilities (68 lines)
│       ├── queries.py                # 28 GraphQL query constants (452 lines)
│       ├── constants.py              # Weights, thresholds, validation sets (286 lines)
│       ├── formatters.py             # Output formatting + scoring (1,255 lines)
│       ├── helpers.py                # Fallback fetchers, mandate extraction (256 lines)
│       ├── graph_utils.py            # ParsedGraph, merge, thread offloading (278 lines)
│       └── tools/
│           ├── __init__.py           # Imports all 12 modules (16 lines)
│           ├── search.py             # 6 tools — Search, DOI lookup (1,459 lines)
│           ├── records.py            # 8 tools — Record detail, batch fetch, resolve (1,430 lines)
│           ├── taxonomy.py           # 11 tools — Subjects, domains, species (1,004 lines)
│           ├── organisations.py      # 6 tools — Orgs, countries, regions (791 lines)
│           ├── standards.py          # 7 tools — Maturity, adoption, emerging (1,936 lines)
│           ├── quality.py            # 7 tools — FAIR indicators, unified scoring (1,407 lines)
│           ├── policies.py           # 7 tools — Mandates, compliance, conflicts (1,784 lines)
│           ├── graph.py              # 7 tools — Ecosystem, connections, chains (1,194 lines)
│           ├── graph_analysis.py     # 13 tools — PageRank, communities, paths (3,039 lines)
│           ├── comparison.py         # 9 tools — DMP compliance, impact (2,062 lines)
│           ├── discovery.py          # 14 tools — Workflows, health, orphans (2,374 lines)
│           └── curator.py            # 2 tools — Metadata auditing (367 lines)
├── tests/
│   ├── conftest.py                   # Shared fixtures
│   └── test_server.py               # 378 tests
├── clients/                          # Optional chat UI + client library
│   ├── app.py                        # Streamlit chat interface
│   ├── base.py                       # AbstractProvider
│   ├── config.py                     # Client configuration
│   ├── history.py                    # Conversation history
│   ├── conversation_logger.py        # Turn logger
│   ├── repl.py                       # Terminal REPL
│   ├── requirements.txt              # Client dependencies
│   └── providers/
│       ├── __init__.py
│       └── openai_agents.py          # OpenAI Agents SDK provider
└── Documentation/
    ├── images/
    └── TECHNICAL_DOCUMENTATION.md    # This document
```

---

## 12. Design Decisions & Trade-offs

### 12.1 Architectural Decisions

| Decision | Rationale | Trade-off |
|----------|-----------|-----------|
| **Single-file test suite** | Simple mocking pattern, single patch target | 9,308 lines in one file; harder to navigate |
| **No networkx dependency** | Zero external deps for graph algorithms; full control over weights | More code to maintain; limited to implemented algorithms |
| **Client-side date filtering** | API lacks date filter support | Requires scanning up to 50,000 records; higher API usage |
| **Flat list from multiTagFilter** | API design (not our choice) | Must handle differently from paginated search responses |
| **Token bucket rate limiter** | Better burst behavior than fixed delay | Slightly more complex than simple `asyncio.sleep()` |
| **Opportunistic date indexing** | Avoids redundant API calls for date lookups | Memory grows with usage; no TTL on index entries |
| **Pure-function scorers** | Testable without mocking; composable | Must be kept in sync with API field changes |
| **`_compute_quality_for_record` in quality.py** | Avoids tools→helpers→tools circular import | Less intuitive location than helpers.py |

### 12.2 Scoring Methodology Caveats

All scoring weights are **heuristic, not empirically calibrated**. Output includes methodology disclaimers:

- Comprehensive weights are tuned based on FAIRsharing relationship semantics
- Changing weight ratios can significantly alter rankings
- Unified 0–100 normalization assumes linear scaling across registries
- Confidence levels reflect data completeness, not score accuracy

### 12.3 Graph Analysis Limitations

1. **Local scope**: Every graph tool operates on a single record's neighborhood (1–2 API calls). PageRank and betweenness centrality reflect local structure only.
2. **Edge colors as relationships**: The API encodes relationships via CSS colors in graph data. Color-to-relationship mapping is maintained in `EDGE_COLOR_TO_RELATIONSHIP`.
3. **No global graph**: There is no API endpoint for the full FAIRsharing graph. Multi-seed tools (`explore_expanded_graph`, `build_topic_graph`) partially mitigate this by merging local neighborhoods.
4. **CPU-bound algorithms**: All graph algorithms run in `asyncio.to_thread()` to avoid blocking the event loop, but they still consume CPU time proportional to graph size.

### 12.4 API Resilience

| Strategy | Implementation |
|----------|---------------|
| **Fallback queries** | Policy and database quality tools try detailed queries first, fall back to basic query |
| **Auth error separation** | `FAIRsharingAuthError` is never swallowed — surfaces config issues immediately |
| **Progressive filter relaxation** | `search_records` with `fallback_on_empty=True` progressively drops filters |
| **Failure tracking** | `batch_audit_metadata` reports "X of Y failed" when individual fetches fail |
| **Health check** | `check_api_health` verifies connectivity, auth, and response time |

---

*Generated from codebase analysis of fairsharing-mcp v0.1.0 — 100 tools (+ optional `fairsharing_ask`), 398 tests, 28 GraphQL query constants, 4 skills.*
