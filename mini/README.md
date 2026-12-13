# The FAIRsharing MCP server: mini version

Welcome. This folder holds a small, working version of the FAIRsharing MCP server. It is
meant to be read before the real code base, which is much larger (about 23,700 lines of
Python and 100 tools in `src/fairsharing_mcp/`).

The mini version has the same layers as the real server and follows the same rules, but it
shows each idea only once. It has 5 Python files of at most 75 lines each. It is written for
readers with little Python experience, so it uses plain loops and `if` statements, one step
per line, and comments that explain why the code does what it does.

This guide walks through every file. By the end, you should be able to explain how a
question from an AI assistant becomes a FAIRsharing API request, and how the answer comes
back. You should also know where to find the full version of each idea in the real code.

## Contents

1. Background: FAIRsharing, MCP and GraphQL
2. Setting up and running the server
3. The big picture
4. File by file: `client.py`
5. File by file: `app.py`
6. File by file: `tools.py`
7. File by file: `analysis.py`
8. File by file: `serve.py`
9. The skill file and `pyproject.toml`
10. Rules to take into the real code
11. From the mini version to the real code
12. Known limitations
13. Exercises
14. Glossary

## 1. Background: FAIRsharing, MCP and GraphQL

**FAIRsharing** (https://fairsharing.org) is a curated registry of research data standards,
databases and data policies. Each entry is called a *record*. Records belong to a
*registry*, such as Standard, Database, Policy or Collection. Records are linked to each
other by named relationships such as "implements", "recommends" or "collects".

**MCP**, the Model Context Protocol, is a standard way for an AI assistant to use outside
tools. An MCP *server* (this project) offers a list of *tools*. An MCP *client* (for example
an AI chat application) reads that list, and the AI model decides when to call a tool and
with which inputs. The server runs the tool and sends back text for the model to read.

**GraphQL** is the query language of the FAIRsharing API. Instead of calling a different web
address for each kind of data, we send every query to one address
(`https://api.fairsharing.org/graphql/`). The query names exactly the fields we want, and
the API returns them as JSON.

So the whole job of this server is to turn an MCP tool call into a GraphQL query, and to
turn the GraphQL answer into text that an AI model can use.

## 2. Setting up and running the server

You need:

- Python 3.10 or newer
- `uv`, the Python package manager used in this repository
- a FAIRsharing API key, which you get by registering at https://fairsharing.org

Put the key in the repository's `.env` file as `FAIRSHARING_API_KEY=...`. The mini server
finds that file by itself, even though it sits one folder up, so you do not need to export
the key.

Install the dependencies once:

```bash
cd mini
uv sync
```

There are two ways to run the server.

**Over stdio**, the usual way for an AI application on your own computer:

```bash
uv run serve.py
```

The server then waits silently. It is not stuck: it is waiting for an MCP client to send it
messages through standard input. An MCP client that starts servers itself needs only this
command, which works from any folder:

```bash
uv run --directory /full/path/to/fairsharing-mcp/mini serve.py
```

**As a web server**, the way the real server runs in production:

```bash
MCP_TRANSPORT=streamable-http MCP_API_KEYS=choose-a-key uv run serve.py
```

The MCP endpoint is then `http://localhost:8000/mcp`. Every request must send the header
`X-API-Key: choose-a-key`. Set `PORT` to use a different port.

## 3. The big picture

The folder contains:

- `client.py`: talks to the FAIRsharing API
- `app.py`: the MCP server object and the pieces every tool shares
- `tools.py`: two tools, for searching and for reading one record
- `analysis.py`: one tool that finds the most important records around a record
- `serve.py`: the starting point; it also holds the skills tool and the API key check
- `skills/registry-counting/SKILL.md`: an example skill (a written playbook for the AI)
- `pyproject.toml`: the dependencies and the lint settings

The files import each other in one direction only:

```
serve.py  →  tools.py and analysis.py  →  app.py  →  client.py  →  FAIRsharing API
```

`app.py` never imports `tools.py` or `analysis.py`. If it did, the imports would form a
circle (app imports tools, and tools import app), and Python could fail to start the
server. The real code follows the same rule.

### The journey of one request

Here is what happens when an AI assistant asks for record 217 by calling
`fairsharing_get_record`:

1. The MCP client sends a tool call to the server, with `record_id=217`.
2. The MCP library checks the input against the tool's rules (for example, the id must be
   1 or more). Bad input is rejected here, before our code runs.
