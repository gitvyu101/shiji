# -*- mode: python ; coding: utf-8 -*-

import re
from pathlib import Path, PurePosixPath


project = Path(SPECPATH).resolve()
art = project / "assets"
required_art = (
    "chibi_idle.png",
    "chibi_happy.png",
    "chibi_sleep.png",
    "chibi_drag.png",
    "chibi_icon.png",
    "chibi_blink.png",
    "chibi_blush.png",
    "chibi_focus.png",
    "chibi_yawn.png",
    "chibi_stretch.png",
    "shiji_idle.png",
    "shiji_happy.png",
    "shiji_sleep.png",
    "shiji_blink.png",
)
missing = [name for name in required_art if not (art / name).is_file()]
if missing:
    raise SystemExit(f"Missing runtime art files in {art}: {', '.join(missing)}")
analysis = Analysis(
    [str(project / "main.py")],
    pathex=[str(project)],
    datas=[(str(art / name), "assets") for name in required_art],
    excludes=["PySide6.QtNetwork"],
)

# Core, Gui and Widgets are the Qt DLL dependencies of the Windows raster
# platform and Widgets style. The QtGui hook also collects optional plugins
# for OpenGL, other image formats and other platforms.
qt_modules = {"qtcore.pyd", "qtgui.pyd", "qtwidgets.pyd"}
qt_libraries = {"qt6core.dll", "qt6gui.dll", "qt6widgets.dll"}
qt_plugins = {
    "plugins/platforms/qwindows.dll",
    "plugins/platforms/qoffscreen.dll",
    "plugins/styles/qmodernwindowsstyle.dll",
}
unneeded_binaries = {
    "opengl32sw.dll",
    "icu.dll",
    "icuin.dll",
    "icuuc.dll",
    "libcrypto-3-x64.dll",
    "libssl-3-x64.dll",
}


def archive_path(entry):
    return entry[0].replace("\\", "/").lower()


def keep_binary(entry):
    destination = archive_path(entry)
    name = PurePosixPath(destination).name
    # Windows provides the ICU DLLs. Dependency analysis can pick up an
    # unrelated ICU distribution or optional Qt TLS backend DLLs from PATH.
    if name in unneeded_binaries or re.fullmatch(r"icu(?:dt|in|uc)\d+\.dll", name):
        return False
    if not destination.startswith("pyside6/"):
        return True
    relative = destination.removeprefix("pyside6/")
    if relative.startswith("plugins/"):
        return relative in qt_plugins
    if name.startswith("qt6") and name.endswith(".dll"):
        return name in qt_libraries
    if name.startswith("qt") and name.endswith(".pyd"):
        return name in qt_modules
    return True


binaries = [entry for entry in analysis.binaries if keep_binary(entry)]
# ShijiPet's labels are supplied by the app and it loads no QTranslator.
datas = [entry for entry in analysis.datas if not archive_path(entry).startswith("pyside6/translations/")]
pyz = PYZ(analysis.pure)
icon = art / "shijipet.ico"
exe = EXE(
    pyz,
    analysis.scripts,
    binaries,
    datas,
    name="ShijiPet",
    console=False,
    icon=str(icon) if icon.is_file() else None,
    upx=False,
)
