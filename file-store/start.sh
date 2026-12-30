#!/bin/sh
# Starts Garage with one bucket and two keys: one reads and writes, the other only reads.
# Safe to repeat: whatever exists already is kept.
set -eu

secret=/var/lib/garage/rpc_secret
if [ ! -s "$secret" ]; then
    (umask 077 && head -c 32 /dev/urandom | od -An -v -tx1 | tr -d ' \n' > "$secret")
fi

export GARAGE_DEFAULT_BUCKET="$FILES_BUCKET"
export GARAGE_DEFAULT_ACCESS_KEY="$FILES_KEY_ID"
export GARAGE_DEFAULT_SECRET_KEY="$FILES_KEY_SECRET"

add_reader() {
    until garage bucket info "$FILES_BUCKET" > /dev/null 2>&1; do sleep 0.2; done
    garage key info "$FILES_READER_KEY_ID" > /dev/null 2>&1 \
        || garage key import --yes -n reader "$FILES_READER_KEY_ID" "$FILES_READER_KEY_SECRET" > /dev/null
    garage bucket allow --read "$FILES_BUCKET" --key "$FILES_READER_KEY_ID" > /dev/null
    echo "file store ready"
}
add_reader &

exec garage server --single-node --default-bucket