3. `get_record()` in `tools.py` runs. It calls `fetch_record(217)` in `app.py`.
4. `fetch_record()` gets the shared client from `get_client()` and asks it to run the
   detailed record query.
5. `Client.query()` in `client.py` waits for the rate limit, sends the query to FAIRsharing,
   tries again if needed, and returns the `data` part of the answer.
6. Back in `get_record()`, the answer is turned into markdown (or JSON, if requested).
7. The MCP library sends that text back to the client, and the AI model reads it.

For record 217 the markdown answer is:

```
# MIAME Notation in Markup Language (Standard, ready)
https://fairsharing.org/FAIRsharing.gaegy8
- extends: Extensible Markup Language
```

## 4. File by file: `client.py`

This file mirrors `src/fairsharing_mcp/client.py`. It knows nothing about MCP. Its only job
is to send GraphQL queries to FAIRsharing safely.

**Settings (lines 14 to 17).** The API address, the pause between requests (0.2 seconds,
which means at most 5 requests per second), how long a cached answer is kept (300 seconds)
and how many times a request is tried (3). The limit of 5 requests per second is our own
choice, to avoid overloading FAIRsharing. Their API does not ask for it.

**Two error types (lines 20 to 25).** `FAIRsharingError` covers any failure.
`FAIRsharingAuthError` is the special case of a rejected API key. Because it is a
*subclass* of `FAIRsharingError` (line 24), any code that catches `FAIRsharingError` also
catches it, unless it catches the auth error first. Section 5 shows why that matters.

**Setting up the client (lines 28 to 34).** `httpx.AsyncClient` is the object that makes web
requests. We create it once and reuse it, which is faster than opening a new connection for
every request. It sends our key in the `X-GraphQL-Key` header, which is how FAIRsharing
identifies us. The client also keeps an empty cache, the time of the last request, and a
*lock*.

**The rate limit (lines 36 to 41).** The lock lets only one caller at a time run this
method. Inside it, we work out how long it has been since the last request. If it has been
less than 0.2 seconds, we sleep for the difference. Then we record the new time. If several
tools run at the same moment, they queue at the lock and pass through one by one, 0.2
seconds apart. `time.monotonic()` is a clock that only moves forwards, so it is safe for
measuring gaps even if the computer's clock is changed.

**Sending a query (lines 43 to 73).** This is the main method. It works in three stages.

First, the cache (lines 45 to 49). If the caller asked for caching, and we have a saved
answer for exactly the same query and variables that has not expired, we return it without
contacting FAIRsharing at all.

Second, the attempts (lines 51 to 71). We try up to 3 times. Each attempt waits for the rate
limit, then sends the query. Then:

- If there was no answer at all (a network problem or a timeout), `response` is `None`, and
  we try again.
- If the status is 401, the key was rejected. We stop at once with `FAIRsharingAuthError`,
  because trying again cannot fix a wrong key.
- If the status is 200, the request worked. GraphQL can still report problems inside a
  successful answer, in an `errors` field, so we check for that (line 64). If the caller
  asked for caching, we save the answer with its expiry time. Then we return the `data`
  part.
- Any other status, for example 429 ("too many requests") or 500 ("server error"), leads to
  another try.

Between attempts we pause for 2 seconds, then 4 seconds (line 71). A growing pause gives a
busy server time to recover. This is a simple form of what is called *exponential backoff*.

Third, if all 3 attempts fail, we raise `FAIRsharingError` (line 73).

None of the mini tools switch the cache on, so in practice every call goes to FAIRsharing.
The real code uses caching in 13 places, for data that rarely changes, such as the lists of
registries and licences. Exercise 6 asks you to switch it on.

## 5. File by file: `app.py`

This file mirrors `app.py`, `queries.py`, `constants.py`, `config.py`, `formatters.py` and
`helpers.py` in the real code. It holds everything the tools share.

**Logging (line 8).** Log messages go to *stderr*, never to *stdout*. When the server runs
over stdio, stdout carries the MCP messages themselves. A stray `print()` would put text in
the middle of those messages and break the connection. That is why the real code never uses
`print()`.

**Settings from the environment (line 16).** `load_dotenv()` reads the `.env` file and makes
its values available through `os.getenv()`.

