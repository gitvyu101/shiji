"""Build the portable Windows release with PyInstaller."""

from __future__ import annotations

import argparse
from pathlib import Path

import PyInstaller.__main__

DEFAULT_VERSION = "v0.4"


def build(version: str = DEFAULT_VERSION) -> None:
    project = Path(__file__).resolve().parent
    PyInstaller.__main__.run(
        [
            str(project / "ShijiPet.spec"),
            "--clean",
            "--noconfirm",
            "--distpath",
            str(project / "dist" / version),
            "--workpath",
            str(project / "build" / version),
        ]
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=DEFAULT_VERSION, help="Release subfolder name (default: v0.4)")
    args = parser.parse_args()
    build(args.version)
