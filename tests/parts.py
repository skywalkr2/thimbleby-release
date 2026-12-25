"""One part of the Python suite on one machine: `TEST_PART=2/4` runs the second of four parts, each test file in exactly
one of them, so a slow runner finishes and names what failed. Unset, the whole suite runs."""

from __future__ import annotations

import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def in_part(file: Path, part: str) -> bool:
    """Whether this test file is in the part named "<which>/<of how many>". It goes by the file's path alone, so every
    machine and every worker process agrees."""
    which, _, of = part.partition("/")
    name = file.resolve().relative_to(ROOT).as_posix()
    if not 1 <= int(which) <= int(of):
        raise ValueError(f"TEST_PART is {part!r}; it is a part of how many, such as 2/4")
    return zlib.crc32(name.encode("utf-8")) % int(of) == int(which) - 1
