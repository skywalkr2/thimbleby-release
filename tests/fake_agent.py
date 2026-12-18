"""A stand-in command-line agent for the browser tests: the packet arrives on its input, and what it prints is the
answer a model would send back for it, from the made-up services' own rules (`tests.fake_services.answer_to`). It
runs nothing and writes nothing, so the lock-down checks hold for it."""

from __future__ import annotations

import sys
from pathlib import Path

# Run as a program from a folder of the app's choosing, so the project's own packages are found by path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> None:
    from tests.fake_services import answer_to

    packet = sys.stdin.read()
    sys.stdout.write(answer_to("", packet))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
