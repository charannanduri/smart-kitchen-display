#!/usr/bin/env bash
# Back up the reTerminal's 32 MB flash in verified 1 MB chunks, retrying flaky USB reads.
# Needs esptool >= 4.6 for reads above 16 MB:  pip install esptool
# Usage: tools/backup_flash.sh /dev/cu.usbserial-XXXX backup/        [start_mb] [end_mb]
set -uo pipefail
PORT="${1:?serial port}"; DIR="${2:?output dir}"; START_MB="${3:-0}"; END_MB="${4:-32}"
ESPTOOL="${ESPTOOL:-esptool}"
mkdir -p "$DIR/chunks"; CHUNK=$((1024*1024))
for ((mb=START_MB; mb<END_MB; mb++)); do
  off=$((mb*CHUNK)); part="$DIR/chunks/$(printf '%08x' $off).bin"
  [[ -s "$part" && "$(wc -c < "$part")" -eq $CHUNK ]] && { echo "chunk $mb MB already done"; continue; }
  for attempt in 1 2 3 4 5 6 7 8; do
    if $ESPTOOL --chip esp32s3 --port "$PORT" --baud "${BAUD:-460800}" read-flash $off $CHUNK "$part" >/dev/null 2>&1; then
      echo "chunk $mb MB ok (attempt $attempt)"; break
    fi
    rm -f "$part"; echo "chunk $mb MB failed (attempt $attempt)"; sleep 2
    [[ $attempt == 8 ]] && { echo "giving up at $mb MB"; exit 1; }
  done
done
if [[ $(ls "$DIR"/chunks/*.bin | wc -l) -eq 32 ]]; then
  cat "$DIR"/chunks/*.bin > "$DIR/full-flash.bin" && shasum -a 256 "$DIR/full-flash.bin" && echo "complete: $DIR/full-flash.bin"
fi
