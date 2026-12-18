#!/bin/sh
# Freeze the app on Linux with no display, the way deploy/desktop/README.md "Proving the frozen start on Linux" says,
# and start it once on an empty home folder. Usage, from the repository root, with the front end built:
#   deploy/desktop/proof/build_linux.sh <empty folder>
# Leaves the frozen app at <folder>/dist/Thimbleby/Thimbleby. Nothing outside <folder> is written.
set -eu
out="${1:?give an empty folder for the build}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
test -f web/dist/index.html || { echo "Build the front end first: npm --prefix web run build" >&2; exit 1; }
uv venv -q --python 3.13 "$out/venv"
uv pip install -q --python "$out/venv/bin/python" --require-hashes -r deploy/desktop/build_support/locks/linux-x64.txt
uv pip install -q --python "$out/venv/bin/python" --no-deps --no-build-isolation --reinstall-package thimbleby .
APP_VERSION="${APP_VERSION:-0.1.0}" PYTHONPATH=deploy/desktop/proof/stub "$out/venv/bin/python" -m PyInstaller \
  --noconfirm --clean --distpath "$out/dist" --workpath "$out/build" deploy/desktop/build_support/thimbleby_linux.spec
uv run python deploy/desktop/build_support/smoke_frozen.py "$out/dist/Thimbleby/Thimbleby" "${SMOKE_PORT:-8871}"
