"""图标提取。

.lnk 交给 COM (IShellLinkW) 解析出真实目标与图标位置，再用 Windows Shell 取图标；
.exe / 文件夹 / 文件直接走 QFileIconProvider。只用 ctypes，不需要 pywin32。
"""

from __future__ import annotations

import ctypes
import os
import uuid
from ctypes import wintypes
from functools import lru_cache

from PyQt6.QtCore import QFileInfo, QSize, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QFileIconProvider, QStyle

_provider: QFileIconProvider | None = None
_cache: dict[str, QIcon] = {}

# ---------- .lnk 解析（COM IShellLinkW） ----------

_ole32 = ctypes.windll.ole32
_HRESULT = ctypes.c_long
_com_ready = False


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> _GUID:
    u = uuid.UUID(text)
    g = _GUID()
    g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
    for i, b in enumerate(u.bytes[8:]):
        g.Data4[i] = b
    return g


_CLSID_SHELL_LINK = _guid("00021401-0000-0000-C000-000000000046")
_IID_ISHELL_LINK_W = _guid("000214F9-0000-0000-C000-000000000046")
_IID_IPERSIST_FILE = _guid("0000010b-0000-0000-C000-000000000046")


def _com_fn(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtbl[index])


def _ensure_com() -> None:
    global _com_ready
    if not _com_ready:
        # S_OK / S_FALSE / RPC_E_CHANGED_MODE 都可以继续用
        _ole32.CoInitializeEx(None, 2)
        _com_ready = True


@lru_cache(maxsize=None)
def resolve_lnk_info(path: str) -> tuple[str, str, int, str]:
    """解析 .lnk，返回 (目标路径, 图标路径, 图标索引, 启动参数)；失败返回空值。"""
    try:
        _ensure_com()
        link = ctypes.c_void_p()
        hr = _ole32.CoCreateInstance(
            ctypes.byref(_CLSID_SHELL_LINK),
            None,
            1,  # CLSCTX_INPROC_SERVER
            ctypes.byref(_IID_ISHELL_LINK_W),
            ctypes.byref(link),
        )
        if hr != 0 or not link.value:
            return "", "", 0, ""

        persist = ctypes.c_void_p()
        target = ""
        icon_path = ""
        icon_idx = 0
        args = ""
        try:
            qi = _com_fn(link, 0, _HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
            if qi(link, ctypes.byref(_IID_IPERSIST_FILE), ctypes.byref(persist)) != 0 or not persist.value:
                return "", "", 0, ""
            # IPersistFile::Load(pszFileName, dwMode)  vtable #5；STGM_READ = 0
            if _com_fn(persist, 5, _HRESULT, wintypes.LPCWSTR, wintypes.DWORD)(persist, path, 0) != 0:
                return "", "", 0, ""

            buf = ctypes.create_unicode_buffer(1024)
            # IShellLinkW::GetPath(pszFile, cch, pfd, fFlags)  vtable #3
            get_path = _com_fn(link, 3, _HRESULT, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
            if get_path(link, buf, 1024, None, 0) == 0:
                target = buf.value
            # IShellLinkW::GetIconLocation(pszIconPath, cchIconPath, piIcon)  vtable #16
            idx = ctypes.c_int(0)
            get_icon = _com_fn(link, 16, _HRESULT, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int))
            if get_icon(link, buf, 1024, ctypes.byref(idx)) == 0:
                icon_path = buf.value
                icon_idx = int(idx.value)
            # IShellLinkW::GetArguments(pszArgs, cch)  vtable #10
            get_args = _com_fn(link, 10, _HRESULT, ctypes.c_void_p, ctypes.c_int)
            if get_args(link, buf, 1024) == 0:
                args = buf.value
        finally:
            _com_fn(link, 2, ctypes.c_ulong)(link)  # Release
            if persist.value:
                _com_fn(persist, 2, ctypes.c_ulong)(persist)
        return target, icon_path, icon_idx, args
    except Exception:
        return "", "", 0, ""


@lru_cache(maxsize=None)
def resolve_lnk(path: str) -> tuple[str, str, int]:
    info = resolve_lnk_info(path)
    return info[0], info[1], info[2]


# ---------- 图标 ----------


def _get_provider() -> QFileIconProvider:
    global _provider
    if _provider is None:
        _provider = QFileIconProvider()
    return _provider


def _icon_for_path(p: str) -> QIcon:
    try:
        if p.lower().endswith(".ico") and os.path.isfile(p):
            ic = QIcon(p)
            if not ic.isNull():
                return ic
        return _get_provider().icon(QFileInfo(p))
    except Exception:
        return QIcon()


def file_icon(path: str) -> QIcon:
    if path in _cache:
        return _cache[path]

    p = os.path.expandvars(os.path.expanduser(path))
    icon = QIcon()

    if os.path.exists(p):
        if p.lower().endswith(".lnk"):
            target, icon_path, _idx = resolve_lnk(p)
            for cand in (icon_path, target):
                if cand and os.path.exists(cand):
                    icon = _icon_for_path(cand)
                    if not icon.isNull() and icon.availableSizes():
                        break
        else:
            icon = _icon_for_path(p)

    if icon.isNull() or not icon.availableSizes():
        style = QApplication.style()
        icon = style.standardIcon(QStyle.StandardPixmap.SP_FileIcon) if style else QIcon()

    _cache[path] = icon
    return icon


def app_icon() -> QIcon:
    """托盘 / 窗口图标：深色圆角方块上四个小格，表示分栏面板。"""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#3b82f6"))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setBrush(QColor("#ffffff"))
    for (x, y) in ((16, 16), (36, 16), (16, 36), (36, 36)):
        p.drawRoundedRect(x, y, 12, 12, 3, 3)
    p.end()
    return QIcon(pm)
