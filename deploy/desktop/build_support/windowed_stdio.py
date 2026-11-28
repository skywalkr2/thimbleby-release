"""Supply streams for libraries that inspect them in a windowed executable.

A windowed start has no console. When the existing output descriptor is still open, a probe of the packaged program
lookup is listening on it, so that descriptor is kept. Otherwise the stream is discarded."""

import os
import sys

if sys.stdout is None:
    try:
        sys.stdout = os.fdopen(1, "w", encoding="utf-8", closefd=False)
    except OSError:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 -- stands in for the stream all run long
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 -- stands in for the stream all run long
