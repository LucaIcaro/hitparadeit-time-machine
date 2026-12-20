#!/usr/bin/env bash
# Run once, with sudo: sudo bash deploy/prepare-storage.sh
# Creates the folder the job writes to, owned by the job's user (10001), and copies the
# page cache and matches from this checkout so the first run asks the site for nothing.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with: sudo bash $0" >&2; exit 1; }
HERE=$(cd "$(dirname "$0")/.." && pwd)
DEST=/mnt/data/hitparade
mountpoint -q /mnt/data || { echo "/mnt/data is not mounted" >&2; exit 1; }
install -d -m 700 -o 10001 -g 10001 "$DEST"
for item in pages state.db; do
  if [[ -e "$HERE/data/$item" && ! -e "$DEST/$item" ]]; then
    cp -a "$HERE/data/$item" "$DEST/$item"
    chown -R 10001:10001 "$DEST/$item"
    echo "copied $item"
  fi
done
ls -la "$DEST"
