"""Uploaded files, in a bucket of any store that speaks the S3 API.

Development and tests use Garage. Production can use another store, such as Google Cloud Storage:
only the settings differ. Names are built only from generated IDs, never from a user's file name.
"""

import asyncio
import logging
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path, PurePath
from tempfile import TemporaryDirectory
from typing import BinaryIO
from uuid import UUID

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr
from pydantic_settings import BaseSettings

log = logging.getLogger(__name__)


class FileStoreSettings(BaseSettings):
    """The part of a service's settings that says where the files are."""

    files_endpoint: str  # https://storage.googleapis.com for Google Cloud Storage
    files_region: str = "auto"
    files_bucket: str
    # Each service has its own key. The tool server's can only read.
    files_key_id: str
    files_key_secret: SecretStr


class FileStoreError(OSError):
    """The store cannot be reached, or refused the request. The reason is in the log."""

    def __init__(self) -> None:
        super().__init__("The file store is not available.")


class FileStore:
    def __init__(self, settings: FileStoreSettings):
        self._bucket = settings.files_bucket
        self._s3 = boto3.client(
            "s3",
            endpoint_url=settings.files_endpoint,
            region_name=settings.files_region,
            aws_access_key_id=settings.files_key_id,
            aws_secret_access_key=settings.files_key_secret.get_secret_value(),
            config=Config(
                connect_timeout=5,
                read_timeout=60,
                retries={"mode": "standard", "total_max_attempts": 3},
                s3={"addressing_style": "path"},
                # The newer default adds checksums that some S3-compatible stores refuse.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

    async def save(self, file_id: UUID, content: BinaryIO) -> None:
        """All or nothing: a reader never sees half a file."""
        await asyncio.to_thread(self._call, "put_object", file_id, Body=content)

    @asynccontextmanager
    async def open_local(self, file_id: UUID) -> AsyncIterator[Path]:
        """A temporary copy on disk, because the parsers need a real file.

        Raises FileNotFoundError if the file was deleted.
        """
        # If we are cancelled, the download may still be writing while the folder is removed.
        with TemporaryDirectory(prefix="file-", ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "original"
            await asyncio.to_thread(self._download, file_id, path)
            yield path

    async def delete(self, file_id: UUID) -> None:
        """Safe to repeat."""
        try:
            await asyncio.to_thread(self._call, "delete_object", file_id)
        except FileNotFoundError:  # Google reports this, other stores do not
            pass

    def _download(self, file_id: UUID, path: Path) -> None:
        body = self._call("get_object", file_id)["Body"]
        try:
            with body, path.open("wb") as out:
                shutil.copyfileobj(body, out)
        except BotoCoreError as exc:  # the connection broke half way
            log.warning("file store: download failed: %s", exc)
            raise FileStoreError from exc

    def _call(self, operation: str, file_id: UUID, **arguments) -> dict:
        try:
            return getattr(self._s3, operation)(
                Bucket=self._bucket, Key=f"{file_id}/original", **arguments
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                raise FileNotFoundError(f"No stored file {file_id}") from exc
            log.warning("file store: %s", exc)
            raise FileStoreError from exc
        except BotoCoreError as exc:
            log.warning("file store: %s failed: %s", operation, exc)
            raise FileStoreError from exc


def sandbox_name(file_id: UUID, name: str) -> str:
    """What a file is called inside the sandbox: unique, and safe to write in code."""
    return str(file_id)[:8] + PurePath(name).suffix.lower()
