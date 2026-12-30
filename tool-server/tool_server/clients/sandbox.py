"""Runs the model's code in the sandbox service. One new sandbox per call."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from pathlib import Path

import httpx

RUN_TIMEOUT_S = 60
READ_BYTES = 1024 * 1024


class SandboxError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Sandbox:
    def __init__(self, url: str):
        self._http = httpx.AsyncClient(base_url=url, timeout=RUN_TIMEOUT_S + 10)

    async def run(self, files: Mapping[str, Path], code: str) -> str:
        """Copy the files in, run the code and return what it printed."""
        try:
            created = await self._http.post("/sandboxes")
            created.raise_for_status()
            sandbox = f"/sandboxes/{created.json()['id']}"
            try:
                for name, path in files.items():
                    reply = await self._http.put(f"{sandbox}/files/{name}", content=_read(path))
                    reply.raise_for_status()
                body = {"code": code, "timeout_s": RUN_TIMEOUT_S}
                reply = await self._http.post(f"{sandbox}/execute", json=body)
                reply.raise_for_status()
            finally:
                await self._http.delete(sandbox)  # if this fails, it expires in 10 minutes
        except (httpx.HTTPError, OSError) as exc:
            raise SandboxError("SANDBOX_UNAVAILABLE", "The sandbox is not available.") from exc

        result = reply.json()
        if result["timed_out"]:
            raise SandboxError("TIMEOUT", f"The code took over {RUN_TIMEOUT_S} seconds.")
        if result["exit_code"] != 0:
            reason = result["stderr"].strip()[-2000:]
            # Killed without a Python error usually means it used more than 1 GiB.
            reason = reason or "The code was stopped, probably for using too much memory."
            raise SandboxError("PYTHON_FAILED", reason)
        if not result["stdout"].strip():
            raise SandboxError("NO_OUTPUT", "The code printed nothing. Print the result.")
        return result["stdout"]

    async def close(self) -> None:
        await self._http.aclose()


async def _read(path: Path) -> AsyncIterator[bytes]:
    with await asyncio.to_thread(path.open, "rb") as file:
        while block := await asyncio.to_thread(file.read, READ_BYTES):
            yield block
