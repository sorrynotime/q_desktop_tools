"""启动条目：程序、快捷方式、文件夹、文件、网址，可选管理员运行。"""

from __future__ import annotations

import ctypes
import os
import shlex
import subprocess

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices


def _expand(text: str) -> str:
    return os.path.expandvars(os.path.expanduser(str(text or "").strip()))


def reveal_in_explorer(path: str) -> str | None:
    """在资源管理器里定位文件（文件夹则直接打开）。成功返回 None。"""
    p = _expand(path)
    if not p:
        return "路径为空"
    if p.lower().startswith(("http://", "https://")):
        return "网址没有本地位置"
    if not os.path.exists(p):
        return f"找不到路径：{p}"
    try:
        if os.path.isdir(p):
            os.startfile(p)
        else:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
        return None
    except Exception as e:
        return f"打开失败：{e}"


def launch(item: dict) -> str | None:
    """成功返回 None，失败返回错误说明。"""
    path = _expand(item.get("path", ""))
    if not path:
        return "路径为空"

    if path.lower().startswith(("http://", "https://")):
        QDesktopServices.openUrl(QUrl(path))
        return None

    args = _expand(item.get("args", ""))
    admin = bool(item.get("admin"))

    if admin:
        cwd = os.path.dirname(path) if os.path.isfile(path) else path
        try:
            r = ctypes.windll.shell32.ShellExecuteW(None, "runas", path, args or None, cwd or None, 1)
        except Exception as e:
            return f"启动失败：{e}"
        if r <= 32:
            return f"启动失败（ShellExecute 返回 {r}）"
        return None

    if not os.path.exists(path):
        return f"找不到路径：{path}"

    try:
        if args:
            parts = shlex.split(args, posix=False)
            subprocess.Popen([path, *parts], cwd=os.path.dirname(path) or None)
        else:
            os.startfile(path)
        return None
    except Exception as e:
        return f"启动失败：{e}"
