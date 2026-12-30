#!/bin/sh
# Ready when the last thing start.sh does is done: the reader key may use the bucket.
garage bucket info "$FILES_BUCKET" 2> /dev/null | grep -q "$FILES_READER_KEY_ID"
