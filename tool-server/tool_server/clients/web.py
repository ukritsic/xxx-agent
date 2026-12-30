"""Client for the web search API, which is slow, billed per call and sometimes fails."""

import httpx


class WebError(Exception):
    pass


class Web:
    def __init__(self, url: str):
        self._http = httpx.AsyncClient(base_url=url, timeout=10)

    async def call(self, path: str, body: dict) -> dict:
        # No retry here: each call costs money, so the model decides if it is worth another.
        try:
            reply = await self._http.post(path, json=body)
            reply.raise_for_status()
        except httpx.HTTPError as exc:
            raise WebError("The web did not answer. Try once more, or go on without it.") from exc
        return reply.json()

    async def close(self) -> None:
        await self._http.aclose()
