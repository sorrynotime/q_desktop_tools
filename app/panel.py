"""板块控件：支持任意层级嵌套（1 级板块里并排一行 2 级小板块，2 级里可再嵌 3 级…）。

- 右键菜单：重命名 / 换色 / 新建同级 / 新建下级 / 设置列数 / 设置行数（2 级）/ 设置高度（1、2 级）/ 删除
- 高度：1、2 级可设像素高度；2 级还可设「几行几列」，超出部分板块内竖向滚动
- 2 级及以下不显示标题栏，省空间；副窗口里的板块也不显示标题栏
- 拖拽：图标跨板块/跨窗口移动与排序；2 级及以下小板块按住标题或面板空白处拖动，在兄弟间左右调顺序
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from PyQt6.QtCore import QMimeData, QObject, QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QDrag, QFontMetrics
from PyQt6.QtWidgets import (
    QApplication,
    QColorDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .icons import file_icon, resolve_lnk_info

ITEM_W = 64
ITEM_H = 70
ICON_PX = 30
GRID_GAP = 2
ITEM_MIME = "application/x-desktop-panel-item"
GROUP_MIME = "application/x-desktop-panel-group"
HEIGHT_PRESETS = [240, 320, 400, 480, 560]
ROWS_PRESETS = [1, 2, 3, 4, 5, 6]
COLS_PRESETS = [1, 2, 3, 4, 5, 6]
SCROLLBAR_RESERVE = 10


class _DragBus(QObject):
    """拖拽状态总线：图标拖拽开始 / 结束（控制回收站显隐），busy 记录当前是否有任何拖拽进行中。"""

    item_drag_started = pyqtSignal()
    item_drag_finished = pyqtSignal()
    busy = 0


drag_bus = _DragBus()


def item_from_path(p: str) -> dict:
    """把拖入的文件变成条目；.lnk 快捷方式解析成程序本体（目标路径 + 启动参数），桌面图标删了也不影响。"""
    pp = Path(p)
    nm = pp.stem
    if nm.lower().endswith(".exe"):
        nm = nm[:-4]
    item = {"name": nm or pp.name, "path": p}
    if pp.suffix.lower() == ".lnk":
        try:
            target, _icon, _idx, args = resolve_lnk_info(p)
        except Exception:
            target, args = "", ""
        if target and os.path.exists(target):
            item["path"] = target
            if args and not item.get("args") and os.path.isfile(target):
                item["args"] = args
    return item


def _count_subtree(cfg: dict) -> tuple[int, int]:
    """返回 (子树内图标总数, 子树内小板块总数)。"""
    items = len(cfg.get("items") or [])
    subs = 0
    for c in cfg.get("children") or []:
        subs += 1
        i2, s2 = _count_subtree(c)
        items += i2
        subs += s2
    return items, subs


_selected_item: "IconItem | None" = None


def _repolish(w: "IconItem") -> None:
    try:
        w.style().unpolish(w)
        w.style().polish(w)
        w.update()
    except RuntimeError:
        pass


def select_item(w: "IconItem") -> None:
    """单选：选中一个图标（图标 + 下方名字一起蓝底高亮，和真桌面一样）。"""
    global _selected_item
    if _selected_item is w:
        return
    clear_selection()
    _selected_item = w
    try:
        w.setProperty("selected", True)
        _repolish(w)
    except RuntimeError:
        _selected_item = None


def clear_selection() -> None:
    global _selected_item
    w = _selected_item
    _selected_item = None
    if w is not None:
        try:
            w.setProperty("selected", False)
            _repolish(w)
        except RuntimeError:
            pass


class IconItem(QFrame):
    activated = pyqtSignal(dict)
    action_requested = pyqtSignal(str, dict)  # 右键菜单动作：rename / args / admin / reveal / delete

    def __init__(self, item: dict, item_index: int, payload: dict, parent=None):
        super().__init__(parent)
        self.item = item
        self.item_index = item_index
        self.payload = payload  # 拖拽时写进 mime：{"src": "panel"|"secondary", "addr": [...], "item": i}
        self._press_pos: QPoint | None = None

        self.setObjectName("item")
        self.setFixedSize(ITEM_W, ITEM_H)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        tip = f"{item.get('name', '')}\n{item.get('path', '')}"
        if item.get("admin"):
            tip += "\n（以管理员身份运行）"
        self.setToolTip(tip)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 4, 2, 2)
        lay.setSpacing(2)

        ic = QLabel(self)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setFixedHeight(ICON_PX + 2)
        ic.setPixmap(file_icon(item["path"]).pixmap(QSize(ICON_PX, ICON_PX)))
        ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(ic)

        name = str(item.get("name", ""))
        lab = QLabel(self)
        lab.setObjectName("itemName")
        lab.ensurePolished()
        lab.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        lab.setFixedWidth(ITEM_W - 4)
        fm = QFontMetrics(lab.font())
        lab.setText(fm.elidedText(name, Qt.TextElideMode.ElideRight, ITEM_W - 6))
        lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(lab)

    # ---- 点击 / 拖拽 ----

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            select_item(self)  # 单击先选中
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            moved = event.globalPosition().toPoint() - self._press_pos
            if moved.manhattanLength() >= QApplication.startDragDistance():
                self._start_drag()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        # 和真桌面一样：双击才打开
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = None
            self.activated.emit(self.item)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    # ---- 右键菜单 ----

    def contextMenuEvent(self, event):
        menu = self.build_menu()
        menu.exec(event.globalPos())
        event.accept()

    def build_menu(self) -> QMenu:
        item = self.item
        menu = QMenu(self.window())
        menu.addAction("打开").triggered.connect(lambda: self.activated.emit(self.item))
        menu.addAction("重命名…").triggered.connect(self._ask_rename)
        menu.addAction("设置启动参数…").triggered.connect(self._ask_args)
        act_admin = menu.addAction("以管理员身份运行")
        act_admin.setCheckable(True)
        act_admin.setChecked(bool(item.get("admin")))
        act_admin.toggled.connect(
            lambda on: self.action_requested.emit("admin", dict(self.payload, value=bool(on)))
        )
        menu.addAction("打开所在位置").triggered.connect(
            lambda: self.action_requested.emit("reveal", dict(self.payload))
        )
        menu.addSeparator()
        menu.addAction("删除").triggered.connect(lambda: self.action_requested.emit("delete", dict(self.payload)))
        return menu

    def _ask_rename(self):
        text, ok = QInputDialog.getText(
            self.window(), "重命名图标", "显示名称：", text=str(self.item.get("name") or "")
        )
        if ok and text.strip():
            self.action_requested.emit("rename", dict(self.payload, value=text.strip()))

    def _ask_args(self):
        text, ok = QInputDialog.getText(
            self.window(), "设置启动参数", "命令行参数（留空 = 无）：", text=str(self.item.get("args") or "")
        )
        if ok:
            self.action_requested.emit("args", dict(self.payload, value=text.strip()))

    def _start_drag(self):
        self._press_pos = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(ITEM_MIME, json.dumps(self.payload).encode("utf-8"))
        drag.setMimeData(mime)
        pm = file_icon(self.item["path"]).pixmap(QSize(40, 40))
        if not pm.isNull():
            drag.setPixmap(pm)
            drag.setHotSpot(QPoint(20, 20))
        drag_bus.busy += 1
        drag_bus.item_drag_started.emit()
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            drag_bus.item_drag_finished.emit()
            drag_bus.busy -= 1
        self._press_pos = None


class HeaderBar(QWidget):
    """板块标题栏；小板块（2 级）把整栏作为拖动把手，用来左右调顺序。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panelHeader")
        self._press: QPoint | None = None
        self.drag_payload: dict | None = None

    def mousePressEvent(self, event):
        if self.drag_payload is not None and event.button() == Qt.MouseButton.LeftButton:
            self._press = event.globalPosition().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self.drag_payload is not None
            and self._press is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.globalPosition().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance()
        ):
            self._start_drag()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)

    def _start_drag(self):
        self._press = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(GROUP_MIME, json.dumps(self.drag_payload).encode("utf-8"))
        drag.setMimeData(mime)
        pm = self.grab()
        if not pm.isNull():
            drag.setPixmap(pm)
            drag.setHotSpot(QPoint(pm.width() // 2, 10))
        drag_bus.busy += 1
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            drag_bus.busy -= 1
        self._press = None


class Panel(QFrame):
    item_activated = pyqtSignal(dict)
    item_action_requested = pyqtSignal(str, object)  # 图标右键菜单动作（向上转发）
    rename_requested = pyqtSignal(object, str)
    color_changed = pyqtSignal(object, str)
    add_sibling_requested = pyqtSignal(object)
    add_child_requested = pyqtSignal(object)
    delete_requested = pyqtSignal(object)
    height_changed = pyqtSignal(object, int)
    columns_changed = pyqtSignal(object, int)
    rows_changed = pyqtSignal(object, int)
    item_dropped = pyqtSignal(object, str, object, int)  # payload, dst_source, dst_addr, insert_idx
    items_added = pyqtSignal(str, object, list, int)  # root, dst_addr, [item...], insert_idx
    group_dropped = pyqtSignal(object, object, bool)  # payload, target_addr, before

    def __init__(
        self,
        cfg: dict,
        address: list | None,
        depth: int,
        visible: list[int],
        total: int,
        filtering: bool,
        child_widgets: list["Panel"] | None = None,
        editable: bool = True,
        source: str = "panel",
        root: str = "main",
        parent=None,
        placeholder_empty: str = "空 · 拖入图标或右键新建",
        placeholder_nomatch: str = "无匹配",
        show_header: bool = True,
    ):
        super().__init__(parent)
        self.setObjectName("panel" if depth == 1 else ("subpanel" if depth == 2 else "subpanel3"))
        self.setAcceptDrops(True)
        self.cfg = cfg
        self.address = address
        self.depth = depth
        self.editable = editable
        self.source = source
        self.root = root  # 所属窗口："main" | "secondary"
        self._item_widgets: list[IconItem] = []
        self._press: QPoint | None = None
        # 整块空白处可拖：2 级及以下小板块；标题栏可拖：1 级板块也支持（只按标题栏拖，面板内部空白仍归窗口拖动）
        self._drag_ready = bool(editable and depth >= 2 and address is not None and source == "panel")
        self._header_draggable = bool(editable and address is not None and source == "panel")
        child_widgets = child_widgets or []

        # 2 级及以下不显示标题（省空间）；副窗口里的板块也不显示标题
        self._show_header = bool(show_header and depth <= 1)
        if self._drag_ready:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

        color = QColor(str(cfg.get("color") or ""))
        if not color.isValid():
            color = QColor("#8b5cf6")

        lay = QVBoxLayout(self)
        if not self._show_header:
            lay.setContentsMargins(6, 6, 6, 6) if depth >= 3 else lay.setContentsMargins(8, 8, 8, 8)
            lay.setSpacing(4)
        elif depth == 1:
            lay.setContentsMargins(10, 8, 10, 12)
            lay.setSpacing(6)
        else:
            lay.setContentsMargins(8, 6, 8, 8)
            lay.setSpacing(4)

        # ---------- 标题栏（仅 1、2 级） ----------
        header: HeaderBar | None = None
        if self._show_header:
            header = HeaderBar(self)
            if self._header_draggable:
                header.drag_payload = {"root": self.root, "addr": list(address)}
                header.setCursor(Qt.CursorShape.OpenHandCursor)
            head = QHBoxLayout(header)
            head.setContentsMargins(0, 0, 0, 0)
            head.setSpacing(6)
            icon_lab = QLabel(str(cfg.get("icon") or "●"), header)
            icon_lab.setObjectName("panelIcon" if depth == 1 else "subIcon")
            title = QLabel(str(cfg.get("name") or "未命名"), header)
            title.setObjectName("panelTitle" if depth == 1 else "subTitle")
            title.setStyleSheet(f"color: {color.name()};")
            if editable:
                title.setToolTip("右键：重命名 / 换色 / 新建 / 行列与高度 / 删除；按住可拖动排序")
            count_text = f"{len(visible)}/{total}" if filtering else str(total)
            count = QLabel(count_text, header)
            count.setObjectName("muted")
            head.addWidget(icon_lab)
            head.addWidget(title)
            head.addStretch(1)
            head.addWidget(count)
            lay.addWidget(header)

        # ---------- 内容区：图标网格 + 下级小板块一行 ----------
        body = QWidget(self)
        body.setObjectName("panelBody")
        body.setAutoFillBackground(False)
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)

        items = cfg.get("items") or []
        cols = int(cfg.get("columns") or 3)
        grid_w = ITEM_W * cols + GRID_GAP * (cols - 1)

        if visible:
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(GRID_GAP)
            grid.setVerticalSpacing(GRID_GAP)
            for pos_i, item_idx in enumerate(visible):
                payload = {"src": source, "root": root, "addr": list(address) if address is not None else None, "item": item_idx}
                w = IconItem(items[item_idx], item_idx, payload, body)
                w.activated.connect(self.item_activated)
                w.action_requested.connect(self.item_action_requested)
                grid.addWidget(w, pos_i // cols, pos_i % cols, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                self._item_widgets.append(w)
            bl.addLayout(grid)
        elif not child_widgets:
            text = placeholder_nomatch if (filtering and total > 0) else placeholder_empty
            ph = QLabel(text, body)
            ph.setObjectName("placeholder")
            ph.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ph.setFixedSize(max(grid_w, 96), 40)
            bl.addWidget(ph)

        if child_widgets:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            for cw in child_widgets:
                cw.setParent(body)
                row.addWidget(cw, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            row.addStretch(1)
            bl.addLayout(row)

        # ---------- 固定高度：1、2 级可设像素高度；2 级可设行数×列数 ----------
        fixed_h = self._fixed_height(cfg, depth, editable, header, lay)
        if fixed_h is not None:
            body.adjustSize()
            bw, bh = body.sizeHint().width(), body.sizeHint().height()

            header_h = header.sizeHint().height() if header is not None else 0
            m = lay.contentsMargins()
            gap = lay.spacing() if header is not None else 0
            avail = fixed_h - m.top() - m.bottom() - header_h - gap

            body.setFixedSize(bw, bh)
            scroll = QScrollArea(self)
            scroll.setObjectName("panelScroll")
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(False)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            scroll.viewport().setAutoFillBackground(False)
            scroll.setWidget(body)
            scroll.setFixedWidth(bw + (SCROLLBAR_RESERVE if bh > max(avail, 0) else 0))
            lay.addWidget(scroll, 1)
            self.setFixedHeight(fixed_h)
        else:
            lay.addWidget(body)
            lay.addStretch(1)

    @staticmethod
    def _fixed_height(cfg: dict, depth: int, editable: bool, header, lay) -> int | None:
        if not (editable and depth <= 2):
            return None
        rows = cfg.get("rows")
        if depth == 2 and isinstance(rows, int) and rows >= 1:
            h = header.sizeHint().height() if header is not None else 0
            m = lay.contentsMargins()
            gap = lay.spacing() if header is not None else 0
            content_h = rows * ITEM_H + (rows - 1) * GRID_GAP
            return h + gap + m.top() + m.bottom() + content_h
        h = cfg.get("height")
        if isinstance(h, int) and h >= 120:
            return h
        return None

    # ---------- 整块可拖（2 级及以下小板块：按标题或面板空白处都能拖） ----------

    def mousePressEvent(self, event):
        if self._drag_ready and event.button() == Qt.MouseButton.LeftButton:
            clear_selection()
            self._press = event.globalPosition().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._drag_ready
            and self._press is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.globalPosition().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance()
        ):
            self._start_group_drag()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)

    def _start_group_drag(self):
        self._press = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(GROUP_MIME, json.dumps({"root": self.root, "addr": list(self.address)}).encode("utf-8"))
        drag.setMimeData(mime)
        pm = self.grab()
        if not pm.isNull():
            drag.setPixmap(pm)
            drag.setHotSpot(QPoint(min(40, pm.width() // 2), 12))
        drag_bus.busy += 1
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            drag_bus.busy -= 1
        self._press = None

    # ---------- 右键菜单 ----------

    def contextMenuEvent(self, event):
        if not self.editable:
            event.accept()
            return
        self._show_menu(event.globalPos())
        event.accept()

    def _show_menu(self, gpos):
        menu = QMenu(self.window())
        menu.addAction("重命名…").triggered.connect(self._ask_rename)
        menu.addAction("更换主题色…").triggered.connect(self._ask_color)
        menu.addAction("新建同级板块（右侧）").triggered.connect(
            lambda: self.add_sibling_requested.emit(self.address)
        )
        menu.addAction("新建下级板块").triggered.connect(lambda: self.add_child_requested.emit(self.address))

        if self.depth <= 2:
            menu.addSeparator()
            sub_cols = menu.addMenu("设置列数")
            cur_cols = int(self.cfg.get("columns") or 3)
            for n in COLS_PRESETS:
                a = sub_cols.addAction(f"{n} 列")
                a.setCheckable(True)
                a.setChecked(cur_cols == n)
                a.triggered.connect(lambda _=False, nn=n: self.columns_changed.emit(self.address, nn))

            if self.depth == 2:
                sub_rows = menu.addMenu("设置行数")
                cur_rows = self.cfg.get("rows")
                a_auto = sub_rows.addAction("自动（随内容）")
                a_auto.setCheckable(True)
                a_auto.setChecked(not isinstance(cur_rows, int))
                a_auto.triggered.connect(lambda _=False: self.rows_changed.emit(self.address, 0))
                for n in ROWS_PRESETS:
                    a = sub_rows.addAction(f"{n} 行")
                    a.setCheckable(True)
                    a.setChecked(cur_rows == n)
                    a.triggered.connect(lambda _=False, nn=n: self.rows_changed.emit(self.address, nn))

            sub = menu.addMenu("设置高度")
            cur_h = self.cfg.get("height")
            a_auto_h = sub.addAction("自动（随内容）")
            a_auto_h.setCheckable(True)
            a_auto_h.setChecked(not (isinstance(cur_h, int) and cur_h >= 120))
            a_auto_h.triggered.connect(lambda _=False: self.height_changed.emit(self.address, 0))
            for h in HEIGHT_PRESETS:
                a = sub.addAction(f"{h} px")
                a.setCheckable(True)
                a.setChecked(cur_h == h)
                a.triggered.connect(lambda _=False, hh=h: self.height_changed.emit(self.address, hh))
            sub.addSeparator()
            sub.addAction("自定义…").triggered.connect(self._ask_height)

        menu.addSeparator()
        menu.addAction("删除板块").triggered.connect(self._ask_delete)
        menu.exec(gpos)

    def _ask_rename(self):
        text, ok = QInputDialog.getText(
            self.window(), "重命名板块", "板块名称：", text=str(self.cfg.get("name") or "")
        )
        if ok and text.strip():
            self.rename_requested.emit(self.address, text.strip())

    def _ask_color(self):
        cur = QColor(str(self.cfg.get("color") or ""))
        if not cur.isValid():
            cur = QColor("#8b5cf6")
        c = QColorDialog.getColor(cur, self.window(), "选择主题色")
        if c.isValid():
            self.color_changed.emit(self.address, c.name())

    def _ask_height(self):
        cur = self.cfg.get("height")
        val, ok = QInputDialog.getInt(
            self.window(), "设置高度", "板块高度（像素，120–2000）：", int(cur) if isinstance(cur, int) else 320, 120, 2000
        )
        if ok:
            self.height_changed.emit(self.address, val)

    def _ask_delete(self):
        n_items, n_subs = _count_subtree(self.cfg)
        extra = f"其中 {n_items} 个条目" + (f"、{n_subs} 个小板块" if n_subs else "") + "会一起删除。"
        r = QMessageBox.question(
            self.window(), "删除板块", f"确定删除板块「{self.cfg.get('name', '')}」吗？\n{extra}"
        )
        if r == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(self.address)

    # ---------- 拖放 ----------

    def _set_drag_over(self, on: bool):
        self.setProperty("dragOver", bool(on))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def dragEnterEvent(self, event):
        md = event.mimeData()
        if md.hasFormat(ITEM_MIME) or md.hasFormat(GROUP_MIME) or md.hasUrls():
            event.acceptProposedAction()
            self._set_drag_over(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        md = event.mimeData()
        if md.hasFormat(ITEM_MIME) or md.hasFormat(GROUP_MIME) or md.hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._set_drag_over(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._set_drag_over(False)
        md = event.mimeData()
        pos = event.position().toPoint()

        # 1) 小板块拖动（只允许 2 级及以下，在兄弟之间调顺序 / 换父级）
        if md.hasFormat(GROUP_MIME):
            if self.address is None:
                event.ignore()
                return
            try:
                payload = json.loads(bytes(md.data(GROUP_MIME)).decode("utf-8"))
            except Exception:
                event.ignore()
                return
            if not isinstance(payload, dict):
                event.ignore()
                return
            payload = dict(payload, dst_root=self.root)
            before = pos.x() < self.width() / 2
            self.group_dropped.emit(payload, list(self.address), bool(before))
            event.acceptProposedAction()
            return

        # 2) 图标拖动（主板块 / 副窗口之间移动或排序）
        if md.hasFormat(ITEM_MIME):
            try:
                payload = json.loads(bytes(md.data(ITEM_MIME)).decode("utf-8"))
            except Exception:
                event.ignore()
                return
            idx = self._insert_index(pos)
            self.item_dropped.emit(payload, self.root, self.address, idx)
            event.acceptProposedAction()
            return

        # 3) 外部文件（桌面快捷方式等）
        if md.hasUrls():
            new_items: list[dict] = []
            for u in md.urls():
                if not u.isLocalFile():
                    continue
                p = u.toLocalFile()
                if not p:
                    continue
                new_items.append(item_from_path(p))
            if not new_items:
                event.ignore()
                return
            idx = self._insert_index(pos)
            self.items_added.emit(self.root, self.address, new_items, idx)
            event.acceptProposedAction()
            return

        event.ignore()

    def _insert_index(self, pos: QPoint) -> int:
        """按离落点最近的图标决定插入位置：落在其左半之前、右半之后。"""
        if not self._item_widgets:
            return 0
        best_i, best_d = 0, float("inf")
        for i, w in enumerate(self._item_widgets):
            c = w.mapTo(self, w.rect().center())
            d = (c.x() - pos.x()) ** 2 + (c.y() - pos.y()) ** 2
            if d < best_d:
                best_d, best_i = d, i
        c = self._item_widgets[best_i].mapTo(self, self._item_widgets[best_i].rect().center())
        return best_i if pos.x() < c.x() else best_i + 1
