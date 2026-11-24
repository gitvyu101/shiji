"""Build the portable Windows release with PyInstaller."""

from pathlib import Path

import PyInstaller.__main__


def build() -> None:
    project = Path(__file__).resolve().parent
    PyInstaller.__main__.run(
        [
            str(project / "ShijiPet.spec"),
            "--clean",
            "--noconfirm",
            "--distpath",
            str(project / "dist" / "v0.3"),
            "--workpath",
            str(project / "build" / "v0.3"),
        ]
    )


if __name__ == "__main__":
    build()
