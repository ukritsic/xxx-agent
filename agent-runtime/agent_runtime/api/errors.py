"""Turns the errors of the file store into HTTP answers."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from shared.storage import FileStoreError

STATUS = {FileStoreError: 503}


async def _answer(_: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, STATUS[type(exc)])


def add_error_handlers(app: FastAPI) -> None:
    for error in STATUS:
        app.add_exception_handler(error, _answer)
