#!/usr/bin/env python3
"""pairwise-tab-shortcut-focus 独立自检（纯标准库，可在 ``python3 -I`` 下运行）。

用法：
    python3 -I verify_behaviors.py      # 全部检查，退出码 0 表示 ALL PASS

不依赖 pytest，不写文件；只 import 仓库内 ``desktop.tabfocus``。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import desktop.tabfocus as m  # noqa: E402

checks: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    checks.append((name, bool(condition), detail))


def main() -> int:
    # ---- 契约：15 个入口都可调用且 JSON 安全 -----------------------------
    for name in m.ENTRY_NAMES:
        try:
            result = getattr(m, name)(1)
            json.dumps(result, ensure_ascii=False, allow_nan=False)
            check(f"entry:{name}", isinstance(result, dict) and result.get("ok") is True)
        except Exception as exc:  # noqa: BLE001
            check(f"entry:{name}", False, exc.__class__.__name__)

    # ---- 六个修复场景 ---------------------------------------------------
    for name in m.FIX_ENTRIES:
        report = getattr(m, name)(1)
        proof = report["proof"]
        check(f"fix:{name}:strong", proof["canonical_fixture_strong"],
              f"{report['summary']['checks_passed']}/{report['summary']['checks_total']}")
        for row in proof["checks"]:
            check(f"fix:{name}:{row['name']}", row["passed"],
                  f"exp={row['expected']!r} act={row['actual']!r}")

    # ---- 1. 焦点按标签作用域 -------------------------------------------
    world = m.make_world()
    check("focus:initial-scope", world.live.element == "search-input")
    world.activate("t3")
    check("focus:switched-scope", world.live.element == "code-editor")
    world.live.caret = 30
    world.activate("t1")
    check("focus:saved-on-leave", world.tab("t3").focus.caret == 30)
    world.activate("t3")
    check("focus:restored-on-return", world.live.caret == 30)
    leaks = sum(1 for tid, tab in world.tabs.items()
                if tid != world.active and tab.focus.element == world.live.element)
    check("focus:no-leak", leaks == 0)

    # ---- 2. 快捷键按全局优先 -------------------------------------------
    check("shortcut:normalize", m.normalize_chord("CTRL + SHIFT + TAB") == "ctrl+shift+tab")
    check("shortcut:binding", m.resolve_shortcut("Ctrl+Tab") == "next")
    check("shortcut:close-binding", m.resolve_shortcut("ctrl+w") == "close")
    world = m.make_world()
    world.activate("t3")
    start = world.counters["switches"]
    for _ in range(6):
        world.route_key("ctrl+tab")
    check("shortcut:rapid-burst", world.counters["switches"] - start == 6,
          str(world.counters["switches"] - start))
    world.activate("t3")
    before = world.tab("t3").text
    world.route_key("Tab", text="\t")
    check("shortcut:plain-tab-local", world.tab("t3").text == before + "\t")

    # ---- 3. 滚动按焦点归属 ---------------------------------------------
    world = m.make_world()
    world.activate("t2")
    check("scroll:restored", world.tab("t2").scroll == 1200.0)
    world.route_key("down")
    check("scroll:from-current", world.tab("t2").scroll == 1240.0)
    world.route_key("up")
    check("scroll:back-one-step", world.tab("t2").scroll == 1200.0)
    world.scroll_by(-world.tab("t2").scroll)
    world.route_key("down")
    world.route_key("down")
    check("scroll:no-jump-to-focus", world.tab("t2").scroll == 80.0,
          str(world.tab("t2").scroll))

    # ---- 4. 关闭按相邻接管 ---------------------------------------------
    world = m.make_world()
    world.activate("t3")
    world.route_key("ctrl+w")
    check("close:visual-next", world.active == "t5", world.active)
    check("close:focus-taken-over", world.live.element == "log-search")
    world = m.make_world()
    world.activate(world.order[-1])
    world.close()
    check("close:tail-to-prev", world.active == "t2", world.active)
    world = m.make_world()
    while world.order:
        world.close()
    check("close:empty-safe", world.active == "")

    # ---- 5. 顺序按视觉顺序 ---------------------------------------------
    world = m.make_world()
    path = [world.active]
    for _ in range(len(world.order)):
        world.switch(1)
        path.append(world.active)
    check("order:forward-visual", path == m.CANONICAL_VISUAL_ORDER
          + [m.CANONICAL_VISUAL_ORDER[0]], str(path))
    check("order:differs-from-creation",
          m.CANONICAL_CREATION_ORDER != m.CANONICAL_VISUAL_ORDER)
    world.move("t4", 0)
    check("order:drag-applies", world.order[0] == "t4")

    # ---- 6. 输入按活动标签 ---------------------------------------------
    world = m.make_world()
    world.activate("t3")
    hidden_before = world.tab("t1").text
    event = world.route_key("b", target_tab="t1", text="y")
    check("input:stray-dropped", event["type"] == "key_stray_dropped")
    check("input:hidden-untouched", world.tab("t1").text == hidden_before)
    world.route_key("a", text="x")
    check("input:active-receives", world.tab("t3").text.endswith("x"))

    # ---- 流水线 ---------------------------------------------------------
    build = m.build_tabfocus(1)
    check("pipeline:build-six", build["summary"]["fixes_verified"] == 6)
    check("pipeline:build-replay", build["summary"]["replay_invariants_ok"])
    check("pipeline:build-stable", build["fingerprint"] == m.build_tabfocus(1)["fingerprint"])
    validate = m.validate_tabfocus(1)
    check("pipeline:validate", validate["valid"] and validate["issues"] == [])
    check("pipeline:validate-probes", all(p["ok"] for p in validate["probes"]))
    audit = m.audit_tabfocus(1)
    check("pipeline:audit", audit["all_ok"] and audit["violations"] == [])
    check("pipeline:audit-stages", audit["stage_count"] == 8)
    metrics = m.metrics_tabfocus(1)
    check("pipeline:metrics", metrics["six_fixes_verified"] == 6)
    check("pipeline:metrics-dual", metrics["flat"] == metrics["flat_counters"])
    fallback = m.fallback_tabfocus(1)
    check("pipeline:fallback", fallback["all_fallbacks_ok"])
    determinism = m.determinism_tabfocus(1, runs=3)
    check("pipeline:determinism", determinism["all_deterministic"])
    replay = m.replay_tabfocus(1)
    check("pipeline:replay", replay["all_invariants"])
    render = m.render_tabfocus(1)
    check("pipeline:render", len(render["tabs"]) == 5 and len(render["frames"]) >= 6)
    load = m.load_tabfocus(1)
    check("pipeline:load", load["tab_count"] == 5)

    # ---- 畸形输入韧性 ---------------------------------------------------
    garbage = [None, object(), [1, 2, 3], -5, {"x": [None, 1, object()]},
               "garbage;k=v", "", {"tabs": [{"left": 100}, {"id": None}]},
               {"events": [{"type": "frobnicate"}, None]}, float("nan")]
    for name in m.ENTRY_NAMES:
        for index, item in enumerate(garbage):
            try:
                result = getattr(m, name)(item)
                json.dumps(result, ensure_ascii=False, allow_nan=False)
                ok = isinstance(result, dict)
            except Exception:  # noqa: BLE001
                ok = False
            check(f"robust:{name}:{index}", ok)

    # ---- 输出 -----------------------------------------------------------
    failed = [row for row in checks if not row[1]]
    for name, ok, detail in checks:
        if not ok:
            print(f"FAIL  {name}  {detail}")
    print(f"\n{len(checks)} checks, {len(failed)} failures")
    if failed:
        print("FAILURES")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
