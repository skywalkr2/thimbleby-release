"""Installing a pack from the Add-ons screen: download its release file from the address the catalog gives, check it
against the catalog's SHA-256 checksum, and install it beside the app. The pack's own wheel is pure Python. The
libraries it needs besides are the wheels its release lists (its dependencies and theirs, one build per platform, each
with its own checksum): exactly those are installed, never anything from a package index, and each must fit this
computer, be a built wheel and not clash with a package the app already has. A need the app and the listed libraries
don't meet is refused with what to do instead. Installing never turns a pack on, and the app uses it after the restart
the person chooses. Removing takes away only what an install from here put in place, and a library only once no
installed pack uses it."""

from __future__ import annotations

import csv
import hashlib
import io
import shutil
import sysconfig
import uuid
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from email.message import Message
from email.parser import Parser
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.tags import Tag, parse_tag, sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

from engine.folders import remove as remove_folder
from engine.legacy_names import DISTRIBUTION, addon_entry_points, distribution_version, installer_marks
from engine.state_file import put_in_place, write_whole

#: Written into an installed pack's metadata folder, so only what this app installed can be removed from here.
INSTALLER = DISTRIBUTION
#: The most a release file may be.
MAX_BYTES = 50 * 1024 * 1024
#: Written into a library's metadata folder: the packs that need it (one canonical name a line), so removing a pack
#: takes out only the libraries nothing else uses. A package without this file is a pack, or not a library of ours.
REQUIRED_BY = "REQUIRED_BY"


class InstallError(Exception):
    """A pack can't be installed or removed here; the message says why in plain words."""


class NeedsToken(InstallError):
    """The download can't be read without an access key for the place it is kept (or the one given doesn't work)."""


@dataclass
class Installed:
    name: str
    version: str
    files: int
    libraries: list[str] = field(default_factory=list)  # each library the install brought or shared, "name version"


def target() -> Path:
    """Where packs are installed: the add-ons folder on this computer, outside the app's own Python environment so
    rebuilding that environment never removes them (`engine/addons.py`)."""
    from engine import addons

    return addons.site_folder()


def library_target() -> Path:
    """Where a library of compiled code goes: the same folder as the packs, which is on the import path whatever the
    library holds."""
    return target()


def environment_places() -> list[Path]:
    """The Python environment's own folders for packages: where add-ons were installed before they had a folder of
    their own."""
    paths = sysconfig.get_paths()
    return list(dict.fromkeys(Path(paths[key]) for key in ("purelib", "platlib")))


def supported() -> dict[Tag, int]:
    """The wheel tags this computer takes, each with its rank (0 is the best fit)."""
    return {tag: rank for rank, tag in enumerate(sys_tags())}


def _tags_of(filename: str) -> frozenset[Tag]:
    return parse_wheel_filename(filename)[3]


def select(libraries: Sequence[Any], fits: Mapping[Tag, int] | None = None) -> list[Any]:
    """From a release's libraries (anything with `name`, `version` and `url`), the one build of each that fits this
    computer: of those whose wheel takes a tag this computer takes, the best fit. A library with no build for this
    computer is refused, saying so."""
    from urllib.parse import urlsplit

    fits = supported() if fits is None else fits
    by_name: dict[str, list[Any]] = {}
    for library in libraries:
        by_name.setdefault(str(canonicalize_name(library.name)), []).append(library)
    chosen = []
    for builds in by_name.values():
        ranked = []
        for build in builds:
            tags = _tags_of(urlsplit(build.url).path.rsplit("/", 1)[-1])
            ranks = [fits[t] for t in tags if t in fits]
            if ranks:
                ranked.append((min(ranks), build))
        if not ranked:
            raise InstallError(
                f"{builds[0].name} has no build for this computer, so this add-on can't be installed from here"
            )
        chosen.append(min(ranked, key=lambda pair: pair[0])[1])
    return chosen


def to_add(libraries: Sequence[Any], place: Path | None = None) -> list[tuple[str, str]]:
    """The libraries (name and version) an install of these would add: those not already in place from an earlier
    install here at the same version, for the screen to say before anything is installed."""
    found = []
    for library in libraries:
        folder = _library_folder(library.name, _places(place))
        if folder is not None and _version_of(folder) == library.version:
            continue
        found.append((library.name, library.version))
    return found


