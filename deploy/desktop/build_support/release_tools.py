"""Run explicit packaging steps in the build environment."""

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import sys
from collections.abc import Mapping
from pathlib import Path

from build_model import release_versions
from packaging.version import InvalidVersion, Version


def release_notes(changelog: str, version: str) -> str:
    """The text of a version's section of the change log: the lines under its `## <version> (<date>)` heading, up to the
    next `## ` heading. The versions are compared as versions, so `0.1.0a1` finds `## 0.1.0a1 (...)`. A version with no
    section, or an empty one, raises `ValueError` saying so, so a release is never made with empty notes. A section
    still headed `(unreleased)` is refused too: the section is frozen and dated when the candidate is cut, before its
    build."""
    wanted = Version(version)
    found = False
    lines: list[str] = []
    for line in changelog.splitlines():
        heading = re.match(r"##\s+(\S+)(?:\s+\((.*)\))?\s*$", line)
        if heading:
            if found:
                break
            try:
                found = Version(heading.group(1)) == wanted
            except InvalidVersion:
                found = False
            if found and (heading.group(2) or "").strip().lower() == "unreleased":
                raise ValueError(
                    f"CHANGELOG.md's section for {wanted} is still headed (unreleased); "
                    "date it when the candidate is cut, before its build"
                )
            continue
        if found:
            lines.append(line)
    text = "\n".join(lines).strip()
    if not text:
        raise ValueError(
            f"CHANGELOG.md has no section for version {wanted}; add `## {wanted} (<date>)` and what changed"
        )
    return text + "\n"


MAKER_FILE = Path(__file__).resolve().with_name("maker.json")


def read_maker(path: Path = MAKER_FILE) -> dict[str, str]:
    """The maker's name and copyright line, kept once in the release metadata. A missing, unreadable or empty one
    raises, so an installer is never built with no publisher."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SystemExit(f"The maker file {path.name} can't be read") from error
    maker, copyright_line = (data.get(key, "") if isinstance(data, dict) else "" for key in ("maker", "copyright"))
    if (
        not isinstance(maker, str)
        or not maker.strip()
        or not isinstance(copyright_line, str)
        or not copyright_line.strip()
    ):
        raise SystemExit(f"The maker file {path.name} must name the maker and its copyright line")
    return {"maker": maker.strip(), "copyright": copyright_line.strip()}


def write_build_stamp(path: Path, env: Mapping[str, str], maker: str = "") -> bool:
    """Stamp the build's number, commit and maker where the app reads them (`engine/build_info.py`), from the build
    service's run number and commit. A build with no run number and commit (one made by hand on a computer) is left
    without a number, which About says; the maker alone is still stamped when there is one."""
    number, commit = env.get("GITHUB_RUN_NUMBER", ""), env.get("GITHUB_SHA", "")
    maker_line = f"maker: {json.dumps(maker)}\n" if maker.strip() else ""
    if not number.isdigit() or int(number) < 1 or not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        if maker_line:
            path.write_text(maker_line, encoding="utf-8")
        return False
    path.write_text(f"number: {int(number)}\ncommit: {commit[:7]}\n{maker_line}", encoding="utf-8")
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("prepare", "notes", "dmg", "wizard-art", "hashes"))
    parser.add_argument("--out", help="notes: the file to write the release notes to")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]  # the repository root
    if args.step == "prepare":
        # A build started by hand from the Actions tab has no tag: it is the version the package says.
        tag = os.environ.get("RELEASE_TAG") or "v" + importlib.metadata.version("thimbleby")
        version, numeric = release_versions(tag)
        maker = read_maker()
        with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as output:
            output.write(
                f"APP_VERSION={version}\nWINDOWS_VERSION={numeric}\n"
                f"APP_PUBLISHER={maker['maker']}\nAPP_COPYRIGHT={maker['copyright']}\n"
            )
        write_build_stamp(root / "catalog" / "build.yaml", os.environ, maker["maker"])
    elif args.step == "notes":
        # Runs before anything is built, so a tag with no section in the change log stops there.
        try:
            version, _ = release_versions(os.environ.get("RELEASE_TAG", ""))
            notes = release_notes((root / "CHANGELOG.md").read_text(encoding="utf-8"), version)
        except (ValueError, OSError) as error:
            raise SystemExit(str(error)) from error
        Path(args.out).write_text(notes, encoding="utf-8")
    elif args.step == "dmg":
        if platform.system() != "Darwin":
            raise SystemExit("Create a disk image on a native macOS builder")
        version, _ = release_versions("v" + os.environ["APP_VERSION"])
        architecture = platform.machine().lower()
        if architecture not in {"arm64", "x86_64"}:
            raise SystemExit("Unknown build architecture")
        app = root / "dist" / "Thimbleby.app"
        if not app.is_dir():
            raise SystemExit("The application bundle is missing")
        sys.path.insert(0, str(root))  # the checkout's own brand files, as the freeze does
        import dmg_settings
        import dmgbuild

        from engine import installer_art

        background, _ = installer_art.write_dmg_background(root / "build" / "dmg-art", dmg_settings.LINES)
        destination = root / "dist" / f"Thimbleby-{version}-macos-{architecture}.dmg"
        destination.unlink(missing_ok=True)
        dmgbuild.build_dmg(
            str(destination),
            dmg_settings.volume_name(version),
            settings={**dmg_settings.settings(app.name, background), "files": [str(app)]},
        )
    elif args.step == "wizard-art":
        sys.path.insert(0, str(root))
        from engine import installer_art

        version, _ = release_versions("v" + os.environ["APP_VERSION"])
        installer_art.write_wizard_images(root / "build" / "installer", "Thimbleby", f"Version {version}")
    else:
        artifacts = sorted(
            path for path in (root / "dist").iterdir() if path.suffix in {".dmg", ".exe"} and path.is_file()
        )
        if not artifacts:
            raise SystemExit("No installer artifacts were created")
        lines = []
        for artifact in artifacts:
            with artifact.open("rb") as payload:
                checksum = hashlib.file_digest(payload, "sha256").hexdigest()
            lines.append(f"{checksum}  {artifact.name}\n")
        (root / "dist" / "SHA256SUMS.txt").write_text("".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
