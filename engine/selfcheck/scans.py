"""Scans that keep specifics out of the product's code (design 10.2).

Each scan returns findings; an empty list means it passed. Values read from a private workspace are never printed,
only the file and line where they were found, so a scan log can't leak them.
"""

from __future__ import annotations

import ast
import io
import json
import re
import tokenize
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import get_args

from pydantic import BaseModel

from engine.config.schema import FILES
from engine.yaml_load import load_yaml

REPO = Path(__file__).resolve().parents[2]
CODE_DIRS = ("engine", "api", "web/src", "web/e2e", "plugins", "tests")
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".yaml", ".yml", ".json", ".md"}
SKIP_PARTS = {"__pycache__", "node_modules", "fixtures", ".pytest_cache"}
ADAPTERS = Path("engine/ai/adapters")
#: The made-up workspaces are the source of the terms the scans look for, so the scans never read them as code.
TEST_DATA = Path("tests/workspaces")
# The maker's name belongs to the installers, the About line and the licence files, never to code or test data.
MAKER = Path("deploy/desktop/build_support/maker.json")
_LEGAL_FORMS = {"llc", "inc", "inc.", "ltd", "ltd.", "limited", "gmbh", "corp", "corp.", "co", "co.", "plc", "sa", "bv"}
#: The named place for public-service data: the names and public addresses of real businesses whose public services
#: everyone uses (shipping carriers' tracking pages, say). Data files only; a web address there is not "a URL in code".
PUBLIC_SERVICES = Path("engine/defaults/public_services")
MIN_TERM = 4

URL = re.compile(r"https?://[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
DATED_COMMENT = [
    re.compile(r"\b\d{1,2}/\d{1,2}\b"),
    re.compile(r"\b20\d\d-\d\d-\d\d\b"),
    re.compile(r"\bper [A-Z][a-z]+"),
    re.compile(r"\b[A-Z][a-z]+ (said|asked|wants|decided)\b"),
]
#: Modules that reach the network or start processes; a name covers its submodules too. Packages that also hold pure
#: helpers (urllib.parse, http.HTTPStatus) are listed by their reaching submodules only.
NETWORK_MODULES = {
    "requests",
    "httpx",
    "urllib3",
    "aiohttp",
    "socket",
    "ssl",
    "subprocess",
    "ftplib",
    "smtplib",
    "telnetlib",
    "xmlrpc",
    "urllib.request",
    "http.client",
    "http.server",
    "http.cookiejar",
}


def reaches_network(module: str) -> str | None:
    """The listed module an import reaches, if any: the module itself or a package above it."""
    parts = module.split(".")
    for end in range(len(parts), 0, -1):
        name = ".".join(parts[:end])
        if name in NETWORK_MODULES:
            return name
    return None


@dataclass(frozen=True)
class Finding:
    scan: str
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.scan}: {self.path}:{self.line}: {self.message}"


# ---- file walking ----------------------------------------------------------------------------------------------------


def code_files(root: Path = REPO, *, exclude: Iterable[Path] = ()) -> Iterator[Path]:
    excluded = [root / e for e in (*exclude, TEST_DATA)]
    for top in CODE_DIRS:
        base = root / top
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in CODE_SUFFIXES:
                continue
            if SKIP_PARTS & set(path.relative_to(root).parts):
                continue
            if any(path.is_relative_to(e) for e in excluded):
                continue
            yield path


def _lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return []


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _term_hits(lines: list[str], patterns: list[tuple]) -> Iterator[tuple[int, tuple]]:
    """Each (line number, pattern entry) where an entry's pattern (its second item) matches the line, in line order and
    then pattern order. A search of the whole text first leaves out the entries (term first, pattern second) that
    match nowhere in the file, so a long list of terms isn't tried against every line of every file."""
    text = "\n".join(lines)
    lowered = text.lower() if text.isascii() else None
    present = [entry for entry in patterns if _may_contain(entry[0], text, lowered)]
    for n, line in enumerate(lines, 1) if present else ():
        for entry in present:
            if entry[1].search(line):
                yield n, entry


def _may_contain(term: str, text: str, lowered: str | None) -> bool:
    """False only when the term can't be in the text, ignoring case. Plain ASCII text and term compare in lower case;
    anything else is searched with the term's own letters matched without case (a superset of the scan's match)."""
    if lowered is not None and term.isascii():
        return term.lower() in lowered
    return re.compile(re.escape(term), re.IGNORECASE).search(text) is not None


