"""Files the product ships beside its code: starting templates, the AI endpoint catalog, the built web screens, the
evaluation corpus.

An installed package carries them in `engine/_shipped/` (the wheel's build hook copies them there); a checkout of the
repository uses them where they are. Code asks for a shipped folder by name and never builds the path itself.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from engine.yaml_load import load_yaml

PACKAGED = Path(__file__).resolve().parent / "_shipped"
CHECKOUT = Path(__file__).resolve().parents[1]

#: Each shipped folder: its name in the package, and where it is in a checkout.
FOLDERS = {
    "templates": "templates",
    "catalog": "catalog",
    "web": "web/dist",
    "licenses": "docs/licenses",
}

#: The two fictional workspaces of the tests, in a checkout's `tests/workspaces/`. They hold only made-up names and are
#: never offered to a person; a build from the private source tree also carries them for add-on builders' tests.
TEST_DATA = ("made-up-a", "made-up-b")
TEST_DATA_FOLDER = "tests/workspaces"


def shipped(name: str, packaged: Path = PACKAGED, checkout: Path = CHECKOUT) -> Path:
    """Where a shipped folder is: the installed package's copy when there is one, else the checkout's."""
    if name not in FOLDERS:
        raise KeyError(name)
    inside = packaged / name
    return inside if inside.is_dir() else checkout / FOLDERS[name]


def release_keys(facts: dict[str, Any]) -> list[str]:
    """The public keys this build trusts to sign a release's list of files, the one the release build signs with
    first. `release_key` in the facts is one key or a list of them (a text may hold several with spaces between, as a
    variable of the release build gives them). A second one, whose private half is kept away from the build, is what
    lets a lost or exposed first key be replaced without every installed app having to be installed again by hand."""
    kept = facts.get("release_key")
    texts = [kept] if isinstance(kept, str) else kept if isinstance(kept, list) else []
    found = (key for text in texts if isinstance(text, str) for key in re.split(r"[\s,]+", text) if key)
    return list(dict.fromkeys(found))


#: The internal folder an installed app carries the evaluation corpus in: the allowlisted part of the test data's
#: second workspace that the evaluator reads (`deploy/desktop/build_support/evaluation_corpus.yaml`). It is not a
#: workspace and is never offered as one.
EVALUATION = "evaluation-corpus"


def evaluation(packaged: Path | None = None, checkout: Path | None = None) -> Path:
    """Where the evaluator finds its cases, learning pairs, scenarios, replays and the settings and records a case run
    starts from: the installed app's internal corpus when it has one, else the test workspace they are kept in (the
    checkout's `tests/workspaces/made-up-b`). One corpus; the installed app carries a copy of the allowlisted
    part, never a second one."""
    packaged = PACKAGED if packaged is None else packaged
    checkout = CHECKOUT if checkout is None else checkout
    inside = packaged / EVALUATION
    return inside if inside.is_dir() else made_up_workspace("made-up-b", checkout)


def evaluation_found(root: Path | None = None) -> bool:
    """Whether the evaluation corpus is there: its folder of golden cases holds at least one case."""
    folder = (root if root is not None else evaluation()) / "evals"
    return folder.is_dir() and any(folder.glob("*.yaml"))


def made_up_workspace(name: str = "made-up-b", checkout: Path = CHECKOUT, packaged: Path = PACKAGED) -> Path:
    """A fictional test workspace's folder, to copy a new workspace from: the checkout's, else the copy a build from
    the private source tree carries. A public build has neither."""
    if name not in TEST_DATA:
        raise KeyError(name)
    here = checkout / TEST_DATA_FOLDER / name
    inside = packaged / "made-up" / name
    return here if (here / "config" / "workspace.yaml").is_file() or not inside.is_dir() else inside


def made_up_workspace_found(
    name: str = "made-up-b", checkout: Path = CHECKOUT, packaged: Path = PACKAGED
) -> Path | None:
    """The test workspace's folder when this install holds it, else None."""
    folder = made_up_workspace(name, checkout, packaged)
    return folder if (folder / "config" / "workspace.yaml").is_file() else None


def product(packaged: Path = PACKAGED, checkout: Path = CHECKOUT) -> dict[str, Any]:
    """Facts about this build (`catalog/product.yaml`), such as where feedback goes; empty when there are none."""
    path = shipped("catalog", packaged, checkout) / "product.yaml"
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def is_shipped_catalog(address: str, facts: dict[str, Any] | None = None) -> bool:
    """Whether an address is the current shipped catalog or one of its former addresses."""
    facts = product() if facts is None else facts
    current = facts.get("pack_catalog")
    former = facts.get("pack_catalog_former")
    return address == current or isinstance(former, list) and address in former
