#!/usr/bin/env bash
# Back up the reTerminal's 32 MB flash in small verified chunks, retrying flaky USB reads.
# Needs esptool >= 4.6 for reads above 16 MB:  pip install esptool
# Usage: tools/backup_flash.sh /dev/cu.usbserial-XXXX backup/  [start_mb] [end_mb]
set -uo pipefail
PORT="${1:?serial port}"; DIR="${2:?output dir}"; START_MB="${3:-0}"; END_MB="${4:-32}"
ESPTOOL="${ESPTOOL:-esptool}"; CHUNK=$(( ${CHUNK_KB:-256} * 1024 ))
mkdir -p "$DIR/chunks"
for ((off=START_MB*1048576; off<END_MB*1048576; off+=CHUNK)); do
  name=$(printf '%08x' $off)
  # skip ranges already covered by an existing (larger) chunk file
  covered=0
  for f in "$DIR"/chunks/*.bin; do
    [[ -e "$f" ]] || continue
    s=$((16#$(basename "$f" .bin))); n=$(wc -c < "$f")
    (( off >= s && off + CHUNK <= s + n )) && { covered=1; break; }
  done
  (( covered )) && continue
  part="$DIR/chunks/$name.bin"
  for attempt in 1 2 3 4 5 6 7 8; do
    baud=$(( attempt <= 3 ? ${BAUD:-460800} : 115200 ))
    if $ESPTOOL --chip esp32s3 --port "$PORT" --baud $baud read-flash $off $CHUNK "$part" >/dev/null 2>&1; then
      echo "0x$name ok (attempt $attempt @ $baud)"; break
    fi
    rm -f "$part"; sleep 1
    [[ $attempt == 8 ]] && { echo "giving up at 0x$name"; exit 1; }
  done
done
total=$(cat "$DIR"/chunks/*.bin | wc -c)
if (( total == 33554432 )); then
  cat "$DIR"/chunks/*.bin > "$DIR/full-flash.bin" && shasum -a 256 "$DIR/full-flash.bin" && echo "complete: $DIR/full-flash.bin"
else
  echo "have $total of 33554432 bytes"
fi
