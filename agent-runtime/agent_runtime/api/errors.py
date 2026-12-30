"""Turns the errors of the run lifecycle and the file store into HTTP answers."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from agent_runtime.runs.lifecycle import Conflict, NotAllowed, NotFound
from shared.storage import FileStoreError

STATUS = {NotFound: 404, Conflict: 409, NotAllowed: 403, FileStoreError: 503}


async def _answer(_: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, STATUS[type(exc)])


def add_error_handlers(app: FastAPI) -> None:
    for error in STATUS:
        app.add_exception_handler(error, _answer)
