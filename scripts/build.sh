#!/usr/bin/env bash
# Build the release wheel and sdist with the React UI inside.
# The UI build is gitignored, so `uv build` alone would ship whatever is (or isn't) in static/.
set -euo pipefail
cd "$(dirname "$0")/.."

(cd web && npm ci && npm run build)
rm -rf dist
uv build -o dist

wheel=$(ls dist/*.whl)
if ! unzip -Z1 "$wheel" > dist/contents.txt || ! grep -qx "common_ground/static/index.html" dist/contents.txt; then
  echo "error: $wheel has no UI (common_ground/static/index.html missing)" >&2
  exit 1
fi
echo "wheel: $wheel"
echo "next_step: uvx --from $wheel common-ground ."
