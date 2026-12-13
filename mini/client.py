"""The client that talks to the FAIRsharing API. Mirrors src/fairsharing_mcp/client.py.

Every request goes through three safety steps:
1. Rate limit: wait so we never send more than 5 requests per second.
2. Cache: remember answers for 5 minutes, so asking again costs nothing.
3. Retry: if the request fails, wait a little and try again (3 attempts in total).
"""

import asyncio
import time

import httpx

API_URL = "https://api.fairsharing.org/graphql/"
SECONDS_BETWEEN_REQUESTS = 0.2  # 5 per second. This is our own limit, to be kind to FAIRsharing.
CACHE_SECONDS = 300  # 5 minutes
MAX_ATTEMPTS = 3


class FAIRsharingError(Exception):
    """Something went wrong while talking to FAIRsharing."""


class FAIRsharingAuthError(FAIRsharingError):
    """The API key was rejected. We never retry this: trying again cannot fix a wrong key."""


class Client:
    def __init__(self, api_key):
        # One connection, reused for every request (faster than reconnecting each time).
        self.http = httpx.AsyncClient(headers={"X-GraphQL-Key": api_key}, timeout=30)
        self.cache = {}  # cache key -> (time the entry expires, the answer)
        self.last_request_time = 0.0
        self.lock = asyncio.Lock()  # if several tools run at once, they queue here

    async def wait_for_rate_limit(self):
        async with self.lock:
            seconds_since_last_request = time.monotonic() - self.last_request_time
            if seconds_since_last_request < SECONDS_BETWEEN_REQUESTS:
                await asyncio.sleep(SECONDS_BETWEEN_REQUESTS - seconds_since_last_request)
            self.last_request_time = time.monotonic()

    async def query(self, graphql_query, variables, use_cache=False):
        """Send one GraphQL query and return the "data" part of the answer."""
        cache_key = graphql_query + str(variables)
        if use_cache and cache_key in self.cache:
            expires_at, answer = self.cache[cache_key]
            if time.monotonic() < expires_at:
                return answer

        for attempt in range(1, MAX_ATTEMPTS + 1):
            await self.wait_for_rate_limit()
            try:
                body = {"query": graphql_query, "variables": variables}
                response = await self.http.post(API_URL, json=body)
            except httpx.RequestError:
                response = None  # no answer at all (network problem or timeout)

            if response is not None and response.status_code == 401:
                raise FAIRsharingAuthError("FAIRSHARING_API_KEY was rejected")

            if response is not None and response.status_code == 200:
                result = response.json()
                if "errors" in result:  # GraphQL reports problems inside a normal answer
                    raise FAIRsharingError(f"GraphQL errors: {result['errors']}")
                if use_cache:
                    self.cache[cache_key] = (time.monotonic() + CACHE_SECONDS, result["data"])
                return result["data"]

            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(2 * attempt)  # wait 2 seconds, then 4: a growing pause

        raise FAIRsharingError(f"FAIRsharing did not answer after {MAX_ATTEMPTS} attempts")