**The MCP server object (line 19).** `FastMCP` comes from the official MCP Python library.
This single object is the server, and every tool attaches itself to it (section 6 shows
how). The `instructions` text is sent to every client when it connects, as general guidance
for the AI model.

**Limits (lines 22 and 23).** `MAX_PER_PAGE` is the largest page any tool may ask for.
Keeping it in one place means the limit that clients are told about and the limit the code
enforces can never drift apart. `MAX_RELATIONSHIPS_SHOWN` is how many relationships a
record shows. It is read from the environment variable
`FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS`, with 20 as the default, so it can be changed without
editing code.

**The record queries (lines 25 to 36).** Two GraphQL queries for one record. The detailed
query also asks for maintainers and relationships. The basic query asks only for the core
fields. For maintainers we request only `id` and `username`. The API could also return their
email address, but that is private account data, so we never ask for it.

**The shared client (lines 38 to 48).** `get_client()` creates the `Client` the first time
any tool needs it, and returns the same one every time after that. An object created once
and shared like this is called a *singleton*. Because there is only one client, all tools
share one connection, one cache and one rate limit. If no API key is set, it raises a clear
error instead of failing later in a confusing way.

**The truncation notice (lines 51 to 55).** Whenever a tool shows only part of a list, it
must give the true total and say how to see the rest, for example "Showing 20 of 1042
relationships. Raise FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS to see more." If nothing was left
out, the function returns an empty string. This rule exists because, in the real project,
an AI client once read a shortened list without a total and wrongly concluded that the rest
of the data was not available.

**Fetching a record with a fallback (lines 58 to 75).** This follows a pattern the real code
uses for policies and databases. We try the detailed query first. Then:

- If it works, we return the record.
- If the API key was rejected (`FAIRsharingAuthError`), we raise the error again (line 64).
  A configuration problem must not be hidden behind a fallback, or nobody would notice it.
- If anything else goes wrong, we log a warning and move on to the basic query.

Python checks `except` blocks in order, and the auth error comes first. That order matters:
the auth error is also a `FAIRsharingError`, so it would otherwise be caught by the second
block and quietly lead to the fallback.

If the basic query also fails, we return `None`, which the tools treat as "no such record".
If it works, we mark the record with `partial = True` (line 74), so the tool can tell the
reader that some fields are missing.

## 6. File by file: `tools.py`

This file mirrors `tools/search.py` and `tools/records.py`. It defines two tools.

**How a tool is made.** A tool is an ordinary `async` function with a *decorator* above it:

```python
@app.mcp.tool(name="fairsharing_search_records")
async def search_records(...):
```

The decorator registers the function with the server object from `app.py`. Nothing in our
code ever calls `search_records()` directly. The MCP library calls it when a client asks for
that tool.

