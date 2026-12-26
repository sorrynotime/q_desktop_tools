"""配置与运行状态读写。

config.yaml 结构：
  window:     悬浮主窗口（opacity / edge_snap / title）
  secondary:  副窗口（title / follow_main / items）
  panels:     1级板块列表；每个板块可含 items（图标）和 children（下一级小板块，递归任意层），
              1/2 级板块可设 height（像素，超出滚动）
运行状态（位置、折叠、副窗口是否打开）保存在 state.json。
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import yaml

if getattr(sys, "frozen", False):
    # 打包成 exe 后：config.yaml / state.json 放在 exe 所在目录（而不是临时解包目录）
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_WINDOW = {
    "opacity": 0.45,
    "bg": "#5a6178",
    "edge_snap": True,
    "title": "桌面工具",
}

DEFAULT_PANELS = [
    {"name": "IDE", "color": "#3b82f6", "icon": "💻", "columns": 3, "items": []},
    {"name": "AI 工具", "color": "#10b981", "icon": "🤖", "columns": 3, "items": []},
    {"name": "调试工具", "color": "#f59e0b", "icon": "🔧", "columns": 3, "items": []},
    {"name": "未分类", "color": "#a78bfa", "icon": "📦", "columns": 3, "items": []},
]

HEADER = """# 桌面工具 · 面板配置
# panels 下每个条目是一个 1 级板块：
#   name     板块名称（右键板块可改名、换色、新建、删除）
#   color    主题色 #RRGGBB
#   icon     板块图标（emoji 或字符）
#   columns  每行显示几个图标（1-8）
#   rows     可选，仅 2 级小板块：显示几行（1-12），超出部分板块内出现滚动条；不写=自动高度
#   height   可选，仅 1/2 级板块：板块高度（像素，120-3000），放不下时板块内出现滚动条；不写=自动高度
#   items    板块里的图标：name 显示名 / path 程序、快捷方式、文件夹、文件、网址 / args 启动参数 / admin 是否管理员运行
#   children 可选，下一级小板块（2 级），字段同上，可继续嵌套 3 级、4 级……
#            同级的 2 级小板块在 1 级板块里并排成一行，拖小标题栏可左右调顺序
# secondary 是副窗口：panels 与主窗口 panels 结构相同（板块可嵌套小板块，可设行列/高度），
#   两个窗口之间可以把整个板块或图标互相拖动；副窗口没板块时可把图标/桌面快捷方式直接拖进去（自动建「常用」板块）
#   follow_main: true 表示副窗口跟随主窗口显隐（主窗口显示/隐藏时副窗口一起）
# window.opacity 越小越透明（0.2–1.0，默认 0.45，接近透明但不全透）
# window.bg 窗口底色 #RRGGBB（默认 #5a6178，偏淡的灰蓝）
# 图标可在界面里直接拖动：跨板块/跨窗口移动、板块内排序；拖到顶栏红色回收站即删除。
# 从桌面拖入 .lnk 快捷方式时会自动解析成程序本体的路径（连同启动参数），之后删掉桌面快捷方式也不受影响。
# 改完保存后约 1 秒自动生效（拖动 / 菜单 / 对话框打开时会等操作结束再刷）；也可右上角热区右键 → 重新加载配置 立即强制刷新。
"""

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class ConfigError(Exception):
    pass


def config_path() -> Path:
    return BASE_DIR / "config.yaml"


def state_path() -> Path:
    return BASE_DIR / "state.json"


def _desktop_dir() -> Path:
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            val, _ = winreg.QueryValueEx(k, "Desktop")
        p = os.path.expandvars(val)
        if p and os.path.isdir(p):
            return Path(p)
    except Exception:
        pass
    return Path.home() / "Desktop"


def _seed_items() -> list[dict]:
    items: list[dict] = []
    desktop = _desktop_dir()
    if desktop.is_dir():
        for f in sorted(desktop.iterdir(), key=lambda p: p.name.lower()):
            if f.is_file() and f.suffix.lower() in (".lnk", ".url"):
                name = f.stem
                if name.lower().endswith(".exe"):
                    name = name[:-4]
                items.append({"name": name, "path": str(f)})
    return items


def default_config() -> dict:
    panels = [{**p, "items": list(p["items"])} for p in DEFAULT_PANELS]
    seeded = _seed_items()
    panels[-1]["items"] = seeded
    panels[-1]["columns"] = 6 if len(seeded) > 12 else 3
    return {
        "window": dict(DEFAULT_WINDOW),
        "secondary": {"title": "副窗口", "follow_main": True, "panels": []},
        "panels": panels,
    }


def _norm_items(raw) -> list[dict]:
    items_out: list[dict] = []
    for it in raw or []:
        if isinstance(it, str):
            it = {"path": it}
        if not isinstance(it, dict):
            continue
        path = str(it.get("path") or "").strip()
        if not path:
            continue
        name = str(it.get("name") or "").strip() or Path(path).stem or path
        entry = {"name": name, "path": path}
        args = str(it.get("args") or "").strip()
        if args:
            entry["args"] = args
        if it.get("admin"):
            entry["admin"] = True
        items_out.append(entry)
    return items_out


def _norm_panel(p, depth: int) -> dict | None:
    if not isinstance(p, dict):
        return None
    color = str(p.get("color") or "#8b5cf6")
    if not _HEX.match(color):
        color = "#8b5cf6"
    try:
        cols = int(p.get("columns") or 3)
    except (TypeError, ValueError):
        cols = 3
    cols = max(1, min(8, cols))

    out: dict = {
        "name": str(p.get("name") or "未命名"),
        "color": color,
        "icon": str(p.get("icon") or "●"),
        "columns": cols,
    }
    rows_ok = False
    if depth == 2 and p.get("rows") is not None:
        try:
            r = int(p.get("rows"))
        except (TypeError, ValueError):
            r = 0
        if r >= 1:
            out["rows"] = min(r, 12)
            rows_ok = True
    if depth <= 2 and p.get("height") is not None and not rows_ok:
        try:
            h = int(p.get("height"))
        except (TypeError, ValueError):
            h = 0
        if h >= 120:
            out["height"] = min(h, 3000)

    out["items"] = _norm_items(p.get("items"))
    kids: list[dict] = []
    for c in p.get("children") or []:
        nc = _norm_panel(c, depth + 1)
        if nc is not None:
            kids.append(nc)
    if kids:
        out["children"] = kids
    return out


def normalize_config(cfg) -> dict:
    if not isinstance(cfg, dict):
        cfg = {}

    win_in = cfg.get("window") if isinstance(cfg.get("window"), dict) else {}
    win = dict(DEFAULT_WINDOW)
    try:
        win["opacity"] = max(0.2, min(1.0, float(win_in.get("opacity", win["opacity"]))))
    except (TypeError, ValueError):
        pass
    bg = str(win_in.get("bg") or win["bg"])
    win["bg"] = bg if _HEX.match(bg) else win["bg"]
    if "edge_snap" in win_in:
        win["edge_snap"] = bool(win_in["edge_snap"])
    if win_in.get("title"):
        win["title"] = str(win_in["title"])

    sec_in = cfg.get("secondary") if isinstance(cfg.get("secondary"), dict) else {}
    try:
        sec_cols = int(sec_in.get("columns") or 2)
    except (TypeError, ValueError):
        sec_cols = 2
    sec_cols = max(1, min(8, sec_cols))
    sec_panels: list[dict] = []
    if isinstance(sec_in.get("panels"), list):
        for p in sec_in["panels"]:
            np = _norm_panel(p, 1)
            if np is not None:
                sec_panels.append(np)
    else:
        # 旧格式兼容：secondary.items → 一个「常用」板块
        legacy = _norm_items(sec_in.get("items"))
        if legacy:
            sec_panels.append(
                {"name": "常用", "color": "#38bdf8", "icon": "📌", "columns": sec_cols, "items": legacy}
            )
    secondary = {
        "title": str(sec_in.get("title") or "副窗口"),
        "follow_main": bool(sec_in.get("follow_main", True)),
        "panels": sec_panels,
    }

    panels_out: list[dict] = []
    for p in cfg.get("panels") or []:
        np = _norm_panel(p, 1)
        if np is not None:
            panels_out.append(np)

    return {"window": win, "secondary": secondary, "panels": panels_out}


def save_config(cfg: dict) -> None:
    text = HEADER + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False, default_flow_style=False)
    config_path().write_text(text, encoding="utf-8")


def migrate_lnk_paths(cfg: dict) -> bool:
    """把条目里指向仍存在的 .lnk 的路径解析成真实目标（程序本体），桌面上删了快捷方式也不影响。"""
    try:
        from .icons import resolve_lnk_info
    except Exception:
        return False
    changed = False

    def fix(items):
        nonlocal changed
        for it in items:
            p = str(it.get("path") or "")
            if not p.lower().endswith(".lnk") or not os.path.exists(p):
                continue
            try:
                target, _icon, _idx, args = resolve_lnk_info(p)
            except Exception:
                continue
            if not target or not os.path.exists(target):
                continue
            it["path"] = target
            if args and not it.get("args") and os.path.isfile(target):
                it["args"] = args
            changed = True

    def walk(panels):
        for p in panels:
            if not isinstance(p, dict):
                continue
            fix(p.get("items") or [])
            walk(p.get("children") or [])

    walk(cfg.get("panels") or [])
    walk((cfg.get("secondary") or {}).get("panels") or [])
    return changed


def load_config() -> dict:
    path = config_path()
    if not path.exists():
        cfg = normalize_config(default_config())
        try:
            migrate_lnk_paths(cfg)
        except Exception:
            pass
        save_config(cfg)
        return cfg
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
    except Exception as e:  # YAML 语法错误等
        raise ConfigError(f"config.yaml 解析失败：{e}") from e
    cfg = normalize_config(raw)
    try:
        if migrate_lnk_paths(cfg):
            save_config(cfg)
    except Exception:
        pass
    return cfg


def load_state() -> dict:
    try:
        with open(state_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state: dict) -> None:
    try:
        with open(state_path(), "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def backup_path() -> Path:
    return BASE_DIR / "config.backup.yaml"


def backup_config() -> None:
    """把当前 config.yaml 原样备份到 config.backup.yaml。"""
    try:
        backup_path().write_text(config_path().read_text(encoding="utf-8"), encoding="utf-8")
    except Exception:
        pass


def update_state(patch: dict) -> None:
    """合并写入 state.json，避免两个窗口互相覆盖对方的字段。"""
    st = load_state()
    st.update(patch)
    save_state(st)
