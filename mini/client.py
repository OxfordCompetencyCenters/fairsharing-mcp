"""Talks to the FAIRsharing API. Mirrors src/fairsharing_mcp/client.py.

Every request gets three safety steps: a rate limit (at most 5 requests a second), a cache
(answers kept for 5 minutes) and retries (3 attempts when FAIRsharing's server fails).
"""

import asyncio
import time

import httpx


class Client:
    def __init__(self, api_key):
        # One reused connection; the cache maps a query to (time it expires, answer).
        self.http, self.cache, self.next_slot = httpx.AsyncClient(headers={"X-GraphQL-Key": api_key}, timeout=30), {}, 0.0

    async def query(self, query, variables):
        """Send one GraphQL query and return the "data" part of the answer."""
        key = query + str(variables)
        if self.cache.get(key, (0,))[0] > time.monotonic():
            return self.cache[key][1]
        for attempt in (1, 2, 3):
            # Book the next free 0.2 s slot (5 requests a second: our limit, not FAIRsharing's). On a retry,
            # the slot also waits 2 s, then 4 s: a growing pause before trying again.
            self.next_slot = max(self.next_slot, time.monotonic()) + 0.2 + 2 * (attempt - 1)
            await asyncio.sleep(self.next_slot - 0.2 - time.monotonic())
            reply = await self.http.post("https://api.fairsharing.org/graphql/", json={"query": query, "variables": variables})
            if reply.status_code < 500 or attempt == 3:  # only server failures (5xx) are worth retrying
                result = reply.raise_for_status().json()  # a wrong API key (401) stops here, never retried
                if "errors" in result:  # GraphQL reports problems inside a normal "200 OK" answer
                    raise RuntimeError(f"FAIRsharing GraphQL errors: {result['errors']}")
                self.cache[key] = (time.monotonic() + 300, result["data"])
                return result["data"]
