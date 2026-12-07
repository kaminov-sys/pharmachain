#!/usr/bin/env bash
# Start the dev server from WSL with dependencies on the native Linux filesystem.
# Sources stay on the Windows drive (/mnt/c); node_modules lives in /root/pcfe and is bind-mounted into the
# project (reads through the Windows drive are ~100x slower and made the first Vite build take >10 min).
set -e
FE="$(cd "$(dirname "$0")/.." && pwd)"
NATIVE=/root/pcfe
if [ ! -d "$NATIVE/node_modules" ] || [ "$FE/package-lock.json" -nt "$NATIVE/package-lock.json" ]; then
  mkdir -p "$NATIVE"
  cp "$FE/package.json" "$FE/package-lock.json" "$NATIVE/"
  (cd "$NATIVE" && npm ci --no-audit --no-fund --loglevel=error)
fi
mkdir -p "$FE/node_modules"
mountpoint -q "$FE/node_modules" || mount --bind "$NATIVE/node_modules" "$FE/node_modules"
cd "$FE"
exec npm run "${1:-dev}"
