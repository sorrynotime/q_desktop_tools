"""桌面工具：独立悬浮面板入口。"""

import sys

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication

from app.window import FloatingWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("桌面工具")

    font = QFont("Microsoft YaHei UI")
    font.setPointSizeF(9.0)
    app.setFont(font)

    win = FloatingWindow()
    app.setQuitOnLastWindowClosed(win.tray is None)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
