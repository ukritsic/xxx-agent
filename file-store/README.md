# file-store

The store for uploaded files in development: [Garage](https://garagehq.deuxfleurs.fr), which speaks the S3 API, with one bucket and two keys. It is not for production: it runs as one node without copies. Production uses another store, see [Where files are stored](../README.md#where-files-are-stored).

## How it fits in

The services reach it at `http://file-store:3900`, on the closed `file-data` network. They all use `FileStore` in [`shared/shared/storage.py`](../shared/shared/storage.py).

| Service | Key | May |
|---|---|---|
| `api`, `worker` | `FILES_KEY_ID`, `FILES_KEY_SECRET` | Read and write |
| `tools` | `FILES_READER_KEY_ID`, `FILES_READER_KEY_SECRET` | Only read |

`compose.yaml` passes the reader's values to `tools` under the names `FILES_KEY_ID` and `FILES_KEY_SECRET`. The search service gets no key.

`make dev` and `make stores` also open the store on this machine, at port 3900 (`FILE_STORE_PORT`).

## Layout

| File | What it is |
|---|---|
| `Dockerfile` | Garage 2.6.0 copied into Alpine, because `start.sh` needs a shell. Runs as the user `service` |
| `garage.toml` | One node, one copy, SQLite for metadata, S3 API on 3900, region `garage` |
| `start.sh` | Sets up the bucket and keys, then runs the Garage server |
| `ready.sh` | The health check |
| `copy_from_volume.py` | One-time copy of uploads from the old `files` volume |

## Start

On the first start, `start.sh`:

1. Makes a random secret for Garage's own `garage` command, in `/var/lib/garage/rpc_secret`.
2. Starts the server, which creates the bucket and the key that reads and writes.
3. Once the bucket exists, imports the reader key and lets it read the bucket.

Later starts keep what exists: the secret, the bucket, the files and the keys. The reader key is imported only if its ID is new, and is allowed to read again.

`ready.sh` checks the last of these steps: that the bucket's information lists the reader key's ID. The services that use the store wait for this before they start.

## Configuration

`compose.yaml` sets all of these. The keys come from `.env`; `.env.example` says how to make your own.

| Variable | What it is |
|---|---|
| `FILES_BUCKET` | Name of the bucket. `compose.yaml` sets `files`, here and for the services |
| `FILES_KEY_ID`, `FILES_KEY_SECRET` | The key that reads and writes |
| `FILES_READER_KEY_ID`, `FILES_READER_KEY_SECRET` | The key that only reads |

## Data

Metadata, file contents and the secret are in the `file-store` volume, mounted at `/var/lib/garage`. `make down` keeps it. `make clean` deletes it.

## Copy files from the old volume

Uploads made before Garage was added are in a Docker volume named `files`. Run `copy_from_volume.py` once if you have such uploads. A new installation does not need it.

The command is in [Where files are stored](../README.md#where-files-are-stored). It runs the script in a `worker` container, so the file store must already be running. The script copies each file, reads it back to compare, and only reads the old volume.

Check the volume's name first with `docker volume ls`. Docker puts the project name in front of it. With a name that does not exist, Docker creates an empty volume, and the script copies nothing without an error.

## Run and test

```bash
make stores
```

starts the file store with PostgreSQL and Qdrant. The tests build this folder's image and start their own store:

```bash
make test args=tests/test_storage.py
```

## Good to know

- A new `FILES_READER_KEY_SECRET` for the same ID is ignored, because the key already exists. Change the ID and the secret together.
- `start.sh` does not remove an old reader key, so it can still read the bucket.