def download(url: str, expected_sha256: str, token: str | None = None, client: Any = None) -> bytes:
    """The release file, checked against its checksum. A read token goes only to the release's own host; a
    redirect to another host gets no token."""
    import httpx

    headers = {"Accept": "application/octet-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    own = client is None
    from engine.tls import certificate_problem, trusted

    client = client or httpx.Client(timeout=60, follow_redirects=True, verify=trusted())
    try:
        with client.stream("GET", url, headers=headers) as response:
            if response.status_code in (401, 403, 404):
                raise NeedsToken(
                    "this add-on's download is private, so it needs an access key, or its address is wrong"
                )
            if response.status_code >= 400:
                raise InstallError(f"the release host answered {response.status_code}; try again later")
            chunks, size = [], 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise InstallError("the release file is larger than an add-on may be")
                chunks.append(chunk)
    except httpx.HTTPError as err:
        if certificate_problem(err) is not None:
            raise InstallError(
                "this computer doesn't trust the release host's security certificate, so the file wasn't downloaded. "
                "If your company or your antivirus checks secure connections, add its certificate to this computer's "
                "trusted certificates, or ask whoever looks after the computer to, then try again"
            ) from None
        raise InstallError("the release file couldn't be downloaded; check the connection and try again") from None
    finally:
        if own:
            client.close()
    data = b"".join(chunks)
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise InstallError("the downloaded file doesn't match the catalog's checksum, so it wasn't installed")
    return data


@dataclass
class _Wheel:
    """A wheel read and checked, not yet written."""

    zip: zipfile.ZipFile
    info: str
    name: str
    version: str
    meta: Message
    pure: bool  # its files go with the pure Python packages

    @property
    def requires(self) -> list[str]:
        return self.meta.get_all("Requires-Dist", [])


def _open(data: bytes, *, own: bool, fits: Mapping[Tag, int]) -> _Wheel:
    """Read a wheel and check what it holds. A pack's own wheel is pure Python; a library may hold compiled code when
    one of its tags is a tag this computer takes. Paths outside the package's own folders are refused."""
    try:
        wheel = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise InstallError("the release file isn't a package the app can install") from None
    names = wheel.namelist()
    info_dirs = {n.split("/", 1)[0] for n in names if n.split("/", 1)[0].endswith(".dist-info")}
    if len(info_dirs) != 1:
        raise InstallError("the release file isn't a package the app can install")
    info = info_dirs.pop()
    try:
        wheel_meta = Parser().parsestr(wheel.read(f"{info}/WHEEL").decode("utf-8"))
        meta = Parser().parsestr(wheel.read(f"{info}/METADATA").decode("utf-8"))
    except KeyError:
        raise InstallError("the release file isn't a package the app can install") from None
    pure = wheel_meta.get("Root-Is-Purelib", "").strip().lower() == "true"
    tags = {t for line in wheel_meta.get_all("Tag", []) for t in parse_tag(line.strip())}
    if own:
        if not pure or not any(tag.platform == "any" and tag.abi == "none" for tag in tags):
            raise InstallError("only add-ons of pure Python install from here; this one needs installing by hand")
    elif not any(tag in fits for tag in tags):
        raise InstallError(f"{meta['Name']} isn't built for this computer, so this add-on can't be installed from here")
    for member in names:
        path = PurePosixPath(member)
        if path.is_absolute() or ".." in path.parts or path.parts[0].endswith(".data"):
            raise InstallError("the release file holds paths the app won't install")
        if _starts_by_itself(path):
            raise InstallError(
                f"the release file holds {path.name}, which runs on its own when the app starts, so it wasn't installed"
            )
    return _Wheel(wheel, info, meta["Name"], meta["Version"], meta, pure)


def _check_manifests(wheel: _Wheel) -> None:
    """Each add-on a pack's wheel declares ships a plugin.yaml the app can read and run, checked before anything is
    written: one the app couldn't read would otherwise stop the add-on, or the screen listing it, after the install."""
    import configparser

    from pydantic import ValidationError

    from engine.legacy_names import ENTRY_POINT_GROUP, OLD_ENTRY_POINT_GROUP
    from engine.plugin_manifest import MANIFEST_PARTS, manifest_from, plain_error

    try:
        text = wheel.zip.read(f"{wheel.info}/entry_points.txt").decode("utf-8")
    except KeyError:
        return
    entries = configparser.ConfigParser(delimiters=("=",), interpolation=None)
    entries.optionxform = str  # type: ignore[assignment,method-assign]
    try:
        entries.read_string(text)
    except configparser.Error:
        raise InstallError("the release file isn't a package the app can install") from None
    for group in (ENTRY_POINT_GROUP, OLD_ENTRY_POINT_GROUP):
        if not entries.has_section(group):
            continue
        for name, value in entries.items(group):
            top = value.split(":")[0].split(".")[0].strip()
            try:
                manifest = wheel.zip.read(f"{top}/plugin.yaml").decode("utf-8")
            except KeyError:
                raise InstallError(
                    f"the add-on {name} comes without the file that describes it, so the app couldn't run it"
                ) from None
            except UnicodeDecodeError:
                raise InstallError(f"the file that describes the add-on {name} can't be read") from None
            try:
                manifest_from(manifest)
            except ValidationError as err:
                raise InstallError(
                    f"the file that describes the add-on {name} doesn't fit: {plain_error(err, MANIFEST_PARTS)}"
                ) from None
            except ValueError as err:
                raise InstallError(f"the add-on {name} can't be used: {err}") from None


#: Top-level modules Python imports by itself when its folder is on the path at start.
_STARTUP_MODULES = ("sitecustomize", "usercustomize")


def _starts_by_itself(path: PurePosixPath) -> bool:
    """Whether a file of a package is one Python runs on its own: a `.pth` file (its `import` lines run) anywhere, or a
    startup module at the top. Installing a package never runs anything; these are the ways a package could."""
    if path.suffix.lower() == ".pth":
        return True
    return len(path.parts) == 1 and path.stem in _STARTUP_MODULES and path.suffix in (".py", ".pyc", ".so", ".pyd")


def _satisfied(line: str, found: Mapping[str, str]) -> bool | None:
    """Whether a requirement line is met by the packages the app has or the ones about to be added (`found`, by
    canonical name); None when the line doesn't apply (an extra, or another platform)."""
    try:
        requirement = Requirement(line)
    except InvalidRequirement:
        return False
    if requirement.marker is not None and not requirement.marker.evaluate({"extra": ""}):
        return None
    name = str(canonicalize_name(requirement.name))
    if name in found:
        have: str | None = found[name]
    else:
        try:
            have = distribution_version(requirement.name)
        except metadata.PackageNotFoundError:
            return False
    return not requirement.specifier or requirement.specifier.contains(have, prereleases=True)


def _missing(requirements: list[str], adding: Mapping[str, str] | None = None) -> list[str]:
    """The requirements the app doesn't meet, even with the libraries about to be added (`adding`, name to version)."""
    found = []
    for line in requirements:
        ok = _satisfied(line, adding or {})
        if ok is None or ok:
            continue
        try:
            requirement = Requirement(line)
        except InvalidRequirement:
            found.append(line)
            continue
        key = str(canonicalize_name(requirement.name))
        if adding and key in adding:
            found.append(f"{requirement} (the release lists {adding[key]})")
            continue
        try:
            distribution_version(requirement.name)
            found.append(str(requirement))  # here, but not at a version that meets it
        except metadata.PackageNotFoundError:
            found.append(requirement.name)
    return found


def _places(place: Path | None) -> list[Path]:
    """The folders packages are installed in: the one given, or the app's places for pure and compiled packages."""
    if place is not None:
        return [place]
    return list(dict.fromkeys([target(), library_target()]))


def _library_folder(name: str, places: Sequence[Path]) -> Path | None:
    """The metadata folder of an installed library of ours (one that records which packs need it), in any place."""
    for place in places:
        folder = _info_dir(name, place)
        if folder is not None and (folder / REQUIRED_BY).is_file():
            return folder
    return None


def _version_of(folder: Path) -> str:
    return folder.name.removesuffix(".dist-info").split("-", 1)[-1]


def _users(folder: Path) -> set[str]:
    try:
        return {
            line.strip() for line in (folder / REQUIRED_BY).read_text(encoding="utf-8").splitlines() if line.strip()
        }
    except OSError:
        return set()


def _check_slot(library: _Wheel, pack: str, places: Sequence[Path]) -> None:
    """Refuse a library that clashes with something already on this computer: a package the app has, one installed
    another way, an add-on, or a library another add-on uses at a different version."""
    for place in places:
        folder = _info_dir(library.name, place)
        if folder is None:
            continue
        marker = folder / "INSTALLER"
        ours = marker.is_file() and marker.read_text(encoding="utf-8").strip() in installer_marks()
        if not ours:
            raise InstallError(
                f"{library.name} is already here as one of the app's own packages or installed another way, so this "
                "add-on can't bring its own copy"
            )
        if not (folder / REQUIRED_BY).is_file():
            raise InstallError(f"{library.name} is an add-on already installed here, so it can't also be a library")
        others = _users(folder) - {pack}
        if _version_of(folder) != library.version and others:
            raise InstallError(
                f"{library.name} {library.version} would replace {_version_of(folder)}, which "
                f"{', '.join(sorted(others))} still uses"
            )
        return
    try:
        distribution_version(library.name)
    except metadata.PackageNotFoundError:
        return
    raise InstallError(
        f"{library.name} is one of the app's own packages, so this add-on can't bring its own copy; "
        "it needs a release that doesn't list it"
    )


def _write(wheel: _Wheel, place: Path) -> list[str]:
    """Put a wheel's files in place, with the metadata that says it was installed from here."""
    written = []
    for member in wheel.zip.infolist():
        if member.is_dir():
            continue
        destination = place / member.filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        with wheel.zip.open(member) as source, destination.open("wb") as out:
            shutil.copyfileobj(source, out)
        written.append(member.filename)
    write_whole(place / wheel.info / "INSTALLER", INSTALLER + "\n")
    record = io.StringIO()
    writer = csv.writer(record)
    for path in [*written, f"{wheel.info}/INSTALLER"]:
        if path != f"{wheel.info}/RECORD":
            writer.writerow([path, "", ""])
    writer.writerow([f"{wheel.info}/RECORD", "", ""])
    write_whole(place / wheel.info / "RECORD", record.getvalue())
    return list(dict.fromkeys([*written, f"{wheel.info}/INSTALLER", f"{wheel.info}/RECORD"]))


class _Swap:
    """The changes an install makes to what is installed, kept so they can all be taken back: a file or folder that is
    replaced or removed is moved aside first (beside its place, on the same disk), and a small file that is rewritten
    keeps its earlier text. Nothing moved aside is deleted until the whole install is in."""

    def __init__(self) -> None:
        self._aside: dict[Path, Path] = {}  # place -> the folder beside it that holds what was moved aside
        self._undo: list[Callable[[], None]] = []

    def _folder(self, place: Path) -> Path:
        if place not in self._aside:
            self._aside[place] = place.parent / f".{place.name}.aside-{uuid.uuid4().hex}"
        return self._aside[place]

    def move_aside(self, path: Path, place: Path) -> None:
        """Move a file or folder inside `place` aside, to come back if the install is taken back."""
        if not path.exists():
            return
        kept = self._folder(place) / path.resolve().relative_to(place.resolve())
        if path.is_dir() and kept.exists():
            # Some of its files were moved aside already: the rest join them one by one.
            for child in list(path.iterdir()):
                self.move_aside(child, place)
            path.rmdir()
            self._undo.append(lambda: path.mkdir(parents=True, exist_ok=True))
            return
        kept.parent.mkdir(parents=True, exist_ok=True)
        put_in_place(path, kept)
        self._undo.append(lambda: _put_back(kept, path))

    def put(self, staged: Path, goal: Path, place: Path) -> None:
        """Move a file written in the staging folder to its place, moving aside what was there."""
        self.move_aside(goal, place)
        goal.parent.mkdir(parents=True, exist_ok=True)
        # Recorded before the move, so a move that fails still takes back the folders made for it.
        self._undo.append(lambda: _unlink_up_to(goal, place))
        put_in_place(staged, goal)

    def rewrite(self, path: Path, text: str) -> None:
        """Write a small file whole, keeping its earlier text to restore."""
        before = path.read_bytes() if path.is_file() else None

        def restore() -> None:
            if before is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(before)

        write_whole(path, text)
        self._undo.append(restore)

    def take_back(self) -> bool:
        """Undo every change, latest first. True when all of them were undone; otherwise what was moved aside is kept
        where it is, so nothing of the earlier install is lost."""
        whole = True
        for undo in reversed(self._undo):
            try:
                undo()
            except OSError:
                whole = False
        self._undo.clear()
        if whole:
            self.finish()
        return whole

    def finish(self) -> None:
        """The install is in: what was moved aside goes."""
        for folder in self._aside.values():
            remove_folder(folder, ignore_errors=True)
        self._aside.clear()
        self._undo.clear()


def _put_back(kept: Path, path: Path) -> None:
    if path.is_dir() and not any(path.iterdir()):
        path.rmdir()  # a folder the taken-back install left empty, where the earlier one goes back
    path.parent.mkdir(parents=True, exist_ok=True)
    put_in_place(kept, path)


def _unlink_up_to(path: Path, place: Path) -> None:
    """Delete a file, and the folders above it inside `place` that it leaves empty."""
    path.unlink(missing_ok=True)
    folder = path.parent
    while folder != place and folder.is_relative_to(place) and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def _staging(place: Path) -> Path:
    """A new empty folder beside `place`, on the same disk, where a wheel is unpacked before it is moved in."""
    folder = place.parent / f".{place.name}.staging-{uuid.uuid4().hex}"
    folder.mkdir(parents=True)
    return folder


def install(
    data: bytes,
    place: Path | None = None,
    libraries: Sequence[bytes] = (),
    *,
    fits: Mapping[Tag, int] | None = None,
) -> Installed:
    """Install a pack's wheel of pure Python with the library wheels its release lists: check what each holds and
    needs, refuse a clash with what the app already has, unpack every wheel beside its place, and only then swap: an
    earlier install of the same pack made from here is moved aside and the new files moved in. Nothing is written
    until every wheel has passed, and a failure at any step leaves the earlier version installed as it was."""
    fits = supported() if fits is None else fits
    pack = _open(data, own=True, fits=fits)
    _check_manifests(pack)
    libs = [_open(blob, own=False, fits=fits) for blob in libraries]
    adding = {str(canonicalize_name(lib.name)): lib.version for lib in libs}
    if len(adding) != len(libs):
        raise InstallError("the release lists a library twice")
    pack_key = str(canonicalize_name(pack.name))
    if pack_key in adding:
        raise InstallError("the release lists the add-on itself as a library")
    for lib in libs:
        _check_slot(lib, pack_key, _places(place))
    missing = _missing(pack.requires, adding)
    for lib in libs:
        missing += [m for m in _missing(lib.requires, adding) if m not in missing]
    if missing:
        have = "the app or the add-on's own libraries" if libs else "the app"
        raise InstallError(
            f"this add-on needs {', '.join(missing)}, which {have} doesn't have; "
            + ("the release has to list it" if libs else "install it by hand")
        )
    pure_place = place or target()
    plat_place = place or library_target()
    # Every wheel is unpacked beside its place first; nothing installed changes until all of them are written.
    staged: list[tuple[_Wheel, Path, Path, list[str]]] = []  # wheel, its place, its staging folder, its files
    try:
        for wheel in [*libs, pack]:
            where = pure_place if wheel is pack or wheel.pure else plat_place
            folder = _staging(where)
            staged.append((wheel, where, folder, []))
            staged[-1][3].extend(_write(wheel, folder))
    except OSError:
        _clear([folder for _, _, folder, _ in staged])
        raise InstallError("the add-on couldn't be written to this computer; nothing was changed") from None
    # Then the swap: the earlier version is moved aside and the new files moved in, all taken back on a failure.
    swap = _Swap()
    try:
        try:
            _remove_earlier(pack.name, pure_place, place, swap)
            for wheel, where, folder, files in staged:
                users: set[str] = set()
                if wheel is not pack:
                    existing = _library_folder(wheel.name, [where])
                    if existing is not None and _version_of(existing) == wheel.version and _whole(existing, where):
                        _join(existing, pack_key, swap)
                        continue
                    if existing is not None:  # an older version nothing else uses, or one with files missing
                        users = _users(existing)
                        _remove_files(existing, where, swap)
                for relative in files:
                    swap.put(folder / relative, where / relative, where)
                if wheel is not pack:
                    _join(where / wheel.info, pack_key, swap, also=users)
            written = staged[-1][3]
        except (OSError, InstallError) as err:
            whole = swap.take_back()
            if isinstance(err, InstallError):
                raise
            if not whole:
                raise InstallError(
                    "the add-on couldn't be written to this computer, and the earlier version couldn't all be put "
                    "back; remove it and install it again"
                ) from None
            raise InstallError("the add-on couldn't be written to this computer; nothing was changed") from None
        swap.finish()
    finally:
        _clear([folder for _, _, folder, _ in staged])
    return Installed(pack.name, pack.version, len(written), [f"{lib.name} {lib.version}" for lib in libs])


def _join(folder: Path, pack: str, swap: _Swap | None = None, also: Iterable[str] = ()) -> None:
    """Record that a pack (and `also`, the packs a copy it replaces was recorded for) needs the library whose metadata
    folder this is."""
    folder.mkdir(parents=True, exist_ok=True)
    text = "\n".join(sorted(_users(folder) | set(also) | {pack})) + "\n"
    if swap is not None:
        swap.rewrite(folder / REQUIRED_BY, text)
    else:
        write_whole(folder / REQUIRED_BY, text)


def _whole(folder: Path, place: Path) -> bool:
    """Whether every file an installed package's record lists is in place (a failed earlier try may have left one
    missing, and joining it would keep it broken)."""
    try:
        record = (folder / "RECORD").read_text(encoding="utf-8")
    except OSError:
        return False
    return all((place / row[0]).is_file() for row in csv.reader(record.splitlines()) if row)


def _clear(folders: Sequence[Path]) -> None:
    for folder in folders:
        remove_folder(folder, ignore_errors=True)


def _info_dir(name: str, place: Path) -> Path | None:
    wanted = name.replace("-", "_").lower()
    found = [folder for folder in place.glob("*.dist-info") if folder.name.split("-", 1)[0].lower() == wanted]
    # A metadata folder left part-written holds no INSTALLER; the whole one wins.
    found.sort(key=lambda folder: not (folder / "INSTALLER").is_file())
    return found[0] if found else None


def installed_here(name: str, place: Path | None = None) -> bool:
    """Whether a pack of this name was installed from here, so it can be removed from here."""
    folder = _info_dir(name, place or target())
    marker = folder / "INSTALLER" if folder is not None else None
    return marker is not None and marker.is_file() and marker.read_text(encoding="utf-8").strip() in installer_marks()


def _remove_earlier(name: str, place: Path, given: Path | None, swap: _Swap) -> None:
    folder = _info_dir(name, place)
    if folder is None:
        return
    marker = folder / "INSTALLER"
    if not marker.exists() or marker.read_text(encoding="utf-8").strip() not in installer_marks():
        raise InstallError(f"{name} was installed another way; update it the same way, or remove it first")
    remove(name, given, swap=swap)


def remove(name: str, place: Path | None = None, *, swap: _Swap | None = None) -> None:
    """Take away a pack installed from here: the files its record lists, and its metadata folder; then each library it
    needed that no other installed pack uses. A failure part-way puts back what was taken (`swap`: an install that
    replaces this pack takes it back itself)."""
    if swap is None:
        own = _Swap()
        try:
            remove(name, place, swap=own)
        except OSError:
            if own.take_back():
                raise InstallError("the add-on couldn't be removed from this computer; nothing was changed") from None
            raise InstallError(
                "the add-on couldn't all be removed from this computer; remove it again, or delete what is left of it"
            ) from None
        except InstallError:
            own.take_back()
            raise
        own.finish()
        return
    place = place or target()
    folder = _info_dir(name, place)
    if folder is None:
        raise InstallError(f"{name} isn't installed")
    installer = (folder / "INSTALLER").read_text(encoding="utf-8").strip() if (folder / "INSTALLER").exists() else ""
    if installer not in installer_marks():
        raise InstallError(f"{name} was installed another way, so it is removed the same way")
    _remove_files(folder, place, swap)
    _release_libraries(str(canonicalize_name(name)), _places(None if place == target() else place), swap)


def _release_libraries(pack: str, places: Sequence[Path], swap: _Swap | None = None) -> None:
    """The libraries this pack needed stop being needed by it; one nothing else uses goes with it."""
    for place in places:
        for folder in sorted(place.glob("*.dist-info")):
            users = _users(folder)
            if pack not in users:
                continue
            if users - {pack}:
                text = "\n".join(sorted(users - {pack})) + "\n"
                if swap is not None:
                    swap.rewrite(folder / REQUIRED_BY, text)
                else:
                    write_whole(folder / REQUIRED_BY, text)
            else:
                _remove_files(folder, place, swap)


def move_old_installs(destination: Path | None = None, sources: Sequence[Path] | None = None) -> list[str]:
    """Move each add-on and library this app installed into the Python environment's own folders (the earlier way) to
    the add-ons folder, with its metadata, and take it out of the environment. Nothing the app didn't install is
    touched. One already in the add-ons folder wins: the old copy is just removed. Returns "name version" for each one
    moved, and moves nothing again on a second call."""
    destination = destination or target()
    moved = []
    for source in sources if sources is not None else environment_places():
        if not source.is_dir() or source.resolve() == destination.resolve():
            continue
        for folder in sorted(source.glob("*.dist-info")):
            marker = folder / "INSTALLER"
            try:
                ours = marker.is_file() and marker.read_text(encoding="utf-8").strip() in installer_marks()
            except OSError:
                ours = False
            if not ours or not (folder / "RECORD").is_file():
                continue
            if (destination / folder.name).exists():
                _remove_files(folder, source)
                continue
            _copy_files(folder, source, destination)
            _remove_files(folder, source)
            name, _, version = folder.name.removesuffix(".dist-info").partition("-")
            moved.append(f"{name} {version}")
    return moved


def _copy_files(folder: Path, source: Path, destination: Path) -> None:
    """Copy the files a metadata folder's record lists, and the folder itself, from one place to another; a failure
    takes back what was copied."""
    record = (folder / "RECORD").read_text(encoding="utf-8")
    paths = [row[0] for row in csv.reader(record.splitlines()) if row]
    copied: list[Path] = []
    try:
        for relative in paths:
            origin = (source / relative).resolve()
            goal = destination / relative
            if not origin.is_relative_to(source.resolve()) or not goal.resolve().is_relative_to(destination.resolve()):
                continue
            if origin.is_file():
                goal.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origin, goal)
                copied.append(goal)
        shutil.copytree(folder, destination / folder.name, dirs_exist_ok=True)
    except OSError:
        for path in copied:
            path.unlink(missing_ok=True)
        remove_folder(destination / folder.name, ignore_errors=True)
        raise


