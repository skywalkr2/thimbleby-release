"""Collect the installed application's modules, metadata, and bundled resources."""

import importlib.metadata
import importlib.util
import os
import platform
import sys
from pathlib import Path

from build_model import bundled_data, missing_evaluation_paths, release_versions
from packaging.version import Version
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata


def freeze_inputs(root: Path, expected_system: str) -> dict:
    if sys.platform != expected_system:
        raise SystemExit("Run this spec on its target operating system")
    version = os.environ.get("APP_VERSION")
    if not version:
        raise SystemExit("Set APP_VERSION explicitly before freezing")
    display, numeric = release_versions("v" + version)
    entries = list(importlib.metadata.entry_points(group="console_scripts", name="thimbleby"))
    if len(entries) != 1 or entries[0].value != "engine.cli:main":
        raise SystemExit("Install exactly one thimbleby console script pointing to engine.cli:main")
    distribution = entries[0].dist
    if distribution is None or Version(distribution.version) != Version(display):
        raise SystemExit("The installed package version must match the release tag")
    sys.path.insert(0, str(root))
    from engine import brandmark, build_info

    icons = root / "build" / "icons"
    icon = (
        brandmark.write_icns(icons / "Thimbleby.icns")
        if expected_system == "darwin"
        else (brandmark.write_ico(icons / "Thimbleby.ico") if expected_system == "win32" else None)
    )
    datas = list(bundled_data(root))
    for source, _ in datas:
        if not Path(source).is_dir() or not any(Path(source).rglob("*")):
            raise SystemExit(f"Required data folder is missing or empty: {source}")
    absent = missing_evaluation_paths(root)
    if absent:
        raise SystemExit(f"The evaluation corpus lists paths that are missing or empty: {', '.join(absent)}")
    if not (root / "web" / "dist" / "index.html").is_file():
        raise SystemExit("Build the front end first: web/dist/index.html is missing")
    datas.extend(copy_metadata(distribution.metadata["Name"], recursive=True))
    # The third-party notices, made from the libraries this build freezes (the desktop extra's too, whose metadata
    # and licence files the recursive copy above leaves out), with the web screens' part and the data licences.
    from engine import notices

    frozen = notices.shipped_distributions(distribution.metadata["Name"], ("desktop",))
    for dist in frozen:
        datas.extend(copy_metadata(dist.metadata["Name"]))
    if not (root / "web" / "dist" / notices.WEB_NAME).is_file():
        raise SystemExit(f"Build the front end first: web/dist/{notices.WEB_NAME} is missing")
    notice_file = root / "build" / "notices" / notices.NAME
    notice_file.parent.mkdir(parents=True, exist_ok=True)
    notice_file.write_text(notices.make(display, frozen), encoding="utf-8")
    datas.append((str(notice_file), "engine/_shipped"))
    if expected_system == "win32":
        datas.append((str(icon), "engine/_shipped"))  # the window's icon, so the app never draws it at a start
    # The window library writes its bridge into each page from its own script files; without them in the app the page
    # can't reach the app (outside links, the drawn signal) and no script runs in the window.
    if importlib.util.find_spec("webview") is not None:
        bridge = collect_data_files("webview", includes=["js/**/*"])
        if not bridge:
            raise SystemExit("The window library's script files were not found to bundle")
        datas.extend(bridge)
    hiddenimports = collect_submodules("engine")
    for package in ("api", "plugins.kit", "uvicorn", "pystray", "webview", "truststore"):
        if importlib.util.find_spec(package) is not None:
            hiddenimports.extend(collect_submodules(package))
    architecture = platform.machine().lower()
    if expected_system == "darwin" and architecture not in {"arm64", "x86_64"}:
        raise SystemExit("A native arm64 or x86_64 interpreter is required")
    return {
        "datas": datas,
        "hiddenimports": sorted(set(hiddenimports)),
        "version": display,
        "numeric_version": numeric,
        # What the system shows in brackets beside the version: the stamped build, else the version again.
        "build": str(build_info.stamp()[0] or numeric),
        "architecture": architecture,
        "icon": str(icon) if icon else None,
        "notices": str(notice_file),
    }
