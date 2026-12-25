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
from datetime import UTC, date, datetime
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


def keep_passed(installers: Path, passed: set[str], expected: list[str]) -> tuple[list[str], list[str]]:
    """Keep only the installers whose whole build job passed, so a release lists and attaches no file that a failed
    build left behind. `installers` holds one folder per kept build (`Thimbleby-<version>-<target>-unsigned`), `passed`
    the targets whose job reached its end, `expected` the targets the run chose. Removes the other folders and returns
    the targets kept and the targets missing, in the order chosen."""
    import shutil

    kept: list[str] = []
    for folder in sorted(p for p in installers.iterdir() if p.is_dir()) if installers.is_dir() else []:
        target = next((t for t in expected if folder.name.endswith(f"-{t}-unsigned")), None)
        if target is not None and target in passed:
            kept.append(target)
        else:
            shutil.rmtree(folder)
    return [t for t in expected if t in kept], [t for t in expected if t not in kept]


def _passed_step(installers: Path, passed_dir: Path, expected_json: str) -> None:
    """The release's `passed` step: keep what passed, say in the run which installers are missing, and stop when none
    passed."""
    expected = [t["target"] for t in json.loads(expected_json)["include"]]
    passed = {p.name for p in passed_dir.iterdir()} if passed_dir.is_dir() else set()
    kept, missing = keep_passed(installers, passed, expected)
    lines = [f"Installers in this release: {', '.join(kept) or 'none'}."]
    if missing:
        lines.append(f"Missing, because their build didn't pass: {', '.join(missing)}.")
        print(f"::warning::{lines[-1]}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")
    (installers.parent / "missing.txt").write_text("".join(t + "\n" for t in missing), encoding="utf-8")
    print("\n".join(lines))
    if not kept:
        raise SystemExit("No installer's build passed, so there is nothing to release.")


def check_catalog_key(facts: str, tagged: bool) -> str:
    """What to say about the key the built app checks the product's own add-on catalog with (`pack_catalog_key` in the
    build's facts): nothing when it is there, a warning when a build made by hand has none. A tag without one, or any
    build with one that isn't a key, raises `ValueError`: the app would refuse its own catalog."""
    from engine.catalog_signature import is_public_key
    from engine.yaml_load import load_yaml

    key = str((load_yaml(facts) or {}).get("pack_catalog_key") or "").strip()
    fix = "Set the repository variable PACK_CATALOG_KEY to the public key the catalog is signed with"
    if key and not is_public_key(key):
        raise ValueError(f"The catalog key isn't a public key (32 bytes, as base64 text). {fix}.")
    if not key and tagged:
        raise ValueError(f"The catalog key isn't set, so the app could not check its own add-on catalog. {fix}.")
    return "" if key else "The catalog key isn't set: this build refuses the product's own add-on catalog."


STEPS = ("prepare", "notes", "catalog-key", "ai-prices", "dmg", "wizard-art", "hashes", "passed")
#: How old the check of a shipped price list may be when a release is made.
PRICES_CHECKED_WITHIN_DAYS = 30


def check_prices(prices: str, today: date) -> None:
    """Refuse a release whose list of AI prices (`catalog/ai-prices.yaml`) wasn't looked at lately: the spending limits
    count from it. Raises `ValueError` naming each service, how old its check is and the page to read. Only a release
    asks; the app itself works with the list it has, however old."""
    from engine.yaml_load import load_yaml

    old = []
    for service, listed in ((load_yaml(prices) or {}).get("services") or {}).items():
        days = (today - date.fromisoformat(str(listed["checked"]))).days
        if days > PRICES_CHECKED_WITHIN_DAYS:
            old.append(f"{service}: checked {days} days ago; compare it with {listed['page']}")
    if old:
        raise ValueError(
            f"The AI prices were checked more than {PRICES_CHECKED_WITHIN_DAYS} days ago. Correct "
            f"catalog/ai-prices.yaml and its checked day. {'; '.join(old)}."
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("--out", help="notes: the file to write the release notes to")
    parser.add_argument("--installers", help="passed: the folder of the installers the builds kept")
    parser.add_argument("--passed", help="passed: the folder of the targets whose build passed")
    args = parser.parse_args()
    if args.step == "passed":
        _passed_step(Path(args.installers), Path(args.passed), os.environ["EXPECTED"])
        return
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
    elif args.step == "catalog-key":
        sys.path.insert(0, str(root))
        try:
            said = check_catalog_key(
                (root / "catalog" / "product.yaml").read_text(encoding="utf-8"), os.environ.get("TAGGED") == "true"
            )
        except ValueError as error:
            print(f"::error::{error}")
            raise SystemExit(1) from error
        if said:
            print(f"::warning::{said}")
    elif args.step == "ai-prices":
        sys.path.insert(0, str(root))
        try:
            check_prices((root / "catalog" / "ai-prices.yaml").read_text(encoding="utf-8"), datetime.now(UTC).date())
        except ValueError as error:
            print(f"::error::{error}")
            raise SystemExit(1) from error
    elif args.step == "dmg":
        if platform.system() != "Darwin":
            raise SystemExit("Create a disk image on a native macOS builder")
        version, _ = release_versions("v" + os.environ["APP_VERSION"])
        architecture = platform.machine().lower()
        if architecture != "arm64":
            raise SystemExit("The Mac installer is built for a Mac with an Apple chip only")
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
