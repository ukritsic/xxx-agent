"""One time only: copy uploads from the old `files` volume, mounted at /old, into the file store.

Safe to repeat. The old volume is only read. See the command in README.md.
"""

import asyncio
from pathlib import Path
from uuid import UUID

from shared.storage import FileStore, FileStoreSettings


async def copy_all(paths: list[Path]) -> None:
    store = FileStore(FileStoreSettings())
    for path in paths:
        file_id = UUID(path.parent.name)
        with path.open("rb") as content:
            await store.save(file_id, content)
        async with store.open_local(file_id) as copy:
            if copy.read_bytes() != path.read_bytes():
                raise SystemExit(f"{file_id} differs after copying")
        print(f"copied and checked {file_id}, {path.stat().st_size} bytes")


asyncio.run(copy_all(sorted(Path("/old").glob("*/original"))))
