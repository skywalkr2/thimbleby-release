"""Validate explicit build inputs without accessing external state."""

import re
from pathlib import Path, PurePath

import yaml
from packaging.version import Version


def release_versions(tag: str) -> tuple[str, str]:
    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?(?:\.post\d+)?", tag):
        raise ValueError("Use a vMAJOR.MINOR.PATCH tag, optionally with a prerelease or post-release suffix")
    version = Version(tag[1:])
    if any(part > 65535 for part in version.release):
        raise ValueError("Version components exceed the installer version limit")
    numeric = ".".join(str(part) for part in version.release)
    return str(version), numeric


#: The folders of the checkout the frozen app reads, at the same place under the frozen resource root as they are in the
#: checkout (`engine/shipped.py` and `engine/plugin_host.py` find them from the modules' own location): the built
#: screens, the starting templates, the AI endpoint catalog, the folders of non-code files inside `engine/`, and the
#: kit for defining one's own plugin. The fictional workspaces and the example plugin are not here: nothing made-up
#: ships in an installed app, except the allowlisted evaluation corpus (`EVALUATION_MANIFEST`), which is bundled as an
#: internal resource folder and never as a workspace.
BUNDLED_FOLDERS = (
    "web/dist",
    "templates",
    "catalog",
    "engine/defaults",
    "engine/guide",
    "engine/prompts",
    "engine/playbook",
    "engine/ai/adapters",
    "plugins/kit",
    "web/src/assets/brand",
    "docs/licenses",
)


#: The allowlist of the evaluation corpus: which folders of which fictional workspace are bundled, and into what.
EVALUATION_MANIFEST = Path(__file__).with_name("evaluation_corpus.yaml")
#: Where the frozen app keeps its internal resources, beside `engine/shipped.py` (`engine.shipped.PACKAGED`).
SHIPPED_FOLDER = "engine/_shipped"


def evaluation_manifest() -> dict:
    return yaml.safe_load(EVALUATION_MANIFEST.read_text(encoding="utf-8"))


def evaluation_corpus(root: PurePath) -> tuple[tuple[str, str], ...]:
    """The allowlisted folders of the evaluation corpus as (source, destination) pairs for the freeze; nothing outside
    the manifest is bundled."""
    manifest = evaluation_manifest()
    return tuple(
        (str(root / manifest["source"] / path), f"{SHIPPED_FOLDER}/{manifest['destination']}/{path}")
        for path in manifest["paths"]
    )


def missing_evaluation_paths(root: Path) -> list[str]:
    """The manifest's paths that are missing or empty under `root`; the build fails when there are any."""
    return [
        source for source, _ in evaluation_corpus(root) if not Path(source).is_dir() or not any(Path(source).rglob("*"))
    ]


def bundled_data(root: PurePath) -> tuple[tuple[str, str], ...]:
    return (*((str(root / folder), folder) for folder in BUNDLED_FOLDERS), *evaluation_corpus(root))
