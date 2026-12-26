"""主窗口与副窗口。

主窗口：横向排列的板块（可嵌套 2/3… 级小板块）；副窗口：竖向排列的板块（同一套板块结构）。
两个窗口的板块、图标都能互相拖动；任何改动后都写回 config.yaml 并同时刷新两个窗口。
两个窗口都是置底、无边框、可拖动、贴边吸附；右上角各有一个不可见的 28×24 热区，
只有在这里右键才会出现「关闭」（及全局 / 危险操作）。两个窗口都点了「关闭」才真正退出。
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import time

from PyQt6.QtCore import QEvent, QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import autostart
from .config import (
    ConfigError,
    backup_config,
    config_path,
    default_config,
    load_config,
    load_state,
    normalize_config,
    save_config,
    update_state,
)
from .icons import app_icon
from .launcher import launch, reveal_in_explorer
from .panel import GROUP_MIME, ITEM_MIME, Panel, clear_selection, drag_bus, item_from_path

PALETTE = ["#3b82f6", "#10b981", "#f59e0b", "#a78bfa", "#ec4899", "#06b6d4", "#ef4444", "#84cc16"]
ROOTS = ("main", "secondary")

QSS = """
QLabel#winTitle { color: #b6bdcc; font-size: 9pt; font-weight: 600; background: transparent; }
QToolButton#barButton { border: none; border-radius: 6px; color: #a3abbc; padding: 1px 7px;
    font-size: 11pt; background: transparent; }
QToolButton#barButton:hover { background: rgba(255, 255, 255, 0.14); color: #ffffff; }
QLineEdit#search { background: rgba(255, 255, 255, 0.08); border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 6px; color: #e3e6ec; padding: 1px 6px; font-size: 8pt;
    selection-background-color: #3b82f6; }
QLineEdit#search:focus { border: 1px solid rgba(96, 165, 250, 0.85); }
QFrame#trashButton { background: rgba(239, 68, 68, 0.22); border: 1px solid rgba(239, 68, 68, 0.50);
    border-radius: 6px; }
QFrame#trashButton:hover { background: rgba(239, 68, 68, 0.36); }
QFrame#trashButton[dragOver="true"] { background: rgba(239, 68, 68, 0.72); border: 1px solid #ef4444; }
QLabel#trashIcon { font-size: 10pt; background: transparent; }
QFrame#panel { background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 12px; }
QFrame#subpanel { background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 10px; }
QFrame#subpanel3 { background: rgba(255, 255, 255, 0.04); border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 9px; }
QFrame#panel[dragOver="true"], QFrame#subpanel[dragOver="true"], QFrame#subpanel3[dragOver="true"] {
    background: rgba(96, 165, 250, 0.16); border: 1px dashed rgba(96, 165, 250, 0.9); }
QFrame#item { background: transparent; border: 1px solid transparent; border-radius: 8px; }
QFrame#item:hover { background: rgba(255, 255, 255, 0.10); }
QFrame#item[selected="true"] { background: rgba(59, 130, 246, 0.38);
    border: 1px solid rgba(147, 197, 253, 0.85); }
QLabel#itemName { color: #dde1e9; font-size: 8pt; background: transparent; }
QLabel#panelTitle { font-size: 10pt; font-weight: 700; background: transparent; }
QLabel#subTitle { font-size: 8.5pt; font-weight: 700; background: transparent; }
QLabel#panelIcon { font-size: 10pt; background: transparent; }
QLabel#subIcon { font-size: 8.5pt; background: transparent; }
QLabel#muted { color: #8890a0; font-size: 8pt; background: transparent; }
QLabel#placeholder { color: #7b8496; font-size: 8pt; background: rgba(255, 255, 255, 0.04);
    border: 1px dashed rgba(255, 255, 255, 0.16); border-radius: 8px; }
QScrollArea#panelScroll { background: transparent; border: none; }
QScrollArea#panelScroll > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 6px; margin: 0px; }
QScrollBar::handle:vertical { background: rgba(255, 255, 255, 0.24); border-radius: 3px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 0.38); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; background: transparent; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""


