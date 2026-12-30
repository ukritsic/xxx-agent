"""Sandbox stand-in: create, upload a file, execute, download a file, kill.

The real service gives each sandbox its own container. Here a sandbox is a folder and a
process in one container with no internet, no credentials and a read-only system.
"""

import asyncio
import os
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path, PurePath
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

LIFETIME_S = 600
MEMORY_BYTES = 1024**3
MAX_FILE_BYTES = 60 * 1024 * 1024
MAX_OUTPUT_CHARS = 20_000
MAX_SANDBOXES = 50


class ExecuteRequest(BaseModel):
    code: str = Field(max_length=50_000)
    timeout_s: float = Field(default=60, gt=0, le=300)


class Sandboxes:
    def __init__(self):
        self._open: dict[str, tuple[Path, float]] = {}

    def create(self) -> str:
        for id_, (_, expires) in list(self._open.items()):
            if expires < time.monotonic():
                self.kill(id_)
        if len(self._open) >= MAX_SANDBOXES:
            raise HTTPException(503, "No free sandbox")
        id_ = uuid4().hex
        folder = Path(tempfile.mkdtemp(prefix="sandbox-"))
        self._open[id_] = (folder, time.monotonic() + LIFETIME_S)
        return id_

    def folder(self, id_: str) -> Path:
        folder, expires = self._open.get(id_, (None, 0))
        if folder is None or expires < time.monotonic():
            self.kill(id_)
            raise HTTPException(404, "No such sandbox, or its 10 minutes are over")
        return folder

    def kill(self, id_: str) -> None:
        folder, _ = self._open.pop(id_, (None, 0))
        if folder:
            shutil.rmtree(folder, ignore_errors=True)


def create_app() -> FastAPI:
    app = FastAPI(title="Sandbox service (stand-in)")
    sandboxes = Sandboxes()

    def folder_of(sandbox_id: str) -> Path:
        return sandboxes.folder(sandbox_id)

    def file_in(name: str, folder: Annotated[Path, Depends(folder_of)]) -> Path:
        if PurePath(name).name != name or name in (".", ".."):
            raise HTTPException(422, "A file name cannot contain a path")
        return folder / name

    @app.post("/sandboxes", status_code=201)
    async def create() -> dict:
        return {"id": sandboxes.create(), "lifetime_s": LIFETIME_S}

    @app.put("/sandboxes/{sandbox_id}/files/{name}", status_code=204)
    async def upload(request: Request, path: Annotated[Path, Depends(file_in)]) -> None:
        size = 0
        with path.open("wb") as out:
            async for part in request.stream():
                size += len(part)
                if size > MAX_FILE_BYTES:
                    raise HTTPException(413, "The file is too large")
                await asyncio.to_thread(out.write, part)

    @app.get("/sandboxes/{sandbox_id}/files/{name}")
    async def download(path: Annotated[Path, Depends(file_in)]) -> FileResponse:
        # A link made by the code could point outside the sandbox.
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404, "File not found")
        return FileResponse(path)

    @app.post("/sandboxes/{sandbox_id}/execute")
    async def execute(body: ExecuteRequest, folder: Annotated[Path, Depends(folder_of)]) -> dict:
        return await _run(folder, body.code, body.timeout_s)

    @app.delete("/sandboxes/{sandbox_id}", status_code=204)
    async def kill(sandbox_id: str) -> None:
        sandboxes.kill(sandbox_id)

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    return app


async def _run(folder: Path, code: str, timeout_s: float) -> dict:
    # Output goes to files, so code that prints without end cannot fill this process.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            code,
            cwd=folder,
            env={"PATH": os.defpath, "HOME": str(folder), "OPENBLAS_NUM_THREADS": "1"},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            start_new_session=True,
            preexec_fn=_limit_resources,
        )
        timed_out = False
        try:
            async with asyncio.timeout(timeout_s):
                await process.wait()
        except TimeoutError:
            timed_out = True
        finally:
            _kill_group(process.pid)  # also ends anything the code started
            await process.wait()
        return {
            "exit_code": process.returncode,
            "timed_out": timed_out,
            "stdout": _read(out, last=False),
            "stderr": _read(err, last=True),
        }


def _limit_resources() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE_BYTES, MAX_FILE_BYTES))
    if sys.platform == "linux":  # macOS, used only by the tests, does not support this
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _read(file, last: bool) -> str:
    """The start of the output, or the end of an error, where the reason is."""
    size = file.seek(0, os.SEEK_END)
    file.seek(max(0, size - MAX_OUTPUT_CHARS) if last else 0)
    return file.read(MAX_OUTPUT_CHARS).decode(errors="replace")