The function's parameters become the tool's inputs. Each one is described with `Field(...)`
from the Pydantic library: a default value, a description for the AI model, and rules such
as `ge=1` ("greater than or equal to 1") or `le=app.MAX_PER_PAGE` ("less than or equal to
50"). The MCP library turns these into a *JSON schema*, which clients receive. For example,
a client sees `per_page` as:

```json
{"default": 20, "maximum": 50, "minimum": 1, "title": "Per Page", "type": "integer"}
```

A parameter with no default value, such as `query` (line 29), is required. If a client sends
input that breaks a rule, such as `per_page=500`, the library rejects it before our function
runs.

The function's docstring (the text in triple quotes just below the `def` line) becomes the
tool's description. The AI model reads it to decide when to use the tool, so it must be clear
and accurate.

**The search query (lines 13 to 18).** Search takes free text, an optional list of
registries, a page number and a page size. It returns `totalCount` (the number of matching
records across all pages) and the records on the current page.

**Record web addresses (lines 21 to 24).** Every record mentioned to a user should come with
its web address. The address is built from the record's DOI: for example,
`10.25504/FAIRsharing.gaegy8` becomes `https://fairsharing.org/FAIRsharing.gaegy8`. It
cannot be built from the numeric id, because the id and the address do not match. Some
records have no DOI yet, such as record 6225, which is still in development. For those we
say so, rather than invent an address.

**The search tool (lines 27 to 44).** It sends the query, reads the total and the records,
and builds the answer line by line. The first line always gives the true total (for
example, "58 records found"), and the last line adds a truncation notice if there are more
pages.

**The record tool (lines 47 to 75).** It fetches the record using `fetch_record()`. If that
returns `None`, it says that no record has that id.

A record can have a very large number of relationships: record 6225 (Life Science
Standards) had 1,042 when this guide was written. So the tool keeps only the first
`MAX_RELATIONSHIPS_SHOWN` of them (line 58), but always reports the full number.

The tool can answer in two formats, chosen by `output_format`:

- **JSON (lines 60 to 65)**, for programs and for AI models that process the data further.
  It contains everything the markdown version shows. `maintainers` is always present, as an
  empty list `[]` when there are none, so a reader can tell "none" apart from "not
  retrieved". `relationship_count` gives the true total next to the shortened list.
- **Markdown (lines 67 to 75)**, for reading. It has a heading, the web address, one line
  per relationship, the truncation notice and, if the basic query was used, a note saying so.

## 7. File by file: `analysis.py`

This file mirrors `graph_utils.py`, `tools/graph.py` and `tools/graph_analysis.py`. It
defines one tool, which answers the question: around this record, which records matter
most?

**The graph.** FAIRsharing can return a *graph* for a record: the records around it (the
*nodes*) and the relationships between them (the *edges*). For record 217, this graph held
4,230 records and 20,582 edges. It covers only this record's neighbourhood, not the whole
of FAIRsharing, and the tool's description says so.

**Edges have colours, not names (lines 15 to 17).** The graph data does not say which
relationship an edge stands for. It only gives each edge a colour, for drawing. The real
project worked out which colour stands for which relationship by comparing colours with
real relationship names across about 950 records. The match is not perfect: brown is used
for both "shares_data_with" and "part_of". So whenever the record itself tells us the exact
relationship name, we use that instead of the colour. The mini version keeps only 3
colours, and every other colour counts as "other".

**Weights (lines 18 to 20).** Some relationships say more about importance than others. A
record that *implements* another passes on more importance (1.0) than a collection that
merely *collects* it (0.4). Any other relationship passes on 0.3.

**PageRank (lines 23 to 36).** PageRank is the method Google originally used to rank web
pages. The idea is that a record is important if important records point to it. It works in
rounds:

1. Every record starts with the same score: 1 divided by the number of records (line 29).
2. In each round, every record gets a small base score (0.15 divided by the number of
   records, line 31). Then each record passes 85% of its current score to the records it
   points to, split according to the edge weights (lines 32 to 34).
3. After 20 rounds the scores have settled, and we return them.

Lines 25 to 27 first add up each record's total outgoing weight, so that a record splits its
score in proportion to the weights of its edges. The calculation is written in plain Python,
with no extra library. To keep it simple, a record with no outgoing edges does not pass its
score on, so the scores do not add up to exactly 1. The ranking is still meaningful.

**The tool (lines 39 to 75).** It works in five steps:

1. Fetch the graph and build `names`, a dictionary from each node's id to its name
   (lines 45 to 47). Node ids in the graph are text, such as `"217"`, which is why the code
   uses `str(record_id)` when it compares them.
2. Fetch the record itself, and note the exact name of each of its relationships
   (lines 49 to 54).
3. Turn every edge into a `(from, to, weight)` group of three values (lines 56 to 65). Edges
   that point to a record outside the graph are skipped. For the record's own edges, the
   exact relationship name is used; for all others, the colour.
4. Run PageRank (line 68). `asyncio.to_thread()` runs it in a separate thread. PageRank is
   pure calculation, and while a calculation runs in the main thread, the server cannot
   answer anyone else. On record 217 it took about 0.04 seconds, but the real server
   handles all its graph calculations in threads in the same way.
5. Sort the records by score, highest first, and keep the `top` ones (line 69). The part
   `key=lambda node: scores[node]` tells `sorted()` to order the records by their score. The
   answer ends with a truncation notice and a note that the scores are computed by this
   server and are not FAIRsharing ratings (line 74). In the real project's testing, AI
   models quoted computed scores as FAIRsharing ratings when this note was only at the end
   of a long answer, so the real code places it next to each score.

## 8. File by file: `serve.py`

This file mirrors `server.py`, `serve.py` and `tools/skills.py`. It is the starting point.

**Registering the tools (lines 15 to 17).** Importing `tools` and `analysis` runs those
files, and running them applies the `@app.mcp.tool` decorators, which register the tools.
We never use the imported names directly, so a linter would normally warn about an unused
import. The comment `# noqa: F401` tells the linter that this is deliberate.

**The skills tool (lines 19 to 35).** A *skill* is a written playbook that tells the AI model
how to answer a type of question well, for example how to count records correctly. Skills
are plain `SKILL.md` files in the `skills` folder. Called with a name, the tool returns that
skill's text. Called without one, it lists every skill with its one-line description, taken
from the `description:` line at the top of each file.

The rule `pattern="^[a-z0-9-]*$"` on line 23 allows only lower-case letters, digits and
hyphens in the name. That stops a caller from sending a name such as `../..` to read files
outside the skills folder.

**The API key check (lines 38 to 67).** When the server runs as a web server, anyone who can
reach it could call it. `ApiKeyCheck` sits in front of the MCP endpoint and turns away any
request without a valid key.

It reads the allowed keys from `MCP_API_KEYS`, a comma-separated list. It *fails closed*: if
no keys are set, nobody gets in. For local development only, `MCP_AUTH_DISABLED=true` turns
the check off.

`is_allowed()` compares the key with each allowed key using `hmac.compare_digest()`. An
ordinary `==` comparison stops at the first wrong character, so it takes slightly longer
when more of the key is right. In theory, someone could measure that difference to guess a
key one character at a time. `compare_digest()` takes the same time either way.

`__call__()` is the method the web server calls for each request. This is the *ASGI*
interface, the standard way Python web servers talk to web applications. The method reads
the request headers, takes the `x-api-key` header, and either passes the request on to the
MCP application or answers with status 401 ("unauthorised"). Events that are not web
requests, such as the messages sent when the server starts up and shuts down, are passed on
without a check.

**Starting the server (lines 70 to 75).** If `MCP_TRANSPORT` is `streamable-http`, we wrap
the MCP web application in the key check and run it with `uvicorn`, a Python web server, on
port 8000 (or the port in `PORT`). Otherwise, we run over stdio.

## 9. The skill file and `pyproject.toml`

`skills/registry-counting/SKILL.md` starts with a short header between two `---` lines. The
header gives the skill's name, its description and the tools it uses. The rest is plain
guidance for the AI model: state the scope, report the true total, keep every filter, say
"showing N of TOTAL", and cite each record with the address the tool returned. The real
project has four longer skills in `src/fairsharing_mcp/skills/`. Skills describe a method.
They must never contain the answers to the project's evaluation questions.

`pyproject.toml` lists the three dependencies: `mcp`, `httpx` and `python-dotenv`. Pydantic
and uvicorn are installed as part of `mcp`. `package = false` tells `uv` to install the
dependencies only, because these five files are run directly rather than installed. The file
also switches on `ruff check` with the same rules as the real project, and switches off
`ruff format`, because the files are laid out by hand.

## 10. Rules to take into the real code

Each of these appears in the mini version and applies throughout the real code.

1. **Imports go one way.** `app.py` never imports a tools file.
2. **Tools register by being imported.** A new tools file must be imported once; in the real
   code, that happens in `tools/__init__.py`.
3. **Never use `print()`.** Over stdio, stdout carries the MCP messages.
4. **There is one client for the whole server**, so all tools share one connection, one
   cache and one rate limit.
5. **Always state the true total** of a shortened list, and how to see the rest.
6. **JSON carries everything markdown shows**, with empty lists as `[]`, never left out.
7. **Fall back if you must, but never on a rejected API key.**
8. **Limits live in one place** and feed the tools' input rules.
9. **Prefer exact relationship names** over names guessed from edge colours.
10. **Numbers this server computes are estimates**, and must say so.
11. **Never request private data**, such as maintainers' email addresses.
12. **The web endpoint fails closed**: no keys configured means no access.
13. **Web addresses come from DOIs**, never from numeric ids.

## 11. From the mini version to the real code

Where each mini file's ideas live in `src/fairsharing_mcp/`:

- `client.py`: `client.py`
- `app.py`: `app.py`, `queries.py`, `constants.py`, `config.py`, `formatters.py`,
  `helpers.py`
- `tools.py`: `tools/search.py`, `tools/records.py`
- `analysis.py`: `graph_utils.py`, `tools/graph.py`, `tools/graph_analysis.py`
- `serve.py`: `server.py`, `serve.py`, `tools/skills.py`, `skill_library.py`

What the mini version leaves out or simplifies, and where to find the full version:

- 96 more tools, for subjects, organisations, policies, standards, comparisons, discovery and
  curation: `tools/*.py`
- 16 more search filters, such as subject, country and licence: `tools/search.py`
- JSON output for search and PageRank (every real tool offers `output_format`)
- Detailed record information from the record's `metadata` field, such as access points,
  licences and contacts: `formatters.extract_record_details()`
- Most edge colours, and exact names for relationships pointing into a record:
  `constants.EDGE_COLOR_TO_RELATIONSHIP` and `graph_utils.build_label_overrides()`
- 12 more graph algorithms, and merged graphs of several records:
  `tools/graph_analysis.py` and `graph_utils.merge_graphs()`
- FAIR quality scores and grades: `tools/quality.py` and `formatters.py`
- A rate limit that allows short bursts, a size limit on the cache, and smarter retries:
  `client.py`
- `Authorization: Bearer` keys and tool annotations: `serve.py` and every `@app.mcp.tool`
- Separate tools to list and to load skills, and checks on skill files: `tools/skills.py`
  and `skill_library.py`
- The chat web page, `fairsharing_ask`, and the Streamlit and command-line clients:
  `serve.py`, `tools/ask.py` and `clients/`
- 398 tests: `tests/test_server.py`

## 12. Known limitations

- **A wrong FAIRsharing key is not reported as an auth error.** When we tested in December
  2026, the FAIRsharing API answered a wrong key with status 501 and the message "Not
  found.", not 401. The mini client treats 501 as a server error, retries, and then falls
  back, so a wrong key looks like a missing record. The real client has the same gap: it
  reports "Server error: 501".
- **The cache is never switched on** by the mini tools (see section 4).
- **The web server was tested only from the same computer** (`localhost`).
- **Results change over time.** Counts quoted here, such as 58 search results or 1,042
  relationships, were correct in December 2026.

## 13. Exercises

1. Call `fairsharing_get_record` for record 6225, once in markdown and once in JSON. Where
   does each format tell you that the record has 1,042 relationships?
2. Set `FAIRSHARING_DISPLAY_MAX_ASSOCIATIONS=5` and repeat exercise 1. What changes, and what
   stays the same?
3. Add a `status` filter to `fairsharing_search_records`. You will need a new `Field`
   parameter, `$status: [String!]` and `status: $status` in the query, and `status` in
   `variables`. Then find the same filter in `src/fairsharing_mcp/tools/search.py`.
4. Find `EDGE_COLOR_TO_RELATIONSHIP` and `AMBIGUOUS_EDGE_COLORS` in
   `src/fairsharing_mcp/constants.py`. Which relationships can never be recovered from
   colour alone?
5. Start the web server without `MCP_API_KEYS`. What does
   `curl -X POST localhost:8000/mcp` return, and why is that the right default?
6. Switch the cache on for the search tool by passing `use_cache=True` to `query()`. Run the
   same search twice and watch the log. How many requests reach FAIRsharing?
7. Set `FAIRSHARING_API_KEY` to a wrong value and call `fairsharing_get_record`. What do you
   see, and why is it not an auth error? Section 12 explains.

## 14. Glossary

- **`async` and `await`**: let the server wait for slow things, such as a web request,
  without stopping. While one tool waits for FAIRsharing, another can run.
- **ASGI**: the standard way Python web servers, such as uvicorn, pass requests to web
  applications.
- **Cache**: a store of recent answers, so the same question does not need to be sent again.
- **Decorator**: a line starting with `@` above a function. It wraps or registers the
  function; here, `@app.mcp.tool` registers a tool.
- **DOI**: a permanent identifier for a record, such as `10.25504/FAIRsharing.gaegy8`.
- **Exponential backoff**: waiting longer after each failed attempt before trying again.
- **Fallback**: a simpler way of getting data, used when the preferred way fails.
- **JSON schema**: a description of the inputs a tool accepts, which is sent to MCP clients.
- **Rate limit**: a cap on how many requests are sent per second.
- **Singleton**: an object created once and shared everywhere.
- **stdio**: standard input and output, the text channels a program reads from and writes
  to. Over stdio, the client starts the server as a program and talks to it through them.
- **Thread**: a separate line of work inside the same program.