# ---- terms from workspaces -------------------------------------------------------------------------------------------


def workspace_terms(ws_root: Path) -> set[str]:
    """Names and other specifics a workspace holds: these must never appear in code."""
    terms: set[str] = set()

    def add(value: object) -> None:
        if isinstance(value, str):
            text = value.strip()
            if len(text) >= MIN_TERM:
                terms.add(text)
            for host in URL.findall(text):
                terms.add(host.split("://", 1)[1])
        elif isinstance(value, list):
            for item in value:
                add(item)

    cfg_path = ws_root / "config" / "workspace.yaml"
    if cfg_path.exists():
        cfg = load_yaml(cfg_path.read_text(encoding="utf-8")) or {}
        add(cfg.get("name"))
        add(cfg.get("assistant_name"))
        user = cfg.get("user") or {}
        add(user.get("full_name"))
        add(user.get("aliases"))
    fields = {
        "person": ("full_name", "aliases"),
        "organization": ("name", "aliases"),
        "team": ("name", "aliases"),
        "project": ("name", "group"),
    }
    for kind, keys in fields.items():
        path = ws_root / "data" / f"{kind}.json"
        if not path.exists():
            continue
        for item in json.loads(path.read_text(encoding="utf-8")):
            for key in keys:
                add(item.get(key))
            for link in item.get("links", []):
                add(link.get("url"))
    for cfg_file in sorted((ws_root / "config").glob("*.yaml")):
        add(URL.findall(cfg_file.read_text(encoding="utf-8")))
    return terms


def maker_terms(root: Path = REPO) -> set[str]:
    """The maker's name as the build files hold it, and the same name without its legal form."""
    path = root / MAKER
    if not path.is_file():
        return set()
    name = str(json.loads(path.read_text(encoding="utf-8")).get("maker") or "").strip()
    if not name:
        return set()
    words = name.replace(",", " ").split()
    short = " ".join(words[:-1]) if len(words) > 1 and words[-1].lower() in _LEGAL_FORMS else ""
    return {name} | ({short} if short else set())


def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", re.IGNORECASE)


# ---- scans -----------------------------------------------------------------------------------------------------------


def scan_specificity(
    fixture_workspaces: list[Path], private_workspace: Path | None = None, root: Path = REPO
) -> list[Finding]:
    public = set().union(*(workspace_terms(ws) for ws in fixture_workspaces)) if fixture_workspaces else set()
    public |= maker_terms(root)
    private = workspace_terms(private_workspace) if private_workspace else set()
    patterns = [(t, _term_pattern(t), False) for t in sorted(public)]
    patterns += [(t, _term_pattern(t), True) for t in sorted(private - public)]
    findings = []
    for path in code_files(root):
        for n, (term, _, is_private) in _term_hits(_lines(path), patterns):
            shown = "a value from your private workspace" if is_private else repr(term)
            findings.append(Finding("specificity", _rel(path, root), n, f"{shown} belongs in config or data"))
    return findings


def scan_providers(extra_names: Iterable[str] = (), root: Path = REPO) -> list[Finding]:
    data = load_yaml((root / ADAPTERS / "known_vendors.yaml").read_text(encoding="utf-8"))
    names = {n.lower() for n in data.get("vendors", [])} | {n.lower() for n in extra_names if n}
    patterns = [(n, _term_pattern(n)) for n in sorted(names)]
    findings = []
    for path in code_files(root, exclude=[ADAPTERS]):
        for n, (name, _) in _term_hits(_lines(path), patterns):
            findings.append(
                Finding("provider", _rel(path, root), n, f"AI vendor or model name {name!r} outside the adapters")
            )
    return findings


def scan_patterns(root: Path = REPO) -> list[Finding]:
    findings = []
    for path in code_files(root):
        rel = _rel(path, root)
        lines = _lines(path)
        if any("://" in line for line in lines) and not Path(rel).is_relative_to(PUBLIC_SERVICES):
            for n, line in enumerate(lines, 1):
                if URL.search(line):
                    findings.append(Finding("pattern", rel, n, "a URL in code; URLs belong in config or data"))
        for n, comment in _comments(path):
            for pattern in DATED_COMMENT:
                if pattern.search(comment):
                    message = "a comment that dates or attributes a decision; put the why in the decision log"
                    findings.append(Finding("pattern", rel, n, message))
                    break
    return findings