class TrashButton(QFrame):
    """搜索框左边的红色回收站：只在拖动图标时出现，把图标拖进来即从所在板块删除。"""

    delete_requested = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("trashButton")
        self.setFixedSize(30, 24)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip("把图标拖到这里删除")
        lab = QLabel("🗑", self)
        lab.setObjectName("trashIcon")
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(lab)

    def _set_over(self, on: bool) -> None:
        self.setProperty("dragOver", bool(on))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(ITEM_MIME):
            event.acceptProposedAction()
            self._set_over(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(ITEM_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._set_over(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._set_over(False)
        md = event.mimeData()
        if not md.hasFormat(ITEM_MIME):
            event.ignore()
            return
        try:
            payload = json.loads(bytes(md.data(ITEM_MIME)).decode("utf-8"))
        except Exception:
            event.ignore()
            return
        self.delete_requested.emit(payload)
        event.acceptProposedAction()


class FloatingBase(QWidget):
    """两个悬浮窗共用：无边框 + 置底 + 半透明圆角 + 拖动 + 贴边吸附 + 热区 + 窗口级拖放接收。"""

    def __init__(self, title: str):
        super().__init__()
        self.setWindowTitle(title)
        self.setWindowIcon(app_icon())
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnBottomHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(QSS)
        self.setAcceptDrops(True)

        self._drag_offset: QPoint | None = None
        self._opacity = 0.45
        self._bg = QColor("#5a6178")
        self._edge_snap = True
        self._first_shown = False
        self._sibling_window: FloatingBase | None = None
        self.corner: QWidget | None = None

    def _make_corner(self) -> QWidget:
        c = QWidget(self)
        c.setObjectName("corner")
        c.setFixedSize(28, 24)
        self.corner = c
        return c

    def _in_corner(self, pos: QPoint) -> bool:
        return self.corner is not None and self.corner.isVisible() and self.corner.geometry().contains(pos)

    # ---- 位置 ----

    def _screen_for(self, x: int, y: int):
        for s in QGuiApplication.screens():
            g = s.availableGeometry()
            if g.contains(QPoint(x, y)) or g.contains(QPoint(x + 40, y + 20)):
                return g
        return QGuiApplication.primaryScreen().availableGeometry()

    def _clamp(self, x: int, y: int, area) -> tuple[int, int]:
        w, h = self.width(), self.height()
        x = max(area.left(), min(x, area.right() - w + 1))
        y = max(area.top(), min(y, area.bottom() - h + 1))
        return x, y

    def _reflow(self) -> None:
        x, y = self.x(), self.y()
        self.adjustSize()
        area = self._screen_for(x, y)
        x, y = self._clamp(x, y, area)
        self.move(x, y)

    def _snap_to_edge(self) -> None:
        if not self._edge_snap:
            return
        area = self._screen_for(self.x(), self.y())
        g = self.frameGeometry()
        x, y = g.x(), g.y()
        m = 16
        if abs(x - area.left()) <= m:
            x = area.left()
        if abs(x + g.width() - area.right() - 1) <= m:
            x = area.right() - g.width() + 1
        if abs(y - area.top()) <= m:
            y = area.top()
        if abs(y + g.height() - area.bottom() - 1) <= m:
            y = area.bottom() - g.height() + 1
        x, y = self._clamp(x, y, area)
        if (x, y) != (g.x(), g.y()):
            self.move(x, y)

    def _sibling_hwnd(self) -> int:
        w = self._sibling_window
        if w is None or not w.isVisible():
            return 0
        try:
            return int(w.winId())
        except Exception:
            return 0

    def _send_to_bottom(self) -> None:
        """主/副窗口同级：都压在普通窗口之下；彼此之间被激活的那个在上面，不再被对方盖住。"""
        if sys.platform != "win32":
            return
        try:
            u = ctypes.windll.user32
            flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
            hwnd = int(self.winId())
            u.SetWindowPos(hwnd, 1, 0, 0, 0, 0, flags)  # HWND_BOTTOM：压到普通窗口之下
            other = self._sibling_hwnd()
            if other:
                # 把兄弟窗口紧贴到自己下面 → 自己仍在兄弟之上、所有普通窗口之下
                u.SetWindowPos(other, hwnd, 0, 0, 0, 0, flags)
        except Exception:
            pass

    # ---- 拖放：落在窗口空白处 ----

    @staticmethod
    def _drop_acceptable(md) -> bool:
        return md.hasFormat(GROUP_MIME) or md.hasFormat(ITEM_MIME) or md.hasUrls()

    def dragEnterEvent(self, event):
        if self._drop_acceptable(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._drop_acceptable(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    # ---- 事件 ----

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(0, 0, -1, -1)
        alpha = int(max(0.2, min(1.0, self._opacity)) * 255)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        brush = QColor(self._bg)
        brush.setAlpha(alpha)
        p.setBrush(brush)
        p.drawRoundedRect(rect, 14, 14)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            clear_selection()
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            self._snap_to_edge()
            self._after_move()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _after_move(self) -> None:
        pass

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowActivate:
            QTimer.singleShot(0, self._send_to_bottom)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._send_to_bottom)
        if not self._first_shown:
            self._first_shown = True
            self._on_first_shown()

    def _on_first_shown(self) -> None:
        pass


class FloatingWindow(FloatingBase):
    def __init__(self):
        super().__init__("桌面工具")
        self._load_error: str | None = None
        self.tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._tray_auto = None
        self.sub: SecondaryWindow | None = None
        self._main_closed = False

        self._state = load_state()
        self._collapsed = bool(self._state.get("collapsed", False))
        self.cfg = self._load_cfg()

        self._build_ui()
        self._apply_window_cfg()
        self._populate()
        self._build_tray()
        self._restore_position()

        self.sub = SecondaryWindow(self)
        self._sibling_window = self.sub
        self._sub_closed = not bool(self._state.get("sub_open", False))
        if not self._sub_closed:
            self.sub.show()
            QTimer.singleShot(0, self.sub._send_to_bottom)

        drag_bus.item_drag_started.connect(self._on_item_drag_started)
        drag_bus.item_drag_finished.connect(self._on_item_drag_finished)

        # 自动刷新：每秒看一次 config.yaml 是否被外部改动
        self._cfg_sig = self._config_sig()
        self._bad_sig = None
        self._healing = False
        self._last_heal = 0.0
        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(1000)
        self._watch_timer.timeout.connect(self._check_config_changed)
        self._watch_timer.start()

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._save_state)

    # ---------- 配置 / 状态 ----------

    def _load_cfg(self) -> dict:
        try:
            return load_config()
        except ConfigError as e:
            self._load_error = str(e)
            return normalize_config(default_config())

    def _apply_window_cfg(self) -> None:
        win = self.cfg["window"]
        self._opacity = float(win.get("opacity", 0.45))
        bg = QColor(str(win.get("bg") or "#5a6178"))
        self._bg = bg if bg.isValid() else QColor("#5a6178")
        self._edge_snap = bool(win.get("edge_snap", True))
        title = str(win.get("title") or "桌面工具")
        self.title_label.setText(f"◈ {title}")
        self.setWindowTitle(title)
        if self.tray is not None:
            self.tray.setToolTip(title)
        self.update()

    @staticmethod
    def _config_sig():
        """config.yaml 的签名（修改时间 + 大小），用来发现外部改动。"""
        try:
            st = config_path().stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _save_cfg(self) -> None:
        """程序自己保存配置并记下签名，避免自动刷新把自己的写入当成外部改动再重载一次。"""
        save_config(self.cfg)
        self._cfg_sig = self._config_sig()

    def _notify(self, text: str) -> None:
        """托盘气泡提示（自动刷新反馈）。"""
        if self.tray is not None:
            try:
                self.tray.showMessage("桌面工具", text, app_icon(), 1600)
            except Exception:
                pass

    def _check_config_changed(self) -> None:
        """自动刷新：config.yaml 被外部改动后约 1 秒自动重载，拖动 / 菜单 / 对话框打开时推迟。"""
        self._housekeep()  # 顺带清掉可能残留的空壳控件
        sig = self._config_sig()
        if sig is None or sig == self._cfg_sig:
            return
        if drag_bus.busy > 0 or self._drag_offset is not None or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return  # 正在拖动窗口 / 图标 / 板块，等松手再刷
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return  # 菜单或对话框开着，等关掉再刷
        try:
            new_cfg = load_config()
        except ConfigError as e:
            # 文件可能正写到一半或语法写错：保持现状，下个周期再试；同一个坏文件只提示一次
            if sig != self._bad_sig:
                self._bad_sig = sig
                self._notify(f"config.yaml 有误，未自动刷新：{str(e)[:90]}")
            return
        self._bad_sig = None
        self.cfg = new_cfg
        self._load_error = None
        self._cfg_sig = self._config_sig()
        self._apply_window_cfg()
        self._populate()
        self._reflow()
        if self.sub is not None:
            self.sub.refresh()
        self._save_state()
        self._notify("配置已自动刷新")

    def _after_change(self) -> None:
        """界面里改动了板块 / 条目：写回 config.yaml，同时刷新主窗口和副窗口。"""
        self._save_cfg()
        self._populate()
        self._reflow()
        self._save_state()
        if self.sub is not None:
            self.sub.refresh()

    def _save_state(self) -> None:
        patch = {"x": self.x(), "y": self.y(), "collapsed": bool(self._collapsed)}
        if self.sub is not None:
            patch["sub_open"] = not self._sub_closed
        update_state(patch)
        self._state = load_state()

    def reload(self) -> None:
        try:
            self.cfg = load_config()
            self._load_error = None
            self._cfg_sig = self._config_sig()
        except ConfigError as e:
            QMessageBox.warning(self, "配置有误", f"{e}\n\n已保留当前界面，请修正 config.yaml 后重试。")
            return
        self._apply_window_cfg()
        self._populate()
        self._reflow()
        if self.sub is not None:
            self.sub.refresh()
        self._save_state()

    def open_config(self) -> None:
        try:
            os.startfile(str(config_path()))
        except Exception as e:
            QMessageBox.warning(self, "打不开配置文件", str(e))

    # ---------- 界面 ----------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 12)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setContentsMargins(2, 0, 0, 0)
        bar.setSpacing(4)
        self.title_label = QLabel("◈ 桌面工具", self)
        self.title_label.setObjectName("winTitle")
        bar.addWidget(self.title_label)
        bar.addStretch(1)

        self.trash = TrashButton(self)
        self.trash.delete_requested.connect(self._on_trash_drop)
        # 平时隐藏但保留占位（不挤动搜索框），只在拖动图标时出现
        sp = self.trash.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.trash.setSizePolicy(sp)
        self.trash.setVisible(False)
        bar.addWidget(self.trash)

        self.search = QLineEdit(self)
        self.search.setObjectName("search")
        self.search.setPlaceholderText("搜索…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedSize(128, 24)
        self.search.textChanged.connect(self._on_search)
        bar.addWidget(self.search)

        self.btn_add = self._bar_button("＋", "新建板块", self._append_panel)
        self.btn_fold = self._bar_button("▸" if self._collapsed else "▾", "折叠 / 展开", self.toggle_collapse)
        self.btn_reload = self._bar_button("⟳", "重新加载配置", self.reload)
        bar.addWidget(self.btn_add)
        bar.addWidget(self.btn_fold)
        bar.addWidget(self.btn_reload)
        bar.addWidget(self._make_corner())  # 原 ✕ 位置：不可见热区，只有这里右键才有「关闭」
        root.addLayout(bar)

        self.content = QWidget(self)
        self.content.setObjectName("content")
        self.content_layout = QHBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(8)
        root.addWidget(self.content)

        self.content.setVisible(not self._collapsed)
        self.search.setVisible(not self._collapsed)

    def _bar_button(self, text: str, tip: str, slot) -> QToolButton:
        b = QToolButton(self)
        b.setObjectName("barButton")
        b.setText(text)
        b.setToolTip(tip)
        b.setFixedSize(28, 24)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(slot)
        return b

    def _on_search(self, _text: str) -> None:
        self._populate()
        self._reflow()

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    @staticmethod
    def _sweep_stray(container: QWidget, layout) -> int:
        """清扫残留：内容区里不属于当前布局的直接子控件（空壳板块）一律隐藏移除，并记一笔 ghost.log 便于追查。"""
        try:
            in_layout = set()
            for i in range(layout.count()):
                it = layout.itemAt(i)
                w = it.widget() if it is not None else None
                if w is not None:
                    in_layout.add(w)
            stray = [w for w in container.children() if isinstance(w, QWidget) and w not in in_layout]
            for w in stray:
                try:
                    cfg = getattr(w, "cfg", None)
                    name = str(cfg.get("name", "")) if isinstance(cfg, dict) else ""
                    with open(config_path().parent / "ghost.log", "a", encoding="utf-8") as fh:
                        fh.write(
                            "%s stray=%s obj=%s name=%s geom=%s hidden=%s\n"
                            % (time.strftime("%H:%M:%S"), type(w).__name__, w.objectName(), name,
                               w.geometry().getRect(), w.isHidden())
                        )
                except Exception:
                    pass
                w.hide()
                w.setParent(None)
                w.deleteLater()
            return len(stray)
        except Exception:
            return 0

    def _housekeep(self) -> int:
        """每秒巡检：清掉布局外的残留控件，并审计布局里有没有空壳板块 / 数量不符。"""
        n = self._sweep_stray(self.content, self.content_layout)
        if self.sub is not None:
            n += self._sweep_stray(self.sub.content, self.sub.content_layout)
        self._audit_layout()
        return n

    def _audit_layout(self) -> None:
        """布局审计：发现空壳板块、布局里的多余控件或板块数量与配置不符 → 记 ghost.log 并自动重建界面。"""
        if getattr(self, "_healing", False):
            return
        problems: list[str] = []

        def inspect(root: str, layout, expected):
            ws = [layout.itemAt(i).widget() for i in range(layout.count())]
            ws = [w for w in ws if w is not None]
            panels = [w for w in ws if isinstance(w, Panel)]
            if expected is not None and len(panels) != expected:
                problems.append("%s panels_in_layout=%d expected=%d" % (root, len(panels), expected))
            for w in ws:
                if isinstance(w, Panel):
                    continue
                if isinstance(w, QLabel) and w.objectName() == "placeholder":
                    continue
                text = ""
                if isinstance(w, QLabel):
                    text = str(w.text())[:40]
                problems.append(
                    "%s ODD_WIDGET %s obj=%s geom=%s text=%s"
                    % (root, type(w).__name__, w.objectName(), w.geometry().getRect(), text)
                )
            for w in panels:
                kids = [c for c in w.children() if isinstance(c, QWidget) and not c.isHidden()]
                if not kids:
                    cfg = getattr(w, "cfg", None) or {}
                    problems.append(
                        "%s EMPTY_SHELL cfg=%s obj=%s geom=%s"
                        % (root, cfg.get("name", "?"), w.objectName(), w.geometry().getRect())
                    )
            return [str((getattr(w, "cfg", None) or {}).get("name", "?")) for w in panels]

        q = self.search.text().strip().lower()
        main_names = inspect("main", self.content_layout, None if q else len(self._root_list("main")))
        sub_names = None
        if self.sub is not None:
            sub_names = inspect("secondary", self.sub.content_layout, len(self._root_list("secondary")))
        if not problems:
            return
        try:
            with open(config_path().parent / "ghost.log", "a", encoding="utf-8") as fh:
                fh.write(
                    "%s AUDIT %s | main_layout=%s sub_layout=%s\n"
                    % (time.strftime("%H:%M:%S"), "; ".join(problems), main_names, sub_names)
                )
        except Exception:
            pass
        now = time.time()
        if now - getattr(self, "_last_heal", 0.0) < 2.0:
            return
        if (
            drag_bus.busy > 0
            or self._drag_offset is not None
            or QApplication.mouseButtons() != Qt.MouseButton.NoButton
            or QApplication.activePopupWidget() is not None
            or QApplication.activeModalWidget() is not None
        ):
            return  # 操作中先不重建
        self._last_heal = now
        self._healing = True
        try:
            self._populate()
            self._reflow()
            if self.sub is not None:
                self.sub.refresh()
        finally:
            self._healing = False

    def _populate(self) -> None:
        self._clear_layout(self.content_layout)
        clear_selection()
        q = self.search.text().strip().lower()
        panels = self._root_list("main")
        shown = 0
        for p_idx, p in enumerate(panels):
            w = self._make_panel(p, [p_idx], 1, q)
            if w is None:
                continue
            self.content_layout.addWidget(w, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            shown += 1
        if shown == 0:
            text = "没有匹配的条目" if q else "点击顶栏 ＋ 或右键空白处 新建板块"
            lbl = QLabel(text, self.content)
            lbl.setObjectName("placeholder")
            lbl.setFixedSize(260, 56)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.content_layout.addWidget(lbl)
        self._sweep_stray(self.content, self.content_layout)

    def _make_panel(self, cfg: dict, address: list, depth: int, q: str | None, root: str = "main", container=None) -> Panel | None:
        if container is None:
            container = self.content
        items = cfg.get("items") or []
        children_cfg = cfg.get("children") or []
        name_l = str(cfg.get("name", "")).lower()

        if not q or q in name_l:
            visible = list(range(len(items)))
            sub_q = None
            name_matched = True
        else:
            visible = [
                i
                for i, it in enumerate(items)
                if q in str(it.get("name", "")).lower() or q in str(it.get("path", "")).lower()
            ]
            sub_q = q
            name_matched = False

        child_widgets: list[Panel] = []
        for ci, child in enumerate(children_cfg):
            cw = self._make_panel(child, address + [ci], depth + 1, sub_q, root=root, container=container)
            if cw is not None:
                child_widgets.append(cw)
        if q and not name_matched and not visible and not child_widgets:
            return None

        panel = Panel(
            cfg,
            address,
            depth,
            visible,
            len(items),
            bool(q),
            child_widgets,
            editable=True,
            source="panel",
            root=root,
            parent=container if depth == 1 else None,
            placeholder_empty="空 · 拖入图标或右键新建" if depth == 1 else "空 · 拖入图标",
        )
        panel.item_activated.connect(self._on_item)
        panel.item_dropped.connect(self._on_item_drop)
        panel.items_added.connect(self._on_items_added)
        panel.group_dropped.connect(self._on_group_drop)
        panel.item_action_requested.connect(self._on_item_action)
        panel.rename_requested.connect(lambda addr, name, r=root: self._on_rename(r, addr, name))
        panel.color_changed.connect(lambda addr, color, r=root: self._on_recolor(r, addr, color))
        panel.add_sibling_requested.connect(lambda addr, r=root: self._on_add_sibling(r, addr))
        panel.add_child_requested.connect(lambda addr, r=root: self._on_add_child(r, addr))
        panel.delete_requested.connect(lambda addr, r=root: self._on_delete_panel(r, addr))
        panel.height_changed.connect(lambda addr, h, r=root: self._on_height(r, addr, h))
        panel.columns_changed.connect(lambda addr, n, r=root: self._on_columns(r, addr, n))
        panel.rows_changed.connect(lambda addr, n, r=root: self._on_rows(r, addr, n))
        return panel

    def _on_item(self, item: dict) -> None:
        err = launch(item)
        if err:
            QMessageBox.warning(self, "启动失败", f"{item.get('name', '')}\n{err}")

    # ---------- 板块树（主窗口 / 副窗口两个根） ----------

    def _root_list(self, root: str) -> list:
        if root == "secondary":
            return self.cfg.setdefault("secondary", {}).setdefault("panels", [])
        return self.cfg.setdefault("panels", [])

    def _panel_at(self, root: str, addr) -> dict | None:
        if not isinstance(addr, list):
            return None
        lst = self._root_list(root)
        node = None
        for i in addr:
            if not isinstance(lst, list) or not (0 <= i < len(lst)):
                return None
            node = lst[i]
            lst = (node.get("children") or []) if isinstance(node, dict) else []
        return node

    def _list_of(self, root: str, addr) -> tuple[list | None, int]:
        if not isinstance(addr, list) or not addr:
            return None, -1
        lst = self._root_list(root)
        for i in addr[:-1]:
            if not (0 <= i < len(lst)):
                return None, -1
            lst = lst[i].get("children") or []
        i = addr[-1]
        if not (0 <= i < len(lst)):
            return None, -1
        return lst, i

    def _find_list_containing(self, obj) -> list | None:
        def rec(lst):
            if not isinstance(lst, list):
                return None
            for x in lst:
                if x is obj:
                    return lst
            for x in lst:
                if isinstance(x, dict):
                    r = rec(x.get("children"))
                    if r is not None:
                        return r
            return None

        for root in ROOTS:
            found = rec(self._root_list(root))
            if found is not None:
                return found
        return None

    def _subtree_nodes(self, node) -> int:
        n = 1
        for c in node.get("children") or []:
            n += self._subtree_nodes(c)
        return n

    def _new_panel(self, small: bool = False) -> dict:
        total = sum(self._subtree_nodes(p) for p in self._root_list("main")) + sum(
            self._subtree_nodes(p) for p in self._root_list("secondary")
        )
        return {
            "name": "新小板块" if small else "新板块",
            "color": PALETTE[total % len(PALETTE)],
            "icon": "📁",
            "columns": 2 if small else 3,
            "items": [],
        }

    def _on_rename(self, root: str, addr, name: str) -> None:
        node = self._panel_at(root, addr)
        if node is not None and str(name).strip():
            node["name"] = str(name).strip()
            self._after_change()

    def _on_recolor(self, root: str, addr, color: str) -> None:
        node = self._panel_at(root, addr)
        if node is not None and color:
            node["color"] = color
            self._after_change()

    def _on_add_sibling(self, root: str, addr) -> None:
        lst, i = self._list_of(root, addr)
        if lst is None:
            return
        lst.insert(i + 1, self._new_panel(small=len(addr) >= 2))
        self._after_change()

    def _on_add_child(self, root: str, addr) -> None:
        node = self._panel_at(root, addr)
        if node is None:
            return
        node.setdefault("children", []).append(self._new_panel(small=True))
        self._after_change()

    def _on_delete_panel(self, root: str, addr) -> None:
        lst, i = self._list_of(root, addr)
        if lst is None:
            return
        lst.pop(i)
        self._after_change()

    def _on_height(self, root: str, addr, h: int) -> None:
        node = self._panel_at(root, addr)
        if node is None or not isinstance(addr, list) or len(addr) > 2:
            return
        if isinstance(h, int) and h >= 120:
            node["height"] = min(h, 3000)
            node.pop("rows", None)  # 像素高度与行数互斥
        else:
            node.pop("height", None)
        self._after_change()

    def _on_columns(self, root: str, addr, n: int) -> None:
        node = self._panel_at(root, addr)
        if node is None or not isinstance(addr, list) or len(addr) > 2:
            return
        node["columns"] = max(1, min(8, int(n)))
        self._after_change()

    def _on_rows(self, root: str, addr, n: int) -> None:
        node = self._panel_at(root, addr)
        if node is None or not isinstance(addr, list) or len(addr) != 2:
            return
        if isinstance(n, int) and n >= 1:
            node["rows"] = max(1, min(12, n))
            node.pop("height", None)  # 行数与像素高度互斥
        else:
            node.pop("rows", None)
        self._after_change()

    # ---------- 图标右键菜单 / 回收站 ----------

    def _on_item_action(self, action: str, payload) -> None:
        """图标右键菜单：打开 / 重命名 / 启动参数 / 管理员 / 打开所在位置 / 删除。"""
        if not isinstance(payload, dict):
            return
        root = payload.get("root") or "main"
        si = int(payload.get("item", -1))
        node = self._panel_at(root, payload.get("addr"))
        if node is None:
            return
        items = node.get("items") or []
        if not (0 <= si < len(items)):
            return
        item = items[si]
        if action == "delete":
            items.pop(si)
            self._after_change()
            return
        if action == "rename":
            v = str(payload.get("value") or "").strip()
            if v:
                item["name"] = v
                self._after_change()
            return
        if action == "args":
            v = str(payload.get("value") or "").strip()
            if v:
                item["args"] = v
            else:
                item.pop("args", None)
            self._after_change()
            return
        if action == "admin":
            if payload.get("value"):
                item["admin"] = True
            else:
                item.pop("admin", None)
            self._after_change()
            return
        if action == "reveal":
            err = reveal_in_explorer(str(item.get("path") or ""))
            if err:
                QMessageBox.warning(self, "打不开所在位置", err)
            return

    def _on_item_drag_started(self) -> None:
        self.trash.setVisible(True)

    def _on_item_drag_finished(self) -> None:
        self.trash.setVisible(False)

    def _on_trash_drop(self, payload) -> None:
        """拖到红色回收站：从所在板块删除该图标。"""
        if not isinstance(payload, dict):
            return
        root = payload.get("root") or "main"
        si = int(payload.get("item", -1))
        node = self._panel_at(root, payload.get("addr"))
        if node is None:
            return
        items = node.get("items") or []
        if not (0 <= si < len(items)):
            return
        items.pop(si)
        self._after_change()

    # ---------- 一键清空 ----------

    def _count_all_items(self) -> int:
        def cnt(lst) -> int:
            total = 0
            for p in lst:
                total += len(p.get("items") or [])
                total += cnt(p.get("children") or [])
            return total

        return cnt(self._root_list("main")) + cnt(self._root_list("secondary"))

    def _on_clear_all(self) -> None:
        """清空主/副窗口所有板块、子板块里的图标（保留板块结构），清空前备份配置。"""
        n = self._count_all_items()
        if n == 0:
            QMessageBox.information(self, "清空所有图标", "当前没有图标可清空。")
            return
        r = QMessageBox.question(
            self,
            "清空所有图标",
            f"将清空主窗口和副窗口所有板块里的 {n} 个图标（板块、小板块结构保留）。\n清空前会自动备份到 config.backup.yaml，确定吗？",
        )
        if r != QMessageBox.StandardButton.Yes:
            return
        backup_config()

        def clear(lst) -> None:
            for p in lst:
                p["items"] = []
                clear(p.get("children") or [])

        clear(self._root_list("main"))
        clear(self._root_list("secondary"))
        self._after_change()

    # ---------- 新建板块 ----------

    def _append_panel(self) -> None:
        """在最后追加一个板块；搜索框有内容时先清空，保证新板块可见。"""
        self._add_panel_after(len(self._root_list("main")) - 1)

    def _add_panel_after(self, pi: int) -> None:
        if self.search.text():
            self.search.clear()  # 会触发 _populate
        panels = self._root_list("main")
        idx = max(0, min(pi + 1, len(panels)))
        panels.insert(idx, self._new_panel())
        self._after_change()

    # ---------- 图标 / 小板块 / 板块拖放（含跨窗口） ----------

    def _on_item_drop(self, payload, dst_root: str, dst_addr, dst_idx: int) -> None:
        if not isinstance(payload, dict):
            return
        dst = self._panel_at(dst_root, dst_addr)
        if dst is None:
            return
        src_root = payload.get("root") or "main"
        src_panel = self._panel_at(src_root, payload.get("addr"))
        si = int(payload.get("item", -1))
        if src_panel is None:
            return
        s_items = src_panel.get("items") or []
        if not (0 <= si < len(s_items)):
            return
        d_items = dst.setdefault("items", [])
        item = s_items.pop(si)
        if src_panel is dst and dst_idx > si:
            dst_idx -= 1
        dst_idx = max(0, min(dst_idx, len(d_items)))
        d_items.insert(dst_idx, item)
        self._after_change()

    def _on_items_added(self, dst_root: str, dst_addr, new_items: list, dst_idx: int) -> None:
        dst = self._panel_at(dst_root, dst_addr)
        if dst is None or not new_items:
            return
        d_items = dst.setdefault("items", [])
        idx = max(0, min(dst_idx, len(d_items)))
        for off, it in enumerate(new_items):
            d_items.insert(idx + off, it)
        self._after_change()

    def _on_group_drop(self, payload, target_addr, before: bool) -> None:
        if not isinstance(payload, dict):
            return
        src_root = payload.get("root") or "main"
        dst_root = payload.get("dst_root") or "main"
        src_addr = payload.get("addr")
        if not isinstance(src_addr, list) or not isinstance(target_addr, list):
            return
        if not src_addr or not target_addr:
            return
        if len(src_addr) == 1:
            if len(target_addr) != 1:  # 1 级板块只在 1 级板块之间拖动（可跨窗口）
                return
        elif len(target_addr) < 2:  # 小板块只在 2 级及以下之间调整
            return
        if src_root == dst_root and len(target_addr) >= len(src_addr) and target_addr[: len(src_addr)] == src_addr:
            return  # 自己或自己的下级
        node = self._panel_at(src_root, src_addr)
        target = self._panel_at(dst_root, target_addr)
        if node is None or target is None or node is target:
            return
        src_list = self._find_list_containing(node)
        if src_list is None:
            return
        si = next(i for i, x in enumerate(src_list) if x is node)
        src_list.pop(si)
        dst_list = self._find_list_containing(target)
        if dst_list is None:
            src_list.insert(si, node)
            return
        ti = next(i for i, x in enumerate(dst_list) if x is target)
        dst_list.insert(ti if before else ti + 1, node)
        self._after_change()

    def _append_panel_to_root(self, payload, root: str) -> None:
        """窗口空白处松手：把 1 级板块追加到该窗口板块列表末尾（可跨窗口）。"""
        if not isinstance(payload, dict):
            return
        src_root = payload.get("root") or "main"
        src_addr = payload.get("addr")
        if not isinstance(src_addr, list) or len(src_addr) != 1:
            return  # 只接 1 级板块
        node = self._panel_at(src_root, src_addr)
        if node is None:
            return
        src_list = self._find_list_containing(node)
        if src_list is None:
            return
        si = next(i for i, x in enumerate(src_list) if x is node)
        src_list.pop(si)
        self._root_list(root).append(node)
        self._after_change()

    def _secondary_fallback_panel(self) -> dict:
        """图标拖到副窗口空白处时落在哪个板块：有板块就放第一个，没有就建一个「常用」板块。"""
        lst = self._root_list("secondary")
        if lst:
            return lst[0]
        p = {"name": "常用", "color": "#38bdf8", "icon": "📌", "columns": 2, "items": []}
        lst.append(p)
        return p

    def _drop_item_to_secondary_blank(self, payload) -> None:
        if not isinstance(payload, dict):
            return
        src_root = payload.get("root") or "main"
        src_panel = self._panel_at(src_root, payload.get("addr"))
        si = int(payload.get("item", -1))
        if src_panel is None:
            return
        s_items = src_panel.get("items") or []
        if not (0 <= si < len(s_items)):
            return
        item = s_items.pop(si)
        self._secondary_fallback_panel().setdefault("items", []).append(item)
        self._after_change()

    def _add_items_to_secondary_blank(self, new_items: list) -> None:
        if not new_items:
            return
        self._secondary_fallback_panel().setdefault("items", []).extend(new_items)
        self._after_change()

    def dropEvent(self, event):
        """主窗口空白处松手：接收从副窗口拖回来的 1 级板块，追加到主窗口末尾。"""
        md = event.mimeData()
        if md.hasFormat(GROUP_MIME):
            try:
                payload = json.loads(bytes(md.data(GROUP_MIME)).decode("utf-8"))
            except Exception:
                event.ignore()
                return
            self._append_panel_to_root(payload, "main")
            event.acceptProposedAction()
            return
        event.ignore()

    # ---------- 位置 ----------

    def _restore_position(self) -> None:
        self.adjustSize()
        sx, sy = self._state.get("x"), self._state.get("y")
        area = self._screen_for(sx if isinstance(sx, int) else 0, sy if isinstance(sy, int) else 0)
        if not isinstance(sx, int) or not isinstance(sy, int):
            x = area.right() - self.width() - 24
            y = area.top() + 60
        else:
            x, y = sx, sy
        x, y = self._clamp(x, y, area)
        self.move(x, y)

    def _after_move(self) -> None:
        self._save_state()

    # ---------- 显隐 / 关闭 / 唤出 ----------

    def toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self.content.setVisible(not self._collapsed)
        self.search.setVisible(not self._collapsed)
        self.btn_fold.setText("▸" if self._collapsed else "▾")
        self._reflow()
        self._save_state()

    def summon_main(self) -> None:
        """副窗口调用：唤出主窗口。"""
        self._main_closed = False
        self.show()
        QTimer.singleShot(0, self._send_to_bottom)
        self._save_state()

    def summon_sub(self) -> None:
        """主窗口调用：唤出副窗口。"""
        if self.sub is None:
            return
        self._sub_closed = False
        self.sub.show()
        self.sub.raise_()
        QTimer.singleShot(0, self.sub._send_to_bottom)
        self._save_state()

    def close_main(self) -> None:
        """主窗口热区右键「关闭」：只关闭主窗口。"""
        self._main_closed = True
        self.hide()
        self._save_state()
        self._maybe_quit()

    def close_sub(self) -> None:
        """副窗口热区右键「关闭」：只关闭副窗口。"""
        self._sub_closed = True
        if self.sub is not None:
            self.sub.hide()
        self._save_state()
        self._maybe_quit()

    def _maybe_quit(self) -> None:
        if self._main_closed and self._sub_closed:
            self.quit_app()

    def quit_app(self) -> None:
        self._save_state()
        if self.tray is not None:
            self.tray.hide()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def toggle_visible(self) -> None:
        """托盘「显示 / 隐藏」：主窗口显隐；跟随开启时副窗口一起显隐。"""
        follow = bool((self.cfg.get("secondary") or {}).get("follow_main", True))
        sub = self.sub
        if self.isVisible():
            self.hide()
            if sub is not None and follow and sub.isVisible():
                sub.hide()
        else:
            self._main_closed = False
            self.show()
            QTimer.singleShot(0, self._send_to_bottom)
            if sub is not None and follow and not self._sub_closed:
                sub.show()
                QTimer.singleShot(0, sub._send_to_bottom)
            self._save_state()

    def _set_autostart(self, checked: bool) -> None:
        try:
            autostart.set_enabled(bool(checked))
        except Exception as e:
            QMessageBox.warning(self, "设置开机自启失败", str(e))

    def _set_opacity(self, value: float) -> None:
        """右上角菜单里调窗口透明度：即时生效并写入 config.yaml。"""
        self.cfg.setdefault("window", {})["opacity"] = max(0.2, min(1.0, float(value)))
        self._save_cfg()
        self._apply_window_cfg()
        if self.sub is not None:
            self.sub._apply_cfg()

    # ---------- 事件 ----------

    def _build_context_menu(self, in_corner: bool) -> QMenu:
        """普通右键只有日常轻操作；右上角热区右键才是全局 / 危险操作。"""
        menu = QMenu(self)
        menu.addAction("新建板块").triggered.connect(self._append_panel)
        menu.addAction("展开面板" if self._collapsed else "折叠面板").triggered.connect(self.toggle_collapse)
        if in_corner:
            menu.addSeparator()
            menu.addAction("唤出副窗口").triggered.connect(self.summon_sub)
            menu.addSeparator()
            menu.addAction("重新加载配置").triggered.connect(self.reload)
            menu.addAction("打开配置文件").triggered.connect(self.open_config)
            act = menu.addAction("开机自启")
            act.setCheckable(True)
            act.setChecked(autostart.is_enabled())
            act.toggled.connect(self._set_autostart)
            sub_op = menu.addMenu("窗口透明度")
            cur_op = float(self.cfg["window"].get("opacity", 0.45))
            for pct in (30, 45, 60, 75, 90):
                a = sub_op.addAction(f"{pct}%")
                a.setCheckable(True)
                a.setChecked(abs(cur_op * 100 - pct) < 2)
                a.triggered.connect(lambda _=False, v=pct / 100.0: self._set_opacity(v))
            menu.addSeparator()
            menu.addAction("清空所有图标…").triggered.connect(self._on_clear_all)
            menu.addSeparator()
            menu.addAction("关闭").triggered.connect(self.close_main)
        return menu

    def contextMenuEvent(self, event) -> None:
        menu = self._build_context_menu(self._in_corner(event.pos()))
        menu.exec(event.globalPos())
        event.accept()

    def _on_first_shown(self) -> None:
        if self._load_error:
            QTimer.singleShot(200, self._show_load_error)

    def _show_load_error(self) -> None:
        QMessageBox.warning(
            self,
            "config.yaml 有误",
            f"{self._load_error}\n\n已临时使用默认配置。修正后右键悬浮窗 → 重新加载配置。",
        )

    def closeEvent(self, event) -> None:
        self._save_state()
        if self.tray is not None:
            # Alt+F4 之类只是临时隐藏，不算「关闭」，真正关闭走热区右键 → 关闭
            event.ignore()
            self.hide()
        else:
            event.accept()

    # ---------- 托盘 ----------

    def _build_tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip(str(self.cfg["window"].get("title") or "桌面工具"))
        menu = QMenu(self)
        menu.addAction("显示 / 隐藏").triggered.connect(self.toggle_visible)
        menu.addSeparator()
        menu.addAction("重新加载配置").triggered.connect(self.reload)
        menu.addAction("打开配置文件").triggered.connect(self.open_config)
        menu.addSeparator()
        self._tray_auto = menu.addAction("开机自启")
        self._tray_auto.setCheckable(True)
        self._tray_auto.setChecked(autostart.is_enabled())
        self._tray_auto.toggled.connect(self._set_autostart)
        menu.aboutToShow.connect(self._sync_tray_menu)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray = tray
        self._tray_menu = menu

    def _sync_tray_menu(self) -> None:
        if self._tray_auto is not None:
            self._tray_auto.blockSignals(True)
            self._tray_auto.setChecked(autostart.is_enabled())
            self._tray_auto.blockSignals(False)

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.toggle_visible()


class SecondaryWindow(FloatingBase):
    """副窗口：竖向排列的板块容器，板块结构与主窗口相同（可嵌套小板块），两窗口板块/图标可互相拖动。"""

    def __init__(self, main: FloatingWindow):
        super().__init__("副窗口")
        self.main = main
        self._sibling_window = main
        self._build_ui()
        self._apply_cfg()
        self._populate()
        self._restore_position()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 12)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setContentsMargins(2, 0, 0, 0)
        bar.setSpacing(4)
        self.title_label = QLabel("◈ 副窗口", self)
        self.title_label.setObjectName("winTitle")
        bar.addWidget(self.title_label)
        bar.addStretch(1)
        bar.addWidget(self._make_corner())
        root.addLayout(bar)

        self.content = QWidget(self)
        self.content.setObjectName("content")
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(8)
        root.addWidget(self.content)

    def _apply_cfg(self) -> None:
        sec = self.main.cfg.get("secondary") or {}
        title = str(sec.get("title") or "副窗口")
        self.title_label.setText(f"◈ {title}")
        self.setWindowTitle(title)
        win = self.main.cfg.get("window") or {}
        self._opacity = float(win.get("opacity", 0.45))
        bg = QColor(str(win.get("bg") or "#5a6178"))
        self._bg = bg if bg.isValid() else QColor("#5a6178")
        self._edge_snap = bool(win.get("edge_snap", True))
        self.update()

    def _populate(self) -> None:
        self.main._clear_layout(self.content_layout)
        clear_selection()
        panels = self.main._root_list("secondary")
        if not panels:
            lbl = QLabel("空 · 把图标或主窗口的板块拖到这里", self.content)
            lbl.setObjectName("placeholder")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedSize(200, 56)
            self.content_layout.addWidget(lbl, 0, Qt.AlignmentFlag.AlignLeft)
            self.content_layout.addStretch(1)
            self.main._sweep_stray(self.content, self.content_layout)
            return
        for i, p in enumerate(panels):
            w = self.main._make_panel(p, [i], 1, None, root="secondary", container=self.content)
            if w is not None:
                self.content_layout.addWidget(w, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.content_layout.addStretch(1)
        self.main._sweep_stray(self.content, self.content_layout)

    def refresh(self) -> None:
        self._apply_cfg()
        self._populate()
        self._reflow()

    def dropEvent(self, event):
        """副窗口空白处松手：1 级板块追加到副窗口末尾；图标/文件落到第一个板块（没有则新建「常用」板块）。"""
        md = event.mimeData()
        if md.hasFormat(GROUP_MIME):
            try:
                payload = json.loads(bytes(md.data(GROUP_MIME)).decode("utf-8"))
            except Exception:
                event.ignore()
                return
            self.main._append_panel_to_root(payload, "secondary")
            event.acceptProposedAction()
            return
        if md.hasFormat(ITEM_MIME):
            try:
                payload = json.loads(bytes(md.data(ITEM_MIME)).decode("utf-8"))
            except Exception:
                event.ignore()
                return
            self.main._drop_item_to_secondary_blank(payload)
            event.acceptProposedAction()
            return
        if md.hasUrls():
            new_items: list[dict] = []
            for u in md.urls():
                if not u.isLocalFile():
                    continue
                p = u.toLocalFile()
                if p:
                    new_items.append(item_from_path(p))
            if new_items:
                self.main._add_items_to_secondary_blank(new_items)
                event.acceptProposedAction()
                return
        event.ignore()

    def _toggle_follow(self, on: bool) -> None:
        self.main.cfg.setdefault("secondary", {})["follow_main"] = bool(on)
        self.main._save_cfg()

    def _restore_position(self) -> None:
        self.adjustSize()
        st = load_state()
        sx, sy = st.get("sub_x"), st.get("sub_y")
        if isinstance(sx, int) and isinstance(sy, int):
            area = self._screen_for(sx, sy)
            x, y = self._clamp(sx, sy, area)
        else:
            area = self._screen_for(self.main.x(), self.main.y())
            x, y = self.main.x() - self.width() - 16, self.main.y()
            x, y = self._clamp(x, y, area)
        self.move(x, y)

    def _after_move(self) -> None:
        update_state({"sub_x": self.x(), "sub_y": self.y()})

    def _build_context_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction("唤出主窗口").triggered.connect(self.main.summon_main)
        act = menu.addAction("跟随主窗口显隐")
        act.setCheckable(True)
        act.setChecked(bool((self.main.cfg.get("secondary") or {}).get("follow_main", True)))
        act.toggled.connect(self._toggle_follow)
        menu.addSeparator()
        menu.addAction("重新加载配置").triggered.connect(self.main.reload)
        menu.addAction("打开配置文件").triggered.connect(self.main.open_config)
        menu.addSeparator()
        menu.addAction("关闭").triggered.connect(self.main.close_sub)
        return menu

    def contextMenuEvent(self, event) -> None:
        # 副窗口只有右上角热区右键才有菜单（含关闭）；其他地方右键不弹任何东西
        if not self._in_corner(event.pos()):
            event.accept()
            return
        menu = self._build_context_menu()
        menu.exec(event.globalPos())
        event.accept()

    def closeEvent(self, event) -> None:
        if self.main.tray is not None:
            event.ignore()
            self.hide()
        else:
            event.accept()