def _remove_files(folder: Path, place: Path, swap: _Swap | None = None) -> None:
    """Delete the files a metadata folder's record lists, the compiled copies of them, and the folder; with `swap`,
    each is moved aside instead, to come back if the install that removes them is taken back."""
    record = folder / "RECORD"
    paths = [row[0] for row in csv.reader(record.read_text(encoding="utf-8").splitlines()) if row]
    for relative in paths:
        path = (place / relative).resolve()
        if path.is_relative_to(place.resolve()) and path.is_file():
            if swap is not None:
                swap.move_aside(path, place)
            else:
                path.unlink()
    for relative in sorted({str(PurePosixPath(p).parent) for p in paths}, key=len, reverse=True):
        directory = place / relative
        if directory == place or not directory.is_dir():
            continue
        # The copies Python compiled of the package's own files aren't in its record; they go with it.
        cache = directory / "__pycache__"
        if cache.is_dir() and cache.resolve().is_relative_to(place.resolve()):
            if swap is not None:
                swap.move_aside(cache, place)
            else:
                remove_folder(cache)
        if not any(directory.iterdir()):
            directory.rmdir()
    if folder.exists():
        if swap is not None:
            swap.move_aside(folder, place)
        else:
            remove_folder(folder)


# ---- one file, several add-ons ----------------------------------------------------------------------------------


#: The add-ons a person removed while another add-on of the same package still used the package's files, kept in the
#: workspace's private folder: the files stay, and these read as not installed.
REMOVED_FILE = "pack-removed.json"


def _canonical(name: str) -> str:
    return name.replace("-", "_").replace(".", "_").lower()


def entries_in(package: str) -> list[str]:
    """The add-ons (by the name they run under) that an installed package provides: a package can hold several."""
    return sorted(
        {
            ep.name
            for ep in addon_entry_points()
            if ep.dist is not None and _canonical(ep.dist.name) == _canonical(package)
        }
    )


def removed_entries(private_dir: Path) -> set[str]:
    """The add-ons removed while their package stayed for another add-on."""
    import json

    try:
        data = json.loads((private_dir / REMOVED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(n) for n in data} if isinstance(data, list) else set()


def set_removed(private_dir: Path, names: list[str], removed: bool) -> None:
    """Mark add-ons as removed (their package stays), or bring them back (a new install of the package, or the files
    having gone with the last of them)."""
    import json

    from engine.state_file import write_whole

    current = removed_entries(private_dir)
    changed = current | set(names) if removed else current - set(names)
    if changed != current:
        write_whole(private_dir / REMOVED_FILE, json.dumps(sorted(changed)))