def scan_public_services(root: Path = REPO) -> list[Finding]:
    """The named place for public-service data holds data files only: each one YAML that loads as a map, never code."""
    base = root / PUBLIC_SERVICES
    findings = []
    if not base.is_dir():
        return findings
    for path in sorted(base.rglob("*")):
        if not path.is_file() or SKIP_PARTS & set(path.relative_to(root).parts):
            continue
        rel = _rel(path, root)
        if path.suffix != ".yaml":
            findings.append(
                Finding("public services", rel, 0, "the place for public-service data holds YAML data only")
            )
            continue
        try:
            data = load_yaml(path.read_text(encoding="utf-8"))
        except Exception as err:  # a file that doesn't load is a finding, whatever it raises
            findings.append(Finding("public services", rel, 0, f"doesn't load as YAML: {type(err).__name__}"))
            continue
        if not isinstance(data, dict):
            findings.append(Finding("public services", rel, 0, "a public-service data file is a map of lists"))
    return findings


def scan_boundary(root: Path = REPO) -> list[Finding]:
    findings = []
    for path in code_files(root):
        if path.suffix != ".py":
            continue
        rel = _rel(path, root)
        top = Path(rel).parts[0]
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as err:
            findings.append(Finding("boundary", rel, err.lineno or 0, "file doesn't parse"))
            continue
        for node in ast.walk(tree):
            for module in _imported(node):
                head = module.split(".")[0]
                if top in ("engine", "api") and head == "plugins":
                    findings.append(Finding("boundary", rel, node.lineno, "core code imports from plugins/"))
                if top == "plugins":
                    own = Path(rel).parts[1]
                    others = {p.name for p in (root / "plugins").iterdir() if p.is_dir() and p.name != own}
                    if head == "plugins" or head in others:
                        findings.append(Finding("boundary", rel, node.lineno, "plugins meet only through the core"))
                    if head == "engine" and not (
                        module == "engine.plugin_api" or module.startswith("engine.plugin_api.")
                    ):
                        findings.append(
                            Finding(
                                "boundary",
                                rel,
                                node.lineno,
                                "plugins may import only engine.plugin_api from the engine",
                            )
                        )
                    # `from urllib import request` reaches urllib.request: an imported name counts as a submodule.
                    names = [a.name for a in node.names] if isinstance(node, ast.ImportFrom) else []
                    reached = next(
                        (r for r in map(reaches_network, [module, *(f"{module}.{n}" for n in names)]) if r), None
                    )
                    if reached:
                        findings.append(
                            Finding(
                                "boundary", rel, node.lineno, f"bundled plugins use the core's clients, not {reached}"
                            )
                        )
    return findings


def scan_config_coverage() -> list[Finding]:
    findings = []

    def walk(model: type[BaseModel], where: str) -> None:
        for key, info in model.model_fields.items():
            path = f"{where}.{key}"
            if not info.description:
                findings.append(Finding("config", "engine/config/schema.py", 0, f"{path} has no description"))
            if info.is_required():
                findings.append(Finding("config", "engine/config/schema.py", 0, f"{path} has no default"))
            for inner in _models_in(info.annotation):
                walk(inner, path)

    for name, model in FILES.items():
        walk(model, name)
    return findings


def _models_in(annotation: object) -> list[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [m for arg in get_args(annotation) for m in _models_in(arg)]


# ---- helpers ---------------------------------------------------------------------------------------------------------


def _imported(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
        return [node.module]
    return []


def _comments(path: Path) -> Iterator[tuple[int, str]]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        try:
            for tok in tokenize.generate_tokens(io.StringIO(text).readline):
                if tok.type == tokenize.COMMENT:
                    yield tok.start[0], tok.string
        except (tokenize.TokenError, IndentationError):
            return
    elif path.suffix in {".ts", ".tsx", ".js", ".jsx"}:
        for n, line in enumerate(text.splitlines(), 1):
            if "//" in line:
                yield n, line.split("//", 1)[1]
    elif path.suffix in {".yaml", ".yml"}:
        for n, line in enumerate(text.splitlines(), 1):
            if "#" in line:
                yield n, line.split("#", 1)[1]
