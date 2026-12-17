# The FAIRsharing MCP server: mini version

This folder is a small, working copy of the FAIRsharing MCP server, for new joiners to read
before the real code in `src/fairsharing_mcp/` (about 23,700 lines and 100 tools). It keeps
the real server's layers and rules, with **six files of at most 20 lines of code each**
(blank lines, comments and docstrings not counted) and **two tools**.

## Background

- **FAIRsharing** (https://fairsharing.org) is a registry of research data standards,
  databases and policies. Each entry is a *record*, and records are linked by named
  relationships such as "implements" or "recommends".
- **MCP** (Model Context Protocol) lets an AI assistant call outside *tools*. This folder is
  an MCP server; the AI application (Claude, Copilot Studio, Codex…) is the client.
- **GraphQL** is the FAIRsharing API's query language. Every query goes to one address and
  names exactly the fields it wants back.

## The files, and the real files they stand for

| Mini file | Real file(s) | What it does |
|---|---|---|
| `client.py` | `client.py` | Sends GraphQL queries: rate limit, cache, retries, error checks. |
| `queries.py` | `queries.py` | The GraphQL query texts. |
| `app.py` | `app.py`, `config.py`, `constants.py`, `formatters.py` | The MCP server object, the shared client, limits, and output helpers. |
| `tools.py` | `tools/search.py`, `tools/records.py` | The two tools: `fairsharing_search_records` and `fairsharing_get_record`. |
| `analysis.py` | `graph_utils.py`, `tools/graph_analysis.py` | PageRank over one record's neighbourhood (a plain function here, not a tool). |
| `serve.py` | `server.py`, `serve.py` | The starting point: stdio, or a web endpoint guarded by an API key. |
| `skills/registry-counting/SKILL.md` | `skills/*/SKILL.md` | A written playbook that tells the AI how to count records correctly. |

Files import each other in one direction only:
`serve.py → tools.py → app.py → client.py`, with `queries.py` used by tools and analysis.
`app.py` never imports a tools file, so the imports can never go round in a circle.

## How one question travels

1. The AI decides to call `fairsharing_get_record` with `record_id=1845`.
2. Before our code runs, MCP checks the input against the rules in `Field(...)`
   (for example, `per_page` must be 1–50). A bad input is refused straight away.
3. The tool asks `app.get_client()` for the one shared client and sends `RECORD_QUERY`.
4. The client waits for a free rate-limit slot, checks its cache, sends the query, and
   retries if FAIRsharing's server fails.
5. The tool turns the answer into short markdown, with a notice if a list was shortened,
   and returns it to the AI.

## File by file

**`client.py`**
- **Rate limit:** each request books the next free 0.2-second slot, so we send at most 5
  requests a second. This is our own limit, to be kind to FAIRsharing.
- **Cache:** answers are kept for 5 minutes, so asking again costs nothing.
- **Retries:** only server failures (5xx) are retried, 3 attempts with a growing pause. A
  rejected API key (401) stops at once, because retrying cannot fix it.
- **GraphQL errors:** FAIRsharing can answer "200 OK" with an `errors` list. The client
  raises those as errors instead of returning nothing.

**`queries.py`**: each query asks for exactly the fields a tool needs. Maintainers are asked
for by id and username only, never email: that is private account data.

**`app.py`**
- `mcp`: the server object. Its instructions include the skill, so every client sees it.
- `get_client()`: one client for all tools, so they share one cache and one rate limit.
- `MAX_PER_PAGE`, `MAX_RELATIONSHIPS`: limits live in one place. The tool schema and the
  code both read them, so they cannot disagree.
- `truncation_notice()`: a shortened list always says the true total and how to see the
  rest, e.g. "_Showing 20 of 25 relationships…_". Without the total, an AI concludes the
  rest does not exist.
- `record_url()`: built from the DOI, because a numeric id does not give the right page.

**`tools.py`**: `@app.mcp.tool(...)` registers a function as a tool. The AI reads its name,
inputs and docstring to decide when to use it, so the docstring matters.
- `fairsharing_search_records`: text search, optionally by registry, page by page, with the
  true total.
- `fairsharing_get_record`: one record with its maintainers and relationships. The list is
  capped, but the count stays exact.

**`analysis.py`**: FAIRsharing's graph gives each link a colour, not a name, so colours map
to weights. `pagerank()` scores records by how much importance flows into them. It runs in a
separate thread (`asyncio.to_thread`), so a long calculation cannot block other requests.
The scores cover one record's neighbourhood, not all of FAIRsharing.

**`serve.py`**: importing `tools` is what registers the tools. Over stdio, messages travel on
stdin and stdout, which is why the code never uses `print()`. As a web server, `ApiKeyCheck`
accepts `X-API-Key: <key>` or `Authorization: Bearer <key>`, and **fails closed**: if
`MCP_API_KEYS` is empty, nobody gets in. `hmac.compare_digest` compares keys in constant
time, so timing cannot reveal a key.

## Running it

You need Python 3.10+, `uv`, and a FAIRsharing API key in the repository's `.env` file as
`FAIRSHARING_API_KEY=...` (register at fairsharing.org).

```bash
cd mini
uv run --env-file ../.env serve.py                     # stdio: waits silently for an MCP client
MCP_TRANSPORT=streamable-http MCP_API_KEYS=choose-a-key \
  uv run --env-file ../.env serve.py                   # web: http://localhost:8000/mcp
```

For an MCP client that starts the server itself (Claude Desktop, VS Code), use:
`uv run --directory /full/path/to/fairsharing-mcp/mini --env-file ../.env serve.py`

Try asking: "Find ArrayExpress in FAIRsharing. Who maintains it, and what is its web page?"
The AI should call both tools and answer with maintainers `arrayexpress1` and `ugis` and
https://fairsharing.org/FAIRsharing.6k0kwd.

To try the graph analysis from Python:

```bash
uv run --env-file ../.env python -c "import asyncio, analysis; print(asyncio.run(analysis.top_records(1845, top=5)))"
```

## What the real server adds

- **98 more tools**: filters, policies, quality scores, comparisons, curation and graph tools.
- **JSON output**: every real tool can also return JSON, carrying everything the markdown shows.
- **Fallback queries**: if a detailed query fails, a simpler one is tried.
- **Network retries**: the real client also retries timeouts and lost connections.
- **Exact relationship names**: graph colours are corrected with the record's own labels.
- **Four skills**, loaded on demand with `fairsharing_list_skills` and `fairsharing_get_skill`.
- **The chat page**: `serve.py` also runs the Streamlit chat at `/` next to `/mcp`.
- **398 tests** in `tests/test_server.py`.

## Exercises

1. Add `subjects { label }` to `RECORD_QUERY` and show the subjects in `get_record`.
2. Set `FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS=5` and ask for ArrayExpress again. What does the
   notice say?
3. Call `fairsharing_search_records` with `per_page=500`. Who refuses it, and why does that
   happen before any request reaches FAIRsharing?
4. Turn `analysis.top_records` into a third tool. Which rules from `tools.py` should it follow?
