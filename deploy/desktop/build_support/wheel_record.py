"""Record, for every pin of every shipped target's lock, the wheel that target installs: its file name and SHA-256,
looked up on PyPI by the lock's own hashes. Run by hand after making a lock again; the record (`locks/wheels.json`) is
what `tests/test_desktop_build_files.py` reads, so the test itself never reaches the network.

A pin whose lock hashes name no wheel for its target (only a source archive, or wheels for other systems) is recorded
with `"wheel": null` and what its source archive holds: `"pure_python": true` only when it has no code to compile (no C,
C++, Cython, Rust or Fortran file and no Rust build file). The test refuses any other: pip would compile it on the
release's runner with a compiler and libraries nobody pinned.

Each entry also says whether the app ships the library (`ships`: the lock's `# via` lines lead back to the app's own
requirements, not only to the build tools) and its licence as PyPI states it (`licence`). When PyPI states none, the
licence is read from the wheel's own licence file, by its words (MIT's, BSD's or Apache's grant), and marked as read so;
anything else is `unknown`, which the licence check refuses for a library that ships.

Usage: python wheel_record.py   (from anywhere; writes locks/wheels.json beside this file)"""

from __future__ import annotations

import io
import json
import re
import tarfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCKS = HERE / "locks"
RECORD = LOCKS / "wheels.json"
PIN = re.compile(r"^([A-Za-z0-9][\w.-]*)==([^\s;\\]+)((?:.*\\\n)*.*)", re.MULTILINE)
HASH = re.compile(r"--hash=sha256:([0-9a-f]{64})")


def shipped_targets() -> list[str]:
    return [t["target"] for t in json.loads((HERE / "targets.json").read_text(encoding="utf-8"))["include"]]


ROOT = "thimbleby (pyproject.toml)"


def shipped_names(lock: Path) -> set[str]:
    """The libraries of a lock the app itself needs, followed through the lock's `# via` lines from the app's own
    requirements; a library only the build tools need (the freezer, the build backend) is not among them."""
    via: dict[str, set[str]] = {}
    current = None
    for line in lock.read_text(encoding="utf-8").splitlines():
        pin = re.match(r"^([A-Za-z0-9][\w.-]*)==", line)
        if pin:
            current = re.sub(r"[-_.]+", "-", pin.group(1)).lower()
            via[current] = set()
            continue
        said = re.match(r"^\s+#\s+(?:via\s+)?(.+?)\s*$", line)
        if current and said and said.group(1) != "via":
            via[current].add(said.group(1) if said.group(1) == ROOT else re.sub(r"[-_.]+", "-", said.group(1)).lower())
    ships = {name for name, sources in via.items() if ROOT in sources}
    grown = True
    while grown:
        more = {name for name, sources in via.items() if name not in ships and sources & ships}
        ships |= more
        grown = bool(more)
    return ships


#: Words that name a licence in a licence file, for a library whose metadata names none.
GRANTS = (
    ("Permission is hereby granted, free of charge", "MIT"),
    ("Redistribution and use in source and binary forms", "BSD"),
    ("Apache License", "Apache-2.0"),
)


def stated_licence(info: dict) -> str:
    value = info.get("license_expression") or ""
    if not value:
        field = (info.get("license") or "").strip()
        value = field if 0 < len(field) <= 80 and "\n" not in field else ""
    if not value:
        value = "; ".join(c.split("::")[-1].strip() for c in info.get("classifiers") or [] if "License" in c)
    return value


def licence_from_wheel(wheel: dict) -> str:
    """The licence named by the words of a wheel's own licence file, or `unknown`."""
    with urllib.request.urlopen(wheel["url"], timeout=60) as answer:
        packed = zipfile.ZipFile(io.BytesIO(answer.read()))
    for name in packed.namelist():
        if ".dist-info/" in name and re.search(r"(?i)/(licenses/)?(licen[cs]e|copying)", name):
            text = packed.read(name).decode("utf-8", "replace")
            for words, licence in GRANTS:
                if words in text:
                    return f"{licence} (read from its licence file)"
    return "unknown"


def pins(lock: Path) -> dict[str, tuple[str, set[str]]]:
    """Each pinned library's name (as the index compares names), its version and the hashes the lock allows."""
    found: dict[str, tuple[str, set[str]]] = {}
    for match in PIN.finditer(lock.read_text(encoding="utf-8")):
        name = re.sub(r"[-_.]+", "-", match.group(1)).lower()
        found[name] = (match.group(2), set(HASH.findall(match.group(3))))
    return found


def fits(filename: str, target: str) -> bool:
    """Whether a wheel's file name says it installs on the target's system and processor with Python 3.13."""
    if not filename.endswith(".whl"):
        return False
    _, _, python, abi, platform = filename[:-4].rsplit("-", 4)
    python_ok = any(
        tag in ("py3", "py2.py3", "cp313") or (tag.startswith("cp3") and abi == "abi3" and int(tag[3:]) <= 13)
        for tag in python.split(".")
    )
    if not python_ok:
        return False
    platforms = platform.split(".")
    if "any" in platforms:
        return True
    if target == "macos-arm64":
        return any(p.startswith("macosx_") and p.endswith(("_arm64", "_universal2")) for p in platforms)
    if target == "windows-x64":
        return "win_amd64" in platforms
    if target == "linux-x64":
        return any(p.endswith("_x86_64") and ("linux" in p) for p in platforms)
    raise ValueError(f"no rule for the target {target}")


#: Files that mean a source archive holds code a compiler builds.
NATIVE = (".c", ".h", ".cc", ".cpp", ".cxx", ".pyx", ".pxd", ".rs", ".f", ".f90", "Cargo.toml")


def pure_python(archive: dict) -> bool:
    """Whether a source archive holds only code that needs no compiler, read from the archive itself."""
    with urllib.request.urlopen(archive["url"], timeout=60) as answer:
        data = answer.read()
    if archive["filename"].endswith(".zip"):
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as packed:
            names = packed.getnames()
    return not any(name.endswith(NATIVE) for name in names)


def release_of(name: str, version: str) -> dict:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as answer:
        return json.load(answer)


def files_of(name: str, version: str) -> list[dict]:
    return release_of(name, version)["urls"]


def record() -> dict[str, dict[str, dict]]:
    made: dict[str, dict[str, dict]] = {}
    for target in shipped_targets():
        made[target] = {}
        lock = LOCKS / f"{target}.txt"
        ships = shipped_names(lock)
        for name, (version, hashes) in sorted(pins(lock).items()):
            release = release_of(name, version)
            wheels = [f for f in release["urls"] if f["digests"]["sha256"] in hashes and fits(f["filename"], target)]
            best = sorted(wheels, key=lambda f: f["filename"])[0] if wheels else None
            licence = stated_licence(release["info"]) or (licence_from_wheel(wheels[0]) if wheels else "unknown")
            entry: dict = {
                "version": version,
                "ships": name in ships,
                "licence": licence,
                "wheel": best["filename"] if best else None,
                "sha256": best["digests"]["sha256"] if best else None,
            }
            if best is None:
                sources = [
                    f
                    for f in files_of(name, version)
                    if f["packagetype"] == "sdist" and f["digests"]["sha256"] in hashes
                ]
                entry["source"] = sources[0]["filename"] if sources else None
                entry["pure_python"] = bool(sources) and pure_python(sources[0])
            made[target][name] = entry
    return made


if __name__ == "__main__":
    RECORD.write_text(json.dumps(record(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {RECORD}")
