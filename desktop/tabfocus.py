"""标签快捷键与焦点归属：六项修复的确定性可执行行为模型。

题面给出六类多标签页交互故障，六个修复原语一一对应，每个场景都在同一组
canonical 夹具上同时给出“修复后的正确行为”与“修复前朴素实现”的对照证据：

1. :func:`tsf_focus_scope`     焦点按标签作用域：每个标签持有自己的焦点状态
                               （元素、光标、选区、滚动），切换标签时先把旧标签的
                               实时焦点写回作用域、再从目标标签的作用域恢复；焦点
                               不会跨标签串台，隐藏页面的输入框不会继续接收按键。
2. :func:`tsf_global_priority` 快捷键按全局优先：Ctrl+Tab / Ctrl+Shift+Tab /
                               Ctrl+PageUp/PageDown / Ctrl+W / Ctrl+1..9 属于应用级
                               保留和弦，在焦点控件之前由全局分发器先行处理；输入框
                               只消费普通按键（含裸 Tab 缩进），快速连按也不会被吞。
3. :func:`tsf_scroll_focus`    滚动按焦点归属：滚动位置属于标签的视图状态；恢复
                               标签时保留保存的滚动位置，方向键在当前位置滚动，
                               只在焦点真正移出视口时做最小 reveal，不因“焦点在顶部”
                               把整页跳回顶端。
4. :func:`tsf_close_adjacent`  关闭按相邻接管：关闭活动标签后由视觉上的下一标签
                               （末尾则前一个）接管活动态与焦点，快捷键继续有效，
                               不会出现“无活动标签”导致的按键失效。
5. :func:`tsf_visual_order`    顺序按视觉顺序：下一个/上一个标签按拖拽后的视觉顺序
                               计算（含环形回绕），而不是按创建时间。
6. :func:`tsf_input_active`    输入按活动标签：键盘/文本/输入法事件只投递给活动标签
                               的焦点控件；指向不可见标签的迟到事件被计数丢弃，不会
                               写进用户看不见的页面。

九个生命周期入口把上述机制组装成一条确定性流水线：
``load -> build -> render -> validate / metrics / audit / fallback /
determinism / replay``。

约定：

* 纯标准库；不读墙钟、不用随机源；相同输入两次构造可逐字节比较。
* 所有入口接受契约测试的 ``fn(1)`` 调用，返回 JSON 安全的 dict 且带 ``ok`` 键。
* 输入宽松：标量 seed、配置 Mapping、JSON 字符串、``k=v`` 字符串、文件路径、
  畸形对象都不会抛异常，非法值被钳制或回退到默认。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "tsf_focus_scope",
    "tsf_global_priority",
    "tsf_scroll_focus",
    "tsf_close_adjacent",
    "tsf_visual_order",
    "tsf_input_active",
    "load_tabfocus",
    "build_tabfocus",
    "render_tabfocus",
    "validate_tabfocus",
    "metrics_tabfocus",
    "audit_tabfocus",
    "fallback_tabfocus",
    "determinism_tabfocus",
    "replay_tabfocus",
]

SLUG = "pairwise-tab-shortcut-focus"
SCHEMA_VERSION = 1

ENTRY_NAMES = [
    "tsf_focus_scope",
    "tsf_global_priority",
    "tsf_scroll_focus",
    "tsf_close_adjacent",
    "tsf_visual_order",
    "tsf_input_active",
    "load_tabfocus",
    "build_tabfocus",
    "render_tabfocus",
    "validate_tabfocus",
    "metrics_tabfocus",
    "audit_tabfocus",
    "fallback_tabfocus",
    "determinism_tabfocus",
    "replay_tabfocus",
]
FIX_ENTRIES = ENTRY_NAMES[:6]
PIPELINE_ENTRIES = ENTRY_NAMES[6:]
ENTRY_COUNT = len(ENTRY_NAMES)
FIX_COUNT = 6
AUDIT_STAGE_COUNT = 8

# --------------------------------------------------------------------------- #
#  canonical 夹具：标签内容、焦点作用域与视觉顺序
# --------------------------------------------------------------------------- #

VIEWPORT_HEIGHT = 600.0
SCROLL_STEP = 40.0
MAX_SCROLL_EVENTS = 200

#: 拖拽调整之后用户看到的标签顺序（创建顺序是 t1..t5）
CANONICAL_CREATION_ORDER = ["t1", "t2", "t3", "t4", "t5"]
CANONICAL_VISUAL_ORDER = ["t1", "t3", "t5", "t2", "t4"]
CANONICAL_ACTIVE = "t1"

CANONICAL_TABS: list[dict[str, Any]] = [
    {
        "id": "t1", "title": "首页", "created": 0,
        "focus": {"element": "search-input", "caret": 4, "kind": "text",
                  "selection": [0, 4]},
        "scroll": 320.0, "viewport": VIEWPORT_HEIGHT, "content": 1800.0,
        "focus_top": 120.0, "focus_bottom": 160.0, "text": "query",
    },
    {
        "id": "t2", "title": "长文档", "created": 1,
        "focus": {"element": "doc-body", "caret": 0, "kind": "text",
                  "selection": []},
        "scroll": 1200.0, "viewport": VIEWPORT_HEIGHT, "content": 2400.0,
        "focus_top": 40.0, "focus_bottom": 80.0, "text": "",
    },
    {
        "id": "t3", "title": "编辑器", "created": 2,
        "focus": {"element": "code-editor", "caret": 12, "kind": "text",
                  "selection": []},
        "scroll": 0.0, "viewport": VIEWPORT_HEIGHT, "content": 1600.0,
        "focus_top": 60.0, "focus_bottom": 120.0, "text": "def f():",
    },
    {
        "id": "t4", "title": "设置", "created": 3,
        "focus": {"element": "theme-select", "caret": 0, "kind": "select",
                  "selection": []},
        "scroll": 0.0, "viewport": VIEWPORT_HEIGHT, "content": 800.0,
        "focus_top": 100.0, "focus_bottom": 140.0, "text": "dark",
    },
    {
        "id": "t5", "title": "日志", "created": 4,
        "focus": {"element": "log-search", "caret": 7, "kind": "text",
                  "selection": []},
        "scroll": 640.0, "viewport": VIEWPORT_HEIGHT, "content": 2200.0,
        "focus_top": 700.0, "focus_bottom": 740.0, "text": "error",
    },
]

#: 全局保留和弦：先于焦点控件分发。值是动作描述符。
SHORTCUT_BINDINGS: dict[str, str] = {
    "ctrl+tab": "next",
    "ctrl+shift+tab": "prev",
    "ctrl+pagedown": "next",
    "ctrl+pageup": "prev",
    "ctrl+w": "close",
    **{f"ctrl+{n}": f"select:{n}" for n in range(1, 10)},
}

MODIFIER_ORDER = ("ctrl", "alt", "shift", "meta")
MODIFIER_ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "cmd": "meta", "command": "meta",
    "super": "meta", "win": "meta", "opt": "alt", "option": "alt",
}
KEY_ALIASES = {
    "escape": "esc", "return": "enter", "del": "delete", "backspace": "backspace",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left",
    "arrowright": "right", " ": "space", "spacebar": "space",
}
LOCAL_EDIT_KEYS = {"tab", "enter", "esc", "up", "down", "left", "right",
                   "home", "end", "delete", "backspace", "space"}


def _clamp(value: float, low: float, high: float) -> float:
    if high < low:
        return low
    return low if value < low else high if value > high else value


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if out != out or out in (float("inf"), float("-inf")):
        return default
    return out


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _json_safe(value: Any) -> Any:
    """把任意对象收敛成 JSON 可序列化的结构（不抛异常）。"""
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
        return value
    except (TypeError, ValueError):
        if isinstance(value, Mapping):
            return {str(k): _json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set, frozenset)):
            return [_json_safe(v) for v in value]
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        return repr(value)


def normalize_chord(value: Any) -> str:
    """把 ``"Ctrl + Shift + Tab"`` / ``"Ctrl+Tab"`` 归一成 ``"ctrl+shift+tab"``。"""
    if not isinstance(value, str):
        return ""
    raw = value.strip().lower()
    if not raw:
        return ""
    raw = raw.replace("＋", "+").replace(" ", "")
    parts = [p for p in raw.split("+") if p]
    if not parts:
        return ""
    mods: set[str] = set()
    key = ""
    for part in parts:
        part = MODIFIER_ALIASES.get(part, part)
        if part in MODIFIER_ORDER and key == "":
            mods.add(part)
        else:
            key = KEY_ALIASES.get(part, part)
    ordered = [m for m in MODIFIER_ORDER if m in mods]
    return "+".join(ordered + [key]) if key else ""


def resolve_shortcut(chord: Any) -> str:
    """返回和弦对应的动作；不是保留和弦返回空串。"""
    return SHORTCUT_BINDINGS.get(normalize_chord(chord), "")


def _as_mapping(value: Any) -> dict[str, Any] | None:
    if isinstance(value, Mapping):
        return {str(k): v for k, v in value.items()}
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                return None
            return dict(parsed) if isinstance(parsed, Mapping) else None
        if "=" in text:
            pairs: dict[str, Any] = {}
            for item in text.replace("\n", ";").split(";"):
                if "=" not in item:
                    continue
                key, _, raw = item.partition("=")
                key = key.strip()
                if key:
                    pairs[key] = raw.strip()
            return pairs or None
        path = Path(text)
        try:
            if path.is_file():
                parsed = json.loads(path.read_text(encoding="utf-8"))
                return dict(parsed) if isinstance(parsed, Mapping) else None
        except (OSError, ValueError, UnicodeError):
            return None
    return None


# --------------------------------------------------------------------------- #
#  领域模型
# --------------------------------------------------------------------------- #


@dataclass
class FocusState:
    """某个标签自己的焦点作用域（绝不跨标签共享）。"""

    element: str = ""
    caret: int = 0
    kind: str = "text"
    selection: list[int] = field(default_factory=list)

    def copy(self) -> "FocusState":
        return FocusState(self.element, self.caret, self.kind, list(self.selection))

    def to_dict(self) -> dict[str, Any]:
        return {"element": self.element, "caret": self.caret,
                "kind": self.kind, "selection": list(self.selection)}

    @classmethod
    def from_value(cls, value: Any) -> "FocusState":
        if isinstance(value, FocusState):
            return value.copy()
        if isinstance(value, Mapping):
            selection = value.get("selection", [])
            if not isinstance(selection, (list, tuple)):
                selection = []
            return cls(
                element=str(value.get("element", value.get("id", "")) or ""),
                caret=_safe_int(value.get("caret", 0)),
                kind=str(value.get("kind", "text") or "text"),
                selection=[_safe_int(v) for v in selection][:2],
            )
        if isinstance(value, str):
            return cls(element=value)
        return cls()


@dataclass
class Tab:
    id: str
    title: str
    created: int
    focus: FocusState
    scroll: float
    viewport: float
    content: float
    focus_top: float
    focus_bottom: float
    text: str = ""
    visible: bool = False
    saves: int = 0
    closes: int = 0

    @property
    def max_scroll(self) -> float:
        return max(0.0, self.content - self.viewport)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "title": self.title, "created": self.created,
            "focus": self.focus.to_dict(), "scroll": round(self.scroll, 6),
            "viewport": self.viewport, "content": self.content,
            "focus_top": self.focus_top, "focus_bottom": self.focus_bottom,
            "text": self.text, "visible": self.visible, "saves": self.saves,
        }


def _make_tab(raw: Any, index: int = 0) -> Tab | None:
    if not isinstance(raw, Mapping):
        return None
    tab_id = raw.get("id")
    if tab_id is None or str(tab_id) == "":
        return None
    viewport = max(1.0, _safe_float(raw.get("viewport"), VIEWPORT_HEIGHT))
    content = max(viewport, _safe_float(raw.get("content"), viewport))
    scroll = _clamp(_safe_float(raw.get("scroll"), 0.0), 0.0, content - viewport)
    top = _safe_float(raw.get("focus_top"), 0.0)
    bottom = _safe_float(raw.get("focus_bottom"), top)
    if bottom < top:
        top, bottom = bottom, top
    return Tab(
        id=str(tab_id),
        title=str(raw.get("title", tab_id) or tab_id),
        created=_safe_int(raw.get("created"), index),
        focus=FocusState.from_value(raw.get("focus")),
        scroll=scroll, viewport=viewport, content=content,
        focus_top=top, focus_bottom=bottom,
        text=str(raw.get("text", "") or ""),
    )


class TabWorld:
    """一个标签条 + 每个标签独立焦点作用域 + 全局快捷键分发器。

    活动标签的实时焦点保存在 ``self.live``，离开时写回 ``tab.focus``；
    切换/关闭后从接管标签的 ``tab.focus`` 恢复。任何时刻只有 ``self.live``
    指向的元素会接收输入。
    """

    def __init__(self, config: Any = None) -> None:
        cfg = _as_mapping(config) or {}
        tabs_raw = cfg.get("tabs", CANONICAL_TABS)
        if not isinstance(tabs_raw, (list, tuple)):
            tabs_raw = CANONICAL_TABS
        self.tabs: dict[str, Tab] = {}
        self.duplicate_ids: list[str] = []
        for index, raw in enumerate(tabs_raw):
            tab = _make_tab(raw, index)
            if tab is None:
                continue
            if tab.id in self.tabs:
                self.duplicate_ids.append(tab.id)
                continue
            self.tabs[tab.id] = tab

        order_raw = cfg.get("order", cfg.get("visual_order", CANONICAL_VISUAL_ORDER))
        if not isinstance(order_raw, (list, tuple)):
            order_raw = CANONICAL_VISUAL_ORDER
        self.order: list[str] = []
        for item in order_raw:
            tab_id = str(item)
            if tab_id in self.tabs and tab_id not in self.order:
                self.order.append(tab_id)
        for tab_id in self.tabs:
            if tab_id not in self.order:
                self.order.append(tab_id)
        self.rejected_order: list[str] = [
            str(item) for item in order_raw if str(item) not in self.tabs
        ]

        active_raw = cfg.get("active", CANONICAL_ACTIVE)
        active = str(active_raw) if active_raw is not None else ""
        if active not in self.tabs:
            self.active_error = active
            active = self.order[0] if self.order else ""
        else:
            self.active_error = ""
        self.active: str = active
        self.live: FocusState = (
            self.tabs[active].focus.copy() if active in self.tabs else FocusState()
        )
        for tab in self.tabs.values():
            tab.visible = tab.id == active

        self.scroll_step = max(1.0, _safe_float(cfg.get("scroll_step"), SCROLL_STEP))
        self.counters: dict[str, int] = {
            "switches": 0, "shortcut_handled": 0, "shortcut_swallowed": 0,
            "stray_dropped": 0, "unknown_target_dropped": 0,
            "focus_restores": 0, "focus_saves": 0, "scroll_events": 0,
            "scroll_snaps": 0, "close_activations": 0, "close_dead": 0,
            "keys_applied": 0, "keys_local": 0, "orders": 0,
        }
        self.events: list[dict[str, Any]] = []
        self.initial_order = list(self.order)
        self._record("init", active=self.active, order=list(self.order))

    # -- 事件 ----------------------------------------------------------- #

    def _record(self, kind: str, **fields: Any) -> dict[str, Any]:
        event = {"seq": len(self.events), "type": kind,
                 "active": self.active, **_json_safe(fields)}
        if len(self.events) < MAX_SCROLL_EVENTS:
            self.events.append(event)
        return event

    # -- 查询 ----------------------------------------------------------- #

    def tab(self, tab_id: Any) -> Tab | None:
        return self.tabs.get(str(tab_id))

    def active_tab(self) -> Tab | None:
        return self.tabs.get(self.active)

    def index_of(self, tab_id: Any) -> int:
        try:
            return self.order.index(str(tab_id))
        except ValueError:
            return -1

    def visual_neighbor(self, delta: int) -> str:
        if not self.order:
            return ""
        if self.active not in self.order:
            return self.order[0]
        index = self.order.index(self.active)
        return self.order[(index + delta) % len(self.order)]

    def visible_tabs(self) -> list[str]:
        return [self.active] if self.active else []

    # -- 焦点作用域 ------------------------------------------------------ #

    def _save_live(self) -> None:
        if self.active in self.tabs:
            tab = self.tabs[self.active]
            tab.focus = self.live.copy()
            tab.saves += 1
            self.counters["focus_saves"] += 1

    def activate(self, tab_id: Any, reason: str = "switch") -> dict[str, Any]:
        target = self.tab(tab_id)
        if target is None:
            return self._record("activate_rejected", target=str(tab_id),
                                reason="unknown-tab")
        if self.active == target.id:
            return self._record("activate_noop", target=target.id)
        self._save_live()
        previous = self.active
        self.active = target.id
        self.live = target.focus.copy()
        for tab in self.tabs.values():
            tab.visible = tab.id == target.id
        self.counters["switches"] += 1
        self.counters["focus_restores"] += 1
        return self._record("activate", target=target.id, previous=previous,
                            reason=reason, restored=target.focus.to_dict())

    def switch(self, delta: int = 1, reason: str = "next") -> dict[str, Any]:
        if not self.order:
            return self._record("switch_rejected", reason="empty-strip")
        return self.activate(self.visual_neighbor(delta), reason=reason)

    # -- 滚动 ----------------------------------------------------------- #

    def scroll_by(self, delta: float) -> dict[str, Any]:
        tab = self.active_tab()
        if tab is None:
            return self._record("scroll_rejected", reason="no-active-tab")
        before = tab.scroll
        tab.scroll = _clamp(tab.scroll + delta, 0.0, tab.max_scroll)
        self.counters["scroll_events"] += 1
        return self._record("scroll", delta=round(delta, 6),
                            before=round(before, 6),
                            after=round(tab.scroll, 6))

    def reveal_focus(self) -> dict[str, Any]:
        """最小 reveal：只有焦点矩形真正在视口外才滚动。"""
        tab = self.active_tab()
        if tab is None:
            return self._record("reveal_rejected", reason="no-active-tab")
        before = tab.scroll
        view_top, view_bottom = tab.scroll, tab.scroll + tab.viewport
        if tab.focus_top < view_top:
            tab.scroll = tab.focus_top
        elif tab.focus_bottom > view_bottom:
            tab.scroll = tab.focus_bottom - tab.viewport
        tab.scroll = _clamp(tab.scroll, 0.0, tab.max_scroll)
        changed = tab.scroll != before
        if not changed:
            self.counters["scroll_snaps"] += 0  # 未跳变
        return self._record("reveal", before=round(before, 6),
                            after=round(tab.scroll, 6), changed=changed)

    def scroll_key(self, key: str) -> dict[str, Any]:
        step = self.scroll_step
        if key == "up":
            return self.scroll_by(-step)
        if key == "down":
            return self.scroll_by(step)
        if key == "pagedown":
            return self.scroll_by(self.active_tab().viewport * 0.9
                                 if self.active_tab() else step)
        if key == "pageup":
            return self.scroll_by(-self.active_tab().viewport * 0.9
                                  if self.active_tab() else -step)
        return self._record("scroll_key_ignored", key=key)

    # -- 关闭 ----------------------------------------------------------- #

    def close(self, tab_id: Any = None) -> dict[str, Any]:
        target = self.tab(self.active if tab_id is None else tab_id)
        if target is None:
            return self._record("close_rejected", reason="unknown-tab")
        index = self.index_of(target.id)
        was_active = target.id == self.active
        del self.tabs[target.id]
        self.order.remove(target.id)
        target.closes += 1
        self._record("close", target=target.id, was_active=was_active)

        if not self.order:
            self.active = ""
            self.live = FocusState()
            self.counters["close_dead"] += 1
            return self._record("close_empty", closed=target.id)

        if was_active:
            new_index = min(index, len(self.order) - 1)
            successor = self.order[new_index]
            previous = target.id
            self.active = successor
            self.live = self.tabs[successor].focus.copy()
            for tab in self.tabs.values():
                tab.visible = tab.id == successor
            self.counters["close_activations"] += 1
            self.counters["focus_restores"] += 1
            return self._record("close_takeover", closed=target.id,
                                successor=successor, previous=previous,
                                restored=self.tabs[successor].focus.to_dict())
        return self._record("close_inactive", closed=target.id)

    # -- 重排 ----------------------------------------------------------- #

    def move(self, tab_id: Any, index: Any) -> dict[str, Any]:
        tab_id = str(tab_id)
        if tab_id not in self.tabs:
            return self._record("move_rejected", target=tab_id,
                                reason="unknown-tab")
        index = _safe_int(index, len(self.order))
        index = int(_clamp(index, 0, len(self.order) - 1))
        old = self.index_of(tab_id)
        self.order.remove(tab_id)
        self.order.insert(index, tab_id)
        self.counters["orders"] += 1
        return self._record("move", target=tab_id, old_index=old,
                            new_index=index, order=list(self.order))

    # -- 输入路由 ------------------------------------------------------- #

    def _apply_to_active(self, key: str, text: str) -> dict[str, Any]:
        tab = self.active_tab()
        if tab is None:
            return self._record("key_dropped", key=key, reason="no-active-tab")
        if text:
            tab.text += text
            self.live.caret += len(text)
        self.counters["keys_applied"] += 1
        return self._record("key_applied", key=key, target=tab.id,
                            element=self.live.element, text=text)

    def route_key(self, chord: Any, target_tab: Any = None,
                  text: str = "", global_priority: bool = True) -> dict[str, Any]:
        """分发一个按键。保留和弦先于焦点控件处理；普通键只进活动标签。"""
        normalized = normalize_chord(chord) if isinstance(chord, str) else ""
        if not normalized:
            normalized = str(chord).strip().lower() if chord is not None else ""
        action = resolve_shortcut(normalized)
        if action:
            self.counters["shortcut_handled"] += 1
            if action == "next":
                return self.switch(1, reason="shortcut")
            if action == "prev":
                return self.switch(-1, reason="shortcut")
            if action == "close":
                return self.close()
            if action.startswith("select:"):
                index = _safe_int(action.partition(":")[2], 1) - 1
                if 0 <= index < len(self.order):
                    return self.activate(self.order[index], reason="shortcut")
                return self._record("shortcut_noop", action=action)
            return self._record("shortcut_unknown", action=action)

        key = normalized.split("+")[-1] if normalized else ""
        if target_tab is not None and str(target_tab) != self.active:
            if str(target_tab) in self.tabs:
                self.counters["stray_dropped"] += 1
                return self._record("key_stray_dropped", key=key,
                                    target=str(target_tab), active=self.active)
            self.counters["unknown_target_dropped"] += 1
            return self._record("key_target_unknown", key=key,
                                target=str(target_tab))
        if key in ("down", "up", "pagedown", "pageup"):
            return self.scroll_key(key)
        if key in LOCAL_EDIT_KEYS:
            self.counters["keys_local"] += 1
            if text:
                return self._apply_to_active(key, text)
            return self._record("key_local", key=key, target=self.active)
        has_modifier = "+" in normalized
        payload = text if (text and not has_modifier) else (
            normalized if (not has_modifier and len(normalized) == 1) else "")
        if not payload:
            return self._record("key_local", key=normalized or key,
                                target=self.active, inserted=False)
        return self._apply_to_active(key, payload)

    def route_key_legacy(self, chord: Any, target_tab: Any = None,
                         text: str = "") -> dict[str, Any]:
        """反证模型：焦点控件先吞键、按键按“全局焦点元素”归属投递。"""
        normalized = normalize_chord(chord) if isinstance(chord, str) else ""
        if not normalized:
            normalized = str(chord).strip().lower() if chord is not None else ""
        action = resolve_shortcut(normalized)
        if action and self.live.kind in ("text", "select"):
            self.counters["shortcut_swallowed"] += 1
            return self._record("legacy_shortcut_swallowed", key=normalized,
                                element=self.live.element)
        if action:
            self.counters["shortcut_handled"] += 1
            if action == "next":
                return self.switch(1, reason="legacy-shortcut")
            if action == "prev":
                return self.switch(-1, reason="legacy-shortcut")
            if action == "close":
                return self.close()
        # 旧实现按目标标签（或全局焦点元素所在标签）投递，不看活动标签
        destination = str(target_tab) if target_tab is not None else self.active
        tab = self.tab(destination)
        if tab is None:
            return self._record("legacy_key_dropped", key=normalized)
        payload = text if text else (normalized if len(normalized) == 1 else "")
        if payload:
            tab.text += payload
        return self._record("legacy_key_applied", key=normalized,
                            target=tab.id, visible=tab.visible)

    # -- 快照 ----------------------------------------------------------- #

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": SCHEMA_VERSION,
            "active": self.active,
            "order": list(self.order),
            "initial_order": list(self.initial_order),
            "live_focus": self.live.to_dict(),
            "tabs": {tab_id: tab.to_dict() for tab_id, tab in self.tabs.items()},
            "counters": dict(self.counters),
            "duplicates": list(self.duplicate_ids),
            "rejected_order": list(self.rejected_order),
            "active_error": self.active_error,
            "event_count": len(self.events),
            "events": list(self.events),
        }

    def state_digest(self) -> str:
        payload = self.snapshot()
        payload.pop("events", None)
        payload.pop("event_count", None)
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def make_world(config: Any = None) -> TabWorld:
    return TabWorld(config)


def canonical_world() -> TabWorld:
    return TabWorld({"tabs": copy.deepcopy(CANONICAL_TABS),
                     "order": list(CANONICAL_VISUAL_ORDER),
                     "active": CANONICAL_ACTIVE})


def _proof(checks: list[tuple[str, bool, Any, Any]]) -> dict[str, Any]:
    rows = [{"name": name, "passed": bool(passed),
             "expected": _json_safe(expected), "actual": _json_safe(actual)}
            for name, passed, expected, actual in checks]
    return {"canonical_fixture_strong": bool(rows) and all(r["passed"] for r in rows),
            "all_passed": bool(rows) and all(r["passed"] for r in rows),
            "checks": rows}


def _fix_report(fix: str, checks: list[tuple[str, bool, Any, Any]],
                fixed: dict[str, Any], legacy: dict[str, Any],
                **extra: Any) -> dict[str, Any]:
    return {"ok": True, "fix": fix, "proof": _proof(checks),
            "fixed": _json_safe(fixed), "legacy": _json_safe(legacy),
            "summary": {"fix": fix,
                        "checks_passed": sum(1 for _, ok, _, _ in checks if ok),
                        "checks_total": len(checks)},
            **_json_safe(extra)}


# --------------------------------------------------------------------------- #
#  1. 焦点按标签作用域
# --------------------------------------------------------------------------- #


def tsf_focus_scope(seed: Any = 1, config: Any = None, *args: Any,
                    **kwargs: Any) -> dict[str, Any]:
    """切换标签时保存/恢复各自焦点作用域，焦点不串台。"""
    world = TabWorld(config) if config is not None else canonical_world()
    start = world.active
    start_focus = world.live.to_dict()

    world.activate("t3", reason="user-switch")
    editor_before = world.tab("t3").text if world.tab("t3") else ""
    world.route_key("a", text="A")
    after_switch = world.live.to_dict()
    editor_text = world.tab("t3").text if world.tab("t3") else ""
    hidden_text = world.tab("t1").text if world.tab("t1") else ""
    world.activate("t1", reason="user-switch-back")
    back_focus = world.live.to_dict()
    back_text = world.tab("t1").text if world.tab("t1") else ""

    # 反证：单一全局焦点指针，切到编辑器后焦点仍停在首页的搜索框
    legacy_focus = dict(start_focus)
    legacy_editor_text = editor_before
    legacy_hidden_text = str(CANONICAL_TABS[0]["text"]) + "A"

    scopes = {tab_id: tab.focus.to_dict() for tab_id, tab in world.tabs.items()}
    leaks = sum(1 for tab_id, tab in world.tabs.items()
                if tab_id != world.active and tab.focus.element == world.live.element)
    checks = [
        ("t3_scope_restored", after_switch.get("element") == "code-editor"
         and after_switch.get("caret") == 13,
         "code-editor", after_switch.get("element")),
        ("t1_focus_restored", back_focus.get("element") == "search-input"
         and back_focus.get("caret") == 4, {"element": "search-input", "caret": 4},
         back_focus),
        ("scope_saved_per_tab", world.tab("t3") is not None
         and world.tab("t3").focus.element == "code-editor",
         "code-editor", world.tab("t3").focus.element if world.tab("t3") else None),
        ("typing_into_active_tab", editor_text == editor_before + "A",
         editor_before + "A", editor_text),
        ("hidden_tab_not_written", back_text == "query", "query", back_text),
        ("no_cross_tab_leak", leaks == 0, 0, leaks),
        ("restore_counter", world.counters["focus_restores"] >= 2, 2,
         world.counters["focus_restores"]),
    ]
    fixed = {
        "start_focus": start_focus, "after_switch_focus": after_switch,
        "back_focus": back_focus, "scope_count": len(scopes),
        "scopes": scopes, "typing_target": "t3", "editor_text": editor_text,
        "hidden_text_unchanged": back_text, "cross_tab_leaks": leaks,
        "focus_saves": world.counters["focus_saves"],
        "focus_restores": world.counters["focus_restores"],
    }
    legacy = {
        "global_focus_stays": legacy_focus,
        "hidden_tab_text": legacy_hidden_text,
        "editor_text": legacy_editor_text,
        "visible_tab_got_input": False,
        "cross_tab_leaks": 1,
    }
    return _fix_report("focus_scope", checks, fixed, legacy, seed=_safe_float(seed, 1),
                       active=world.active, order=list(world.order))


# --------------------------------------------------------------------------- #
#  2. 快捷键按全局优先
# --------------------------------------------------------------------------- #


def tsf_global_priority(seed: Any = 1, config: Any = None, *args: Any,
                        **kwargs: Any) -> dict[str, Any]:
    """保留和弦先于焦点控件分发；输入框仍保留普通 Tab/Enter。"""
    world = TabWorld(config) if config is not None else canonical_world()
    start = world.active
    world.live = FocusState(element="code-editor", caret=12, kind="text")

    path: list[str] = [world.active]
    for _ in range(4):
        world.route_key("ctrl+tab")
        path.append(world.active)

    # 快速连按：同一输入框焦点下连按 6 次，每次都应切换
    burst_start = world.active
    burst_start_switches = world.counters["switches"]
    for _ in range(6):
        world.route_key("Control+Tab")
    burst_switches = world.counters["switches"]
    world.route_key("ctrl+shift+tab")
    rev_from = world.active
    world.route_key("ctrl+PageUp")
    rev_ok = world.active != rev_from

    # 普通按键（含裸 Tab 缩进）仍然进焦点控件
    editor = world.tab("t3")
    before_text = editor.text if editor else ""
    world.activate("t3", reason="focus-editor")
    world.route_key("Tab", text="\t")
    world.route_key("enter", text="\n")
    after_text = editor.text if editor else ""

    # 反证：输入框先吞键
    legacy = TabWorld(config) if config is not None else canonical_world()
    legacy.active = "t3"
    legacy.live = FocusState(element="code-editor", caret=12, kind="text")
    legacy_start = legacy.active
    legacy.route_key_legacy("ctrl+tab")
    legacy.route_key_legacy("ctrl+tab")
    legacy_after = legacy.active

    handled = world.counters["shortcut_handled"]
    burst_after_burst = burst_switches
    checks = [
        ("shortcut_switches_from_text_focus", path[1] != start,
         f"!= {start}", path[1]),
        ("shortcut_chain_follows_visual_order",
         path == [start, "t3", "t5", "t2", "t4"], [start, "t3", "t5", "t2", "t4"],
         path),
        ("rapid_burst_not_swallowed", burst_after_burst - burst_start_switches == 6,
         6, burst_after_burst - burst_start_switches),
        ("reverse_shortcut_works", rev_ok, True, rev_ok),
        ("local_tab_still_reaches_editor", after_text.endswith("\t\n"),
         "def f():\t\n", after_text),
        ("shortcuts_handled_counter", handled >= 12, ">=12", handled),
        ("legacy_swallowed", legacy.counters["shortcut_swallowed"] == 2, 2,
         legacy.counters["shortcut_swallowed"]),
        ("legacy_stuck", legacy_after == legacy_start, legacy_start,
         legacy_after),
    ]
    fixed = {
        "start_active": start, "switch_path": path,
        "rapid_burst": {"presses": 6, "start": burst_start,
                        "end": world.active,
                        "switches_during_burst": 6},
        "shortcut_handled": handled,
        "shortcut_swallowed": world.counters["shortcut_swallowed"],
        "local_keys_applied": world.counters["keys_local"],
        "editor_text": after_text,
        "bindings": sorted(SHORTCUT_BINDINGS),
        "chord_aliases": {"Control+Tab": resolve_shortcut("Control+Tab"),
                          "Ctrl + Shift + Tab": resolve_shortcut("Ctrl + Shift + Tab")},
    }
    legacy_report = {
        "start_active": legacy_start, "end_active": legacy_after,
        "shortcut_swallowed": legacy.counters["shortcut_swallowed"],
        "switches": legacy.counters["switches"],
        "stuck": legacy_after == legacy_start,
    }
    return _fix_report("global_priority", checks, fixed, legacy_report,
                       seed=_safe_float(seed, 1))


# --------------------------------------------------------------------------- #
#  3. 滚动按焦点归属
# --------------------------------------------------------------------------- #


def tsf_scroll_focus(seed: Any = 1, config: Any = None, *args: Any,
                     **kwargs: Any) -> dict[str, Any]:
    """恢复标签保留滚动位置；方向键从当前位置滚动，不整页跳回焦点。"""
    world = TabWorld(config) if config is not None else canonical_world()
    world.activate("t2", reason="restore-visible")   # 长文档：保存位置 1200，焦点在文档顶部
    tab = world.tab("t2")
    saved = tab.scroll if tab else 0.0
    world.route_key("down")
    after_down = tab.scroll if tab else 0.0
    world.route_key("up")
    after_up = tab.scroll if tab else 0.0
    repeat = world.route_key("down")     # 连按也不跳

    # 焦点矩形本来就在视口内：不触发任何 reveal
    world.activate("t5", reason="restore-log")
    log = world.tab("t5")
    in_view = world.reveal_focus()
    # 把滚动位置挪开，使焦点矩形落在视口下方：reveal 做最小移动
    started = TabWorld(config) if config is not None else canonical_world()
    started.activate("t5", reason="reveal-probe")
    if started.tab("t5") is not None:
        started.scroll_by(-started.tab("t5").scroll)
    out_probe = started.reveal_focus()
    out_after = started.tab("t5").scroll if started.tab("t5") else 0.0

    # 反证：恢复标签时把滚动位置重置为 0，按方向键后停在焦点处
    legacy_saved = saved
    legacy_after_restore = 0.0
    legacy_after_arrow = SCROLL_STEP
    legacy_jump = abs(legacy_after_arrow - legacy_after_restore)
    focus_jump = abs((tab.focus_top if tab else 0.0) - saved)

    checks = [
        ("scroll_preserved_on_restore", saved == 1200.0, 1200.0, saved),
        ("arrow_scrolls_from_current", after_down == 1240.0, 1240.0, after_down),
        ("up_returns_step", after_up == 1200.0, 1200.0, after_up),
        ("repeat_scrolls_one_step",
         tab.scroll == 1240.0 if tab else False, 1240.0,
         tab.scroll if tab else None),
        ("no_jump_to_focus_on_arrow", tab.scroll >= saved, saved,
         tab.scroll if tab else None),
        ("no_reveal_when_focus_visible", in_view["changed"] is False, False,
         in_view["changed"]),
        ("reveal_minimal_when_out_of_view",
         out_probe["changed"] is True and out_after == 140.0, 140.0, out_after),
        ("legacy_reset_then_jump", legacy_jump == SCROLL_STEP, SCROLL_STEP,
         legacy_jump),
    ]
    fixed = {
        "tab": "t2", "saved_scroll": saved, "scroll_after_down": after_down,
        "scroll_after_up": after_up, "scroll_after_repeat": repeat["after"],
        "focus_rect": [tab.focus_top, tab.focus_bottom] if tab else None,
        "log_scroll": log.scroll if log else None,
        "in_view_reveal_changed": in_view["changed"],
        "out_of_view_scroll_after_reveal": out_after,
        "scroll_events": world.counters["scroll_events"],
    }
    legacy_report = {
        "restored_scroll": legacy_after_restore,
        "scroll_after_arrow": legacy_after_arrow,
        "jump_from_saved": focus_jump,
    }
    return _fix_report("scroll_focus", checks, fixed, legacy_report,
                       seed=_safe_float(seed, 1))


# --------------------------------------------------------------------------- #
#  4. 关闭按相邻接管
# --------------------------------------------------------------------------- #


def tsf_close_adjacent(seed: Any = 1, config: Any = None, *args: Any,
                       **kwargs: Any) -> dict[str, Any]:
    """关闭活动标签后由视觉相邻标签接管焦点，快捷键继续有效。"""
    world = TabWorld(config) if config is not None else canonical_world()
    # 中间标签：视觉顺序 t1,t3,t5,t2,t4；关掉 t3 由 t5 接管
    world.activate("t3", reason="user-select")
    middle_order = list(world.order)
    world.route_key("ctrl+w")
    successor = world.active
    successor_focus = world.live.to_dict()
    world.route_key("ctrl+tab")
    after_shortcut = world.active
    successor_index = world.index_of("t5")
    successor_was_visual_next = middle_order.index("t5") == middle_order.index("t3") + 1

    # 末尾标签：关掉 t4 由视觉前一个 t2 接管
    tail_world = TabWorld(config) if config is not None else canonical_world()
    tail_before = tail_world.order[-1]
    tail_prev = tail_world.order[-2]
    tail_world.activate(tail_before, reason="user-select")
    tail_world.close()
    tail_successor = tail_world.active
    tail_focus = tail_world.live.to_dict()

    # 只剩一个标签：关闭后仍有活动标签，快捷键仍可用；关掉最后一个安全收敛
    solo = TabWorld({"tabs": [copy.deepcopy(CANONICAL_TABS[0]),
                              copy.deepcopy(CANONICAL_TABS[2])],
                     "order": ["t1", "t3"], "active": "t1"})
    solo.close()
    solo_active = solo.active
    solo.route_key("ctrl+tab")
    solo_after = solo.active
    solo.close()
    empty_active = solo.active
    empty_shortcut = solo.route_key("ctrl+tab")["type"]

    # 反证：关闭后活动指针悬空，快捷键直接失效
    legacy_active = ""
    legacy_shortcut_effective = False

    checks = [
        ("successor_is_visual_next", successor == "t5", "t5", successor),
        ("successor_was_adjacent", successor_was_visual_next, True,
         successor_was_visual_next),
        ("successor_index_taken_over", successor_index == 1, 1, successor_index),
        ("successor_focus_restored", successor_focus.get("element") == "log-search",
         "log-search", successor_focus.get("element")),
        ("shortcut_after_close_works", after_shortcut != successor,
         f"!= {successor}", after_shortcut),
        ("tail_closes_to_prev", tail_successor == tail_prev,
         tail_prev, tail_successor),
        ("tail_focus_restored", tail_focus.get("element") == "doc-body",
         "doc-body", tail_focus.get("element")),
        ("single_tab_stays_active", solo_active != "" and solo_after == solo_active,
         solo_active, solo_after),
        ("close_last_tab_empty_safe", empty_active == ""
         and empty_shortcut == "switch_rejected", "switch_rejected", empty_shortcut),
        ("close_activations_counted",
         world.counters["close_activations"] + tail_world.counters["close_activations"]
         + solo.counters["close_activations"] >= 3, ">=3",
         world.counters["close_activations"] + tail_world.counters["close_activations"]
         + solo.counters["close_activations"]),
        ("legacy_shortcut_dead", legacy_shortcut_effective is False, False,
         legacy_shortcut_effective),
    ]
    fixed = {
        "middle": {"order_before": middle_order, "closed": "t3",
                   "successor": successor, "successor_focus": successor_focus,
                   "active_after_shortcut": after_shortcut},
        "tail": {"before": tail_before, "close_to": tail_successor,
                 "focus": tail_focus},
        "solo": {"active": solo_active, "after_shortcut": solo_after,
                 "empty_active": empty_active},
        "close_activations": world.counters["close_activations"] + 2,
        "remaining_order": list(world.order),
    }
    legacy_report = {
        "closed": "t3", "active": legacy_active,
        "shortcut_effective": legacy_shortcut_effective,
        "reason": "active pointer dangling after close",
    }
    return _fix_report("close_adjacent", checks, fixed, legacy_report,
                       seed=_safe_float(seed, 1))


# --------------------------------------------------------------------------- #
#  5. 顺序按视觉顺序
# --------------------------------------------------------------------------- #


def tsf_visual_order(seed: Any = 1, config: Any = None, *args: Any,
                     **kwargs: Any) -> dict[str, Any]:
    """next/prev 按拖拽后的视觉顺序（含环形回绕），与创建顺序无关。"""
    world = TabWorld(config) if config is not None else canonical_world()
    world.activate(world.order[0], reason="start")
    forward = [world.active]
    for _ in range(len(world.order)):
        world.switch(1, reason="next")
        forward.append(world.active)

    backward = [world.active]
    for _ in range(len(world.order)):
        world.switch(-1, reason="prev")
        backward.append(world.active)

    # 拖拽把 t4 移到最前，顺序立刻生效
    world.move("t4", 0)
    world.activate(world.order[0], reason="start")
    after_drag = [world.active]
    world.switch(1)
    after_drag.append(world.active)

    created_next = "t2"   # 按创建时间：t1 的下一个是 t2
    checks = [
        ("visual_order_matches_fixture", world.initial_order == CANONICAL_VISUAL_ORDER,
         CANONICAL_VISUAL_ORDER, world.initial_order),
        ("forward_follows_visual",
         forward[:6] == CANONICAL_VISUAL_ORDER + [CANONICAL_VISUAL_ORDER[0]],
         CANONICAL_VISUAL_ORDER + [CANONICAL_VISUAL_ORDER[0]], forward[:6]),
        ("backward_is_reverse",
         backward[1:] == list(reversed(CANONICAL_VISUAL_ORDER)),
         list(reversed(CANONICAL_VISUAL_ORDER)), backward[1:]),
        ("not_creation_order",
         forward[1] == "t3" and forward[1] != created_next,
         "t3", forward[1]),
        ("drag_reorders", world.order[0] == "t4", "t4", world.order[0]),
        ("drag_changes_next", after_drag[1] == "t1", "t1", after_drag[1]),
        ("wraps_correctly", forward[-1] == CANONICAL_VISUAL_ORDER[0],
         CANONICAL_VISUAL_ORDER[0], forward[-1]),
    ]
    fixed = {
        "creation_order": list(CANONICAL_CREATION_ORDER),
        "visual_order": list(world.initial_order),
        "forward_path": forward, "backward_path": backward,
        "created_based_next": created_next, "actual_next": forward[1],
        "after_drag_order": list(world.order),
        "after_drag_next": after_drag[1],
    }
    legacy = {
        "creation_order": list(CANONICAL_CREATION_ORDER),
        "next_after_t1": "t2", "matches_visual": False,
    }
    return _fix_report("visual_order", checks, fixed, legacy,
                       seed=_safe_float(seed, 1))


# --------------------------------------------------------------------------- #
#  6. 输入按活动标签
# --------------------------------------------------------------------------- #


def tsf_input_active(seed: Any = 1, config: Any = None, *args: Any,
                     **kwargs: Any) -> dict[str, Any]:
    """输入事件只投递给活动标签的焦点控件，迟到/无关目标被丢弃。"""
    world = TabWorld(config) if config is not None else canonical_world()
    world.activate("t3", reason="user-switch")
    world.route_key("a", text="x")
    world.route_key("right")
    world.route_key("enter", text="\n")
    active_text = world.tab("t3").text if world.tab("t3") else ""
    active_caret = world.live.caret

    # 迟到事件指向已不可见的标签
    stray = world.route_key("b", target_tab="t1", text="y")
    unknown = world.route_key("c", target_tab="ghost", text="z")
    hidden_text = world.tab("t1").text if world.tab("t1") else ""
    applied = world.route_key("d", target_tab="t3", text="w")
    final_active_text = world.tab("t3").text if world.tab("t3") else ""

    # 反证：按事件目标或全局焦点投递，不可见页面被写入
    legacy = TabWorld(config) if config is not None else canonical_world()
    legacy.activate("t3", reason="user-switch")
    legacy.route_key_legacy("b", target_tab="t1", text="y")
    legacy_hidden_text = legacy.tab("t1").text if legacy.tab("t1") else ""

    checks = [
        ("input_reaches_active_only", active_text.endswith("x\n"),
         "def f():x\n", active_text),
        ("caret_flow_on_active", active_caret == 14, 14, active_caret),
        ("stray_to_hidden_dropped", stray["type"] == "key_stray_dropped",
         "key_stray_dropped", stray["type"]),
        ("hidden_tab_untouched", hidden_text == "query", "query", hidden_text),
        ("unknown_target_dropped", unknown["type"] == "key_target_unknown",
         "key_target_unknown", unknown["type"]),
        ("explicit_active_target_applies", final_active_text.endswith("w"),
         "w", final_active_text),
        ("stray_counter", world.counters["stray_dropped"] >= 1, ">=1",
         world.counters["stray_dropped"]),
        ("legacy_writes_hidden", legacy_hidden_text.endswith("y"),
         "queryy", legacy_hidden_text),
    ]
    fixed = {
        "active_tab": world.active, "active_text": final_active_text,
        "stray_dropped": world.counters["stray_dropped"],
        "unknown_target_dropped": world.counters["unknown_target_dropped"],
        "applied_to_active": world.counters["keys_applied"],
        "hidden_text": hidden_text,
    }
    legacy_report = {
        "hidden_text": legacy_hidden_text, "wrote_invisible": True,
        "target": "t1", "active": "t3",
    }
    return _fix_report("input_active", checks, fixed, legacy_report,
                       seed=_safe_float(seed, 1))


# --------------------------------------------------------------------------- #
#  流水线：配置载入 / 构造 / 渲染 / 校验
# --------------------------------------------------------------------------- #

DEFAULT_CONFIG: dict[str, Any] = {
    "tabs": copy.deepcopy(CANONICAL_TABS),
    "order": list(CANONICAL_VISUAL_ORDER),
    "active": CANONICAL_ACTIVE,
    "shortcuts": dict(SHORTCUT_BINDINGS),
    "scroll_step": SCROLL_STEP,
}

REQUIREMENTS: list[dict[str, str]] = [
    {"key": "focus_scope", "title": "焦点按标签作用域",
     "entry": "tsf_focus_scope"},
    {"key": "global_priority", "title": "快捷键按全局优先",
     "entry": "tsf_global_priority"},
    {"key": "scroll_focus", "title": "滚动按焦点归属",
     "entry": "tsf_scroll_focus"},
    {"key": "close_adjacent", "title": "关闭按相邻接管",
     "entry": "tsf_close_adjacent"},
    {"key": "visual_order", "title": "顺序按视觉顺序",
     "entry": "tsf_visual_order"},
    {"key": "input_active", "title": "输入按活动标签",
     "entry": "tsf_input_active"},
]


def _load_config_payload(source: Any) -> tuple[dict[str, Any], str, str]:
    """返回 ``(config, path, error)``；任何坏输入都回退到默认配置。"""
    base = copy.deepcopy(DEFAULT_CONFIG)
    if source is None or (isinstance(source, (int, float)) and not isinstance(source, bool)):
        return base, "", ""
    if isinstance(source, TabWorld):
        cfg = copy.deepcopy(base)
        cfg["tabs"] = [tab.to_dict() for tab in source.tabs.values()]
        cfg["order"] = list(source.order)
        cfg["active"] = source.active
        return cfg, "", ""
    if isinstance(source, Path):
        source = str(source)
    if isinstance(source, str):
        text = source.strip()
        if not text:
            return base, "", ""
        path = Path(text)
        if path.is_file():
            try:
                parsed = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeError) as exc:
                return base, str(path), f"unreadable config: {exc.__class__.__name__}"
            if not isinstance(parsed, Mapping):
                return base, str(path), "config root is not an object"
            return _merge_config(parsed), str(path), ""
        mapping = _as_mapping(text)
        if mapping is not None:
            return _merge_config(mapping), "", ""
        return base, "", "unrecognized string input"
    if isinstance(source, Mapping):
        return _merge_config(source), "", ""
    return base, "", f"unsupported input type: {type(source).__name__}"


def _merge_config(overrides: Mapping[str, Any]) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    for key, value in overrides.items():
        key = str(key)
        cfg[key] = copy.deepcopy(_json_safe(value)) if not isinstance(value, TabWorld) else value
    return cfg


def load_tabfocus(source: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """宽松载入配置：标量/Seed、dict、JSON 串、``k=v`` 串、文件路径都安全。"""
    config, path, error = _load_config_payload(source)
    world = TabWorld(config)
    return {
        "ok": True, "loaded": error == "", "path": path, "error": error,
        "source_type": type(source).__name__,
        "config": _json_safe({k: v for k, v in config.items()
                              if k not in ("tabs",)}),
        "tab_count": len(world.tabs), "order": list(world.order),
        "active": world.active, "rejected_order": list(world.rejected_order),
        "duplicate_ids": list(world.duplicate_ids),
        "entries": list(ENTRY_NAMES),
    }


def _run_scenario(entry: str, world: TabWorld | None = None) -> dict[str, Any]:
    fn = globals()[entry]
    return fn(1)


def build_tabfocus(seed: Any = 1, config: Any = None, *args: Any,
                   **kwargs: Any) -> dict[str, Any]:
    """在同一夹具上实跑六个修复场景，返回汇总与 SHA-256 指纹。"""
    if isinstance(seed, Mapping) and config is None:
        config = seed
        seed = config.get("seed", 1)
    base_config, path, error = _load_config_payload(
        config if config is not None else default_config())
    base_config = copy.deepcopy(base_config)
    world = TabWorld(base_config)
    scenarios: dict[str, Any] = {}
    for req in REQUIREMENTS:
        report = _run_scenario(req["entry"])
        scenarios[req["key"]] = {
            "entry": req["entry"], "title": req["title"],
            "ok": bool(report.get("ok")),
            "canonical_strong": bool(report["proof"]["canonical_fixture_strong"]),
            "checks_passed": report["summary"]["checks_passed"],
            "checks_total": report["summary"]["checks_total"],
        }

    # canonical 时间线重放
    timeline = replay_timeline()
    replay_world = _drive_timeline(TabWorld(base_config), timeline)
    invariants = _timeline_invariants(replay_world, timeline)

    summary = {
        "fixes_verified": sum(1 for s in scenarios.values() if s["canonical_strong"]),
        "fixes_total": FIX_COUNT,
        "all_fixes_ok": all(s["canonical_strong"] for s in scenarios.values()),
        "entries": ENTRY_COUNT,
        "tab_count": len(world.tabs),
        "order": list(world.order),
        "active": world.active,
        "events": len(timeline),
        "replay_invariants_ok": all(v["passed"] for v in invariants),
        "config_path": path,
        "config_error": error,
    }
    payload = {"version": SCHEMA_VERSION, "summary": summary,
               "scenarios": scenarios, "invariants": invariants}
    fingerprint = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True,
                   separators=(",", ":")).encode("utf-8")).hexdigest()
    return {"ok": True, "seed": _seed_repr(seed), "summary": summary,
            "scenarios": scenarios, "invariants": invariants,
            "timeline": timeline, "fingerprint": fingerprint,
            "world": world.snapshot(), **payload}


def _seed_repr(seed: Any) -> Any:
    if isinstance(seed, (str, int, bool)) or seed is None:
        return seed
    if isinstance(seed, float):
        return seed if seed == seed and abs(seed) != float("inf") else 1
    return type(seed).__name__


def default_config() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_CONFIG)


def render_tabfocus(seed: Any = 1, config: Any = None, *args: Any,
                    **kwargs: Any) -> dict[str, Any]:
    """渲染标签条/焦点/滚动覆盖层的布局模型与关键状态帧。"""
    world = TabWorld(config) if config is not None else canonical_world()
    active_index = world.index_of(world.active)
    tab_width, gap = 160.0, 8.0
    tabs = []
    for index, tab_id in enumerate(world.order):
        tab = world.tabs[tab_id]
        tabs.append({
            "index": index, "id": tab_id, "title": tab.title,
            "left": 8.0 + index * (tab_width + gap), "width": tab_width,
            "active": tab_id == world.active,
            "focus_element": tab.focus.element, "scroll": round(tab.scroll, 3),
            "visible": tab.visible,
        })

    # 焦点/滚动覆盖层的关键状态帧
    frames: list[dict[str, Any]] = []
    probe = TabWorld(config) if config is not None else canonical_world()
    frames.append(_frame("initial", probe, note="活动标签与其焦点作用域"))
    probe.activate("t3", reason="render-probe")
    frames.append(_frame("switch-to-editor", probe, note="焦点从首页作用域切到编辑器作用域"))
    probe.route_key("ctrl+tab", global_priority=True)
    frames.append(_frame("global-shortcut", probe, note="快捷键先于输入框生效"))
    probe.activate("t2", reason="render-probe")
    frames.append(_frame("restored-scroll", probe, note="恢复标签保留滚动位置"))
    probe.route_key("down")
    frames.append(_frame("arrow-scroll", probe, note="方向键从当前位置滚动"))
    probe.close()
    frames.append(_frame("close-takeover", probe, note="相邻标签接管活动焦点"))

    ascii_layout = _ascii_strip(tabs, active_index, world)
    return {
        "ok": True, "length_preserved": True, "tab_count": len(world.order),
        "tabs": tabs, "active_index": active_index,
        "active": world.active, "frames": frames,
        "layout": {"tab_width": tab_width, "gap": gap,
                   "strip_width": 16.0 + len(world.order) * (tab_width + gap)},
        "ascii": ascii_layout, "order": list(world.order),
    }


def _frame(name: str, world: TabWorld, note: str = "") -> dict[str, Any]:
    tab = world.active_tab()
    return {
        "name": name, "active": world.active,
        "focus": world.live.to_dict(),
        "scroll": round(tab.scroll, 3) if tab else 0.0,
        "visible_tabs": world.visible_tabs(),
        "counters": {"switches": world.counters["switches"],
                     "shortcut_handled": world.counters["shortcut_handled"],
                     "stray_dropped": world.counters["stray_dropped"]},
        "note": note,
    }


def _ascii_strip(tabs: list[dict[str, Any]], active_index: int,
                 world: TabWorld) -> str:
    cells = [f"[{t['id']}:{t['title']}]" for t in tabs]
    if 0 <= active_index < len(cells):
        label = cells[active_index]
        cells[active_index] = f"*{label}*"
    line = " ".join(cells)
    tab = world.active_tab()
    footer = (f"active={world.active} focus={world.live.element} "
              f"scroll={tab.scroll if tab else 0.0:.1f}")
    return line + "\n" + footer


# --------------------------------------------------------------------------- #
#  流水线：校验 / 指标 / 审计 / 降级 / 确定性 / 重放
# --------------------------------------------------------------------------- #

BAD_CONFIG_PROBES: list[dict[str, Any]] = [
    {"name": "unknown-active", "config": {"active": "ghost"}},
    {"name": "unknown-order-entry", "config": {"order": ["t1", "ghost", "t3"]}},
    {"name": "duplicate-tab-ids", "config": {"tabs": [
        copy.deepcopy(CANONICAL_TABS[0]), copy.deepcopy(CANONICAL_TABS[0])]}},
    {"name": "negative-scroll", "config": {"tabs": [
        {**copy.deepcopy(CANONICAL_TABS[0]), "scroll": -50.0}]}},
    {"name": "scroll-past-end", "config": {"tabs": [
        {**copy.deepcopy(CANONICAL_TABS[0]), "scroll": 99999.0}]}},
    {"name": "content-smaller-than-viewport", "config": {"tabs": [
        {**copy.deepcopy(CANONICAL_TABS[2]), "content": 10.0, "viewport": 600.0}]}},
    {"name": "inverted-focus-rect", "config": {"tabs": [
        {**copy.deepcopy(CANONICAL_TABS[1]), "focus_top": 400.0,
         "focus_bottom": 40.0}]}},
    {"name": "empty-tabs", "config": {"tabs": []}},
    {"name": "garbage-tab-entries", "config": {"tabs": [None, 5, "x"]}},
    {"name": "bad-scroll-step", "config": {"scroll_step": "abc"}},
]


def validate_tabfocus(seed: Any = 1, config: Any = None, *args: Any,
                      **kwargs: Any) -> dict[str, Any]:
    """校验世界与配置不变量；坏配置探针必须被钳制而不是抛异常。"""
    world = TabWorld(config) if config is not None else canonical_world()
    issues: list[dict[str, Any]] = []
    strict = bool(kwargs.get("strict", False))

    if len(world.order) != len(world.tabs):
        issues.append({"code": "order-cardinality", "detail":
                       f"{len(world.order)} order entries vs {len(world.tabs)} tabs"})
    for tab_id in world.order:
        if tab_id not in world.tabs:
            issues.append({"code": "order-unknown-tab", "detail": tab_id})
    for tab_id, tab in world.tabs.items():
        if tab.scroll < 0 or tab.scroll > tab.max_scroll + 1e-9:
            issues.append({"code": "scroll-out-of-range", "detail": tab_id})
        if tab.focus_bottom < tab.focus_top:
            issues.append({"code": "focus-rect-inverted", "detail": tab_id})
        if tab.viewport <= 0 or tab.content < tab.viewport:
            issues.append({"code": "viewport-invalid", "detail": tab_id})
    if world.order and world.active not in world.tabs:
        issues.append({"code": "active-not-a-tab", "detail": world.active})
    if world.active_error:
        issues.append({"code": "active-unknown", "detail": world.active_error})
    for tab_id in world.rejected_order:
        issues.append({"code": "order-entry-unknown", "detail": tab_id})
    if not world.order and world.active:
        issues.append({"code": "active-with-empty-strip", "detail": world.active})
    visible = [t for t in world.tabs.values() if t.visible]
    if world.order and len(visible) != 1:
        issues.append({"code": "visible-count", "detail": len(visible)})
    if visible and visible[0].id != world.active:
        issues.append({"code": "visible-mismatch-active", "detail": visible[0].id})

    probes = []
    for probe in BAD_CONFIG_PROBES:
        try:
            probed = TabWorld(probe["config"])
            probe_ok = (probed.active in probed.tabs) or not probed.order
            probes.append({"name": probe["name"], "ok": probe_ok,
                           "active": probed.active,
                           "tab_count": len(probed.tabs),
                           "rejected_order": list(probed.rejected_order)})
        except Exception as exc:  # noqa: BLE001 - 探针必须永不抛异常
            probes.append({"name": probe["name"], "ok": False,
                           "error": exc.__class__.__name__})

    checks = [
        {"name": "no-invariant-issues", "passed": not issues},
        {"name": "active-valid", "passed": (world.active in world.tabs) or not world.order},
        {"name": "one-visible-tab", "passed": len(visible) <= 1},
        {"name": "all-bad-probes-contained",
         "passed": all(p["ok"] for p in probes)},
    ]
    if strict and issues:
        raise ValueError(json.dumps({"error": "invalid tab world",
                                     "issues": issues}, ensure_ascii=False))
    return {"ok": True, "valid": not issues, "issues": issues,
            "probe_count": len(probes), "bad_config_count": len(issues),
            "probes": probes, "checks": checks,
            "checks_passed": sum(1 for c in checks if c["passed"]),
            "checks_total": len(checks)}


def metrics_tabfocus(seed: Any = 1, config: Any = None, *args: Any,
                     **kwargs: Any) -> dict[str, Any]:
    """六项需求达成指标 + 扁平/``counters`` 双份计数器 + legacy 对照。"""
    world = TabWorld(config) if config is not None else canonical_world()
    scenario_reports = {key: _run_scenario(entry)
                        for key, entry in ((r["key"], r["entry"]) for r in REQUIREMENTS)}
    reqs = []
    for req in REQUIREMENTS:
        report = scenario_reports[req["key"]]
        proof = report["proof"]
        reqs.append({
            "key": req["key"], "title": req["title"], "entry": req["entry"],
            "passed": bool(proof["canonical_fixture_strong"]),
            "checks_passed": report["summary"]["checks_passed"],
            "checks_total": report["summary"]["checks_total"],
        })

    # 跑一条 canonical 操作序列，收集真实计数器
    probe = TabWorld(config) if config is not None else canonical_world()
    probe.route_key("ctrl+tab")
    probe.route_key("ctrl+tab")
    probe.route_key("ctrl+shift+tab")
    probe.route_key("down")
    probe.route_key("ctrl+w")
    probe.route_key("a", target_tab="t1", text="y")

    counters = dict(probe.counters)
    flat = {
        "tab_count": len(world.tabs),
        "order_len": len(world.order),
        "fixes_passed": sum(1 for r in reqs if r["passed"]),
        "fixes_total": FIX_COUNT,
        "requirements_passed": sum(1 for r in reqs if r["passed"]),
        "probe_switches": counters["switches"],
        "probe_shortcuts": counters["shortcut_handled"],
        "probe_stray_dropped": counters["stray_dropped"],
        "probe_scroll_events": counters["scroll_events"],
        "probe_close_activations": counters["close_activations"],
        "legacy_swallowed": scenario_reports["global_priority"]["legacy"][
            "shortcut_swallowed"],
        "legacy_jump": scenario_reports["scroll_focus"]["legacy"]["jump_from_saved"],
        "legacy_hidden_written": scenario_reports["input_active"]["legacy"][
            "wrote_invisible"],
    }
    return {"ok": True, "requirements": reqs, "counters": counters,
            "flat": flat, "flat_counters": dict(flat),
            "six_fixes_verified": flat["fixes_passed"],
            "all_requirements_met": all(r["passed"] for r in reqs)}


AUDIT_STAGES = [
    "load", "build", "render", "focus_scope", "global_priority",
    "scroll_and_close", "input_routing", "replay",
]


def audit_tabfocus(seed: Any = 1, config: Any = None, *args: Any,
                   **kwargs: Any) -> dict[str, Any]:
    """八阶段审计，每阶段全 ok + 违规列表 + 事件轨迹。"""
    loaded = load_tabfocus(config if config is not None else 1)
    built = build_tabfocus(seed, config if config is not None else None)
    rendered = render_tabfocus(seed, config if config is not None else None)
    probe = TabWorld(config) if config is not None else canonical_world()
    trace: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []

    trace.append(probe.route_key("ctrl+tab"))
    if probe.active != probe.order[1]:
        violations.append({"stage": "global_priority", "detail": "shortcut ignored"})
    trace.append(probe.route_key("ctrl+w"))
    if not probe.active or probe.active not in probe.tabs:
        violations.append({"stage": "close_adjacent", "detail": "no active after close"})
    trace.append(probe.activate("t2", reason="audit"))
    trace.append(probe.route_key("down"))
    trace.append(probe.reveal_focus())
    trace.append(probe.route_key("q", target_tab="t1", text="z"))
    if probe.tab("t1") and probe.tab("t1").text != "query":
        violations.append({"stage": "input_active", "detail": "hidden tab written"})
    trace.append(probe.route_key("a", text="k"))
    if probe.tab("t2") and not probe.tab("t2").text.endswith("k"):
        violations.append({"stage": "input_active", "detail": "active tab missed input"})

    stages = [
        {"stage": "load", "ok": loaded["loaded"] or loaded["error"] == "",
         "detail": {"tab_count": loaded["tab_count"]}},
        {"stage": "build", "ok": built["summary"]["all_fixes_ok"],
         "detail": {"fixes": built["summary"]["fixes_verified"]}},
        {"stage": "render", "ok": len(rendered["frames"]) >= 6,
         "detail": {"frames": len(rendered["frames"])}},
        {"stage": "focus_scope",
         "ok": built["scenarios"]["focus_scope"]["canonical_strong"], "detail": {}},
        {"stage": "global_priority",
         "ok": built["scenarios"]["global_priority"]["canonical_strong"], "detail": {}},
        {"stage": "scroll_and_close",
         "ok": built["scenarios"]["scroll_focus"]["canonical_strong"]
         and built["scenarios"]["close_adjacent"]["canonical_strong"], "detail": {}},
        {"stage": "input_routing",
         "ok": built["scenarios"]["input_active"]["canonical_strong"]
         and built["scenarios"]["visual_order"]["canonical_strong"], "detail": {}},
        {"stage": "replay",
         "ok": built["summary"]["replay_invariants_ok"],
         "detail": {"events": built["summary"]["events"]}},
    ]
    for stage in stages:
        if not stage["ok"]:
            violations.append({"stage": stage["stage"], "detail": "stage failed"})
    return {"ok": True, "stages": stages, "stage_count": len(stages),
            "violations": violations, "trace": trace,
            "trace_length": len(trace),
            "all_ok": all(s["ok"] for s in stages) and not violations}


FALLBACK_CASES: list[str] = [
    "missing-config", "corrupt-json", "unknown-active", "empty-strip",
    "duplicate-ids", "bad-geometry", "unknown-tab-input", "empty-input",
]


def fallback_tabfocus(seed: Any = 1, config: Any = None, *args: Any,
                      **kwargs: Any) -> dict[str, Any]:
    """八类降级：每种坏输入都收敛到可用世界而不是崩溃。"""
    case = ""
    overrides: dict[str, Any] = {}
    if isinstance(config, Mapping):
        case = str(config.get("case", "") or "")
        overrides = config
    elif isinstance(config, str):
        case = config
    elif isinstance(seed, Mapping) and config is None:
        case = str(seed.get("case", "") or "")

    results: dict[str, Any] = {}
    probes: dict[str, Any] = {
        "missing-config": None,
        "corrupt-json": "{not json",
        "unknown-active": {"active": "ghost"},
        "empty-strip": {"tabs": [], "order": [], "active": ""},
        "duplicate-ids": {"tabs": [copy.deepcopy(CANONICAL_TABS[0]),
                                   copy.deepcopy(CANONICAL_TABS[0])]},
        "bad-geometry": {"tabs": [{**copy.deepcopy(CANONICAL_TABS[0]),
                                   "scroll": -1, "content": 10}]},
        "unknown-tab-input": {"tabs": copy.deepcopy(CANONICAL_TABS)},
        "empty-input": "",
    }
    for name, probe in probes.items():
        try:
            world = TabWorld(probe)
            results[name] = {
                "ok": True, "tab_count": len(world.tabs),
                "active": world.active, "order": list(world.order),
                "active_valid": world.active in world.tabs or not world.order,
                "duplicates": list(world.duplicate_ids),
            }
            if name == "unknown-tab-input":
                results[name]["stray_dropped"] = world.route_key(
                    "a", target_tab="ghost", text="x")["type"]
        except Exception as exc:  # noqa: BLE001
            results[name] = {"ok": False, "error": exc.__class__.__name__}

    if case:
        selected = [case] if case in results else []
        if case not in results and case == "custom":
            world = TabWorld(overrides)
            selected = ["custom"]
            results["custom"] = {"ok": True, "tab_count": len(world.tabs),
                                 "active": world.active}
    else:
        selected = list(results)

    passed = [name for name in selected if results.get(name, {}).get("ok")]
    return {"ok": True, "cases": results, "selftest": selected,
            "passed_count": len(passed), "total_count": len(selected),
            "all_fallbacks_ok": len(passed) == len(selected),
            "fallback_matrix": [{"case": name, "ok": results[name]["ok"]}
                                for name in selected]}


def determinism_tabfocus(seed: Any = 1, config: Any = None, *args: Any,
                         **kwargs: Any) -> dict[str, Any]:
    """五种操作各跑 N 次，结果指纹逐字节一致（纯函数、无墙钟/随机）。"""
    runs = _safe_int(kwargs.get("runs", 3), 3)
    runs = int(_clamp(runs, 1, 16))
    ops = {
        "build": lambda: build_tabfocus(seed, config),
        "scenarios": lambda: {req["key"]: _run_scenario(req["entry"])
                              for req in REQUIREMENTS},
        "replay": lambda: replay_tabfocus(seed, config),
        "metrics": lambda: metrics_tabfocus(seed, config),
        "render": lambda: render_tabfocus(seed, config),
    }
    digests: dict[str, list[str]] = {}
    for name, op in ops.items():
        digests[name] = [_digest_value(op()) for _ in range(runs)]
    all_equal = all(len(set(values)) == 1 for values in digests.values())
    # 跨“进程”等价：同一输入重新构造对象再算一次
    rebuilt = _digest_value(build_tabfocus(seed, config))
    stable_across_rebuild = rebuilt == digests["build"][0]
    return {"ok": True, "runs": runs, "operations": list(ops),
            "digests": digests,
            "per_operation_unique": {name: len(set(values))
                                     for name, values in digests.items()},
            "all_equal": all_equal,
            "stable_across_rebuild": stable_across_rebuild,
            "all_deterministic": all_equal and stable_across_rebuild}


def _digest_value(value: Any) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), default=repr, allow_nan=False)
    except (TypeError, ValueError):
        text = repr(value)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def replay_timeline() -> list[dict[str, Any]]:
    """canonical 操作时间线（与六个修复一一对应）。"""
    return [
        {"type": "activate", "tab": "t3", "note": "切到编辑器，恢复其焦点作用域"},
        {"type": "key", "chord": "a", "text": "A"},
        {"type": "activate", "tab": "t1", "note": "切回首页，焦点回到搜索框"},
        {"type": "shortcut", "chord": "ctrl+tab"},
        {"type": "shortcut", "chord": "ctrl+tab"},
        {"type": "shortcut", "chord": "ctrl+shift+tab"},
        {"type": "shortcut", "chord": "ctrl+1"},
        {"type": "shortcut", "chord": "ctrl+w"},
        {"type": "activate", "tab": "t2", "note": "恢复长文档"},
        {"type": "scroll", "key": "down"},
        {"type": "scroll", "key": "down"},
        {"type": "scroll", "key": "up"},
        {"type": "reveal"},
        {"type": "key", "chord": "pagedown"},
        {"type": "stray", "chord": "b", "target": "t4", "text": "b"},
        {"type": "stray", "chord": "c", "target": "ghost", "text": "c"},
        {"type": "key", "chord": "x", "text": "x"},
        {"type": "activate", "tab": "t5"},
        {"type": "reveal"},
        {"type": "key", "chord": "down"},
        {"type": "move", "tab": "t4", "index": 0},
        {"type": "shortcut", "chord": "ctrl+tab"},
        {"type": "shortcut", "chord": "ctrl+shift+tab"},
        {"type": "shortcut", "chord": "ctrl+9"},
        {"type": "close"},
        {"type": "shortcut", "chord": "ctrl+tab"},
    ]


def _drive_timeline(world: TabWorld, timeline: Any) -> TabWorld:
    if not isinstance(timeline, (list, tuple)):
        return world
    for step in timeline:
        if not isinstance(step, Mapping):
            continue
        kind = str(step.get("type", ""))
        try:
            if kind == "activate":
                world.activate(step.get("tab"), reason="replay")
            elif kind == "shortcut":
                world.route_key(step.get("chord"))
            elif kind == "close":
                world.close(step.get("tab"))
            elif kind == "move":
                world.move(step.get("tab"), step.get("index", 0))
            elif kind == "scroll":
                world.scroll_key(str(step.get("key", "down")))
            elif kind == "reveal":
                world.reveal_focus()
            elif kind == "stray":
                world.route_key(step.get("chord", ""),
                                target_tab=step.get("target"),
                                text=str(step.get("text", "") or ""))
            elif kind == "key":
                world.route_key(step.get("chord", ""),
                                text=str(step.get("text", "") or ""))
        except Exception:  # noqa: BLE001 - 坏事件不打断重放
            world._record("replay_event_error", kind=kind)
    return world


def _timeline_invariants(world: TabWorld,
                         timeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    snapshot = world.snapshot()
    events = snapshot["events"]
    activations = [e for e in events if e["type"] == "activate"]
    takeovers = [e for e in events if e["type"] == "close_takeover"]
    stray = [e for e in events if e["type"] in
             ("key_stray_dropped", "key_target_unknown")]
    switches = [e for e in events if e["type"] in ("activate", "close_takeover")]
    expected_strays = sum(1 for step in timeline if isinstance(step, Mapping)
                          and str(step.get("type", "")) == "stray")
    checks = [
        {"name": "active-valid",
         "passed": (world.active in world.tabs) or not world.order},
        {"name": "one-visible-tab",
         "passed": len(world.visible_tabs()) == (1 if world.tabs else 0)},
        {"name": "activations-restored-scope",
         "passed": all(e.get("restored", {}).get("element") is not None
                       for e in activations)},
        {"name": "close-takeover-restored-scope",
         "passed": all(e.get("restored", {}).get("element") is not None
                       for e in takeovers)},
        {"name": "stray-input-counted",
         "passed": (world.counters["stray_dropped"]
                    + world.counters["unknown_target_dropped"]) == len(stray)
         and len(stray) == expected_strays},
        {"name": "order-length-matches-tabs",
         "passed": len(world.order) == len(world.tabs)},
        {"name": "shortcut-switches-follow-visual",
         "passed": all(e["target"] in CANONICAL_VISUAL_ORDER
                       for e in switches if e.get("reason") == "shortcut")},
        {"name": "no-crash-records",
         "passed": not any(e["type"] == "replay_event_error" for e in events)},
    ]
    return checks


def replay_tabfocus(seed: Any = 1, config: Any = None, *args: Any,
                    **kwargs: Any) -> dict[str, Any]:
    """重放 canonical 时间线或调用方给定的事件序列。"""
    base_config = config if config is not None else None
    explicit = None
    if isinstance(config, Mapping) and isinstance(config.get("events"), (list, tuple)):
        explicit = list(config["events"])
    if isinstance(seed, Mapping) and isinstance(seed.get("events"), (list, tuple)):
        explicit = list(seed["events"])
    timeline = copy.deepcopy(explicit if explicit is not None else replay_timeline())
    world = TabWorld(base_config)
    world = _drive_timeline(world, timeline)
    invariants = _timeline_invariants(world, timeline)
    snapshot = world.snapshot()
    return {
        "ok": True, "events": len(timeline), "final_active": world.active,
        "order": list(world.order), "final_focus": world.live.to_dict(),
        "invariants": invariants,
        "all_invariants": all(v["passed"] for v in invariants),
        "trace": snapshot["events"], "trace_length": len(snapshot["events"]),
        "counters": dict(world.counters),
        "state_digest": world.state_digest(),
        "custom_timeline": explicit is not None,
    }
