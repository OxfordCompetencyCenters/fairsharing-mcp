# The FAIRsharing MCP server: mini version

This folder holds the smallest working version of the FAIRsharing MCP server: one file,
`server.py`, with two tools and under 20 lines of code. Read it before the real server in
`src/fairsharing_mcp/`, which has 100 tools.

## What it does

- **FAIRsharing** (https://fairsharing.org) is a registry of research data standards,
  databases and policies. Each entry is a *record*.
- **MCP** (Model Context Protocol) lets an AI assistant call outside *tools*. This file is
  an MCP server; the AI application is the client.
- **GraphQL** is the FAIRsharing API's query language. Every query goes to one address,
  and names exactly the fields it wants back.

So each tool turns an AI's request into a GraphQL query and returns the answer.

## The code

| Lines | What it does |
|---|---|
| 3–6 | Imports: `httpx` sends web requests, `FastMCP` builds the MCP server. |
| 8 | Creates the server. |
| 11–16 | `ask()`: sends a query with your API key in the `X-GraphQL-Key` header, stops on an HTTP error, and returns the `data` part of the answer. |
| 19–23 | Tool 1, `search_records`: finds up to 10 records matching some text, and returns each one's ID, name and registry. |
| 26–30 | Tool 2, `get_record`: returns one record's details from its ID. |
| 33–34 | Starts the server over stdio when you run the file. |

`@mcp.tool()` turns a function into a tool. The AI reads the function's name, its inputs
and its docstring to decide when to call it, so the docstring matters.

The two tools are the ones used most: an AI usually searches first, then reads the record
it found.

## Running it

You need Python 3.10+, `uv`, and a FAIRsharing API key (register at fairsharing.org).

```bash
cd mini
uv run --env-file ../.env server.py
```

`--env-file ../.env` reads `FAIRSHARING_API_KEY` from the repository's `.env`. The server
then waits silently for an MCP client on standard input; that is normal.

To use it from an MCP client such as Claude Desktop or VS Code, give the client this command:

```bash
uv run --directory /full/path/to/fairsharing-mcp/mini --env-file ../.env server.py
```

Try asking: "Find ArrayExpress in FAIRsharing and give me its DOI." The AI should call
`search_records`, then `get_record`, and answer `10.25504/FAIRsharing.6k0kwd`.

## What the real server adds

The mini version leaves these out on purpose. Each is in `src/fairsharing_mcp/`:

- **Rate limit, cache and retries** (`client.py`): at most 5 requests a second, answers kept
  for 5 minutes, and failed requests tried again.
- **GraphQL errors** (`client.py`): the API can reply "200 OK" with an `errors` list and no
  data. Here that shows up as a Python error; the real server explains it.
- **98 more tools** (`tools/`): filters, relationships, policies, quality scores, graphs.
- **Readable output**: markdown or JSON, with notices whenever a list is cut short.
- **Skills** (`skills/`): written step-by-step guides the AI loads for harder questions.
- **A web endpoint with an API key** (`serve.py`): `/mcp` for remote clients such as
  Copilot Studio.

## Exercises

1. Add `subjects { label }` to the `get_record` query. What does the AI now tell you?
2. Change `perPage: 10` to `perPage: 3` and ask a broad question. What happens?
3. Add a third tool that returns one record by its DOI. Hint: look for `DOI` in
   `src/fairsharing_mcp/queries.py`.
