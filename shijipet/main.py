"""时寂桌宠入口。"""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from shijipet.paths import APP_NAME, ORG_NAME
from shijipet.window import PetWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    # 不因最后一个窗口关闭而退出（托盘常驻）
    app.setQuitOnLastWindowClosed(False)

    win = PetWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
