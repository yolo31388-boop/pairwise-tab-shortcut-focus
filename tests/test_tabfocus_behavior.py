"""六项修复的深度行为测试（契约测试之外的语义验证）。

仓库自带的 ``test_tabfocus.py`` 只做 15 个 ``fn(1) is not None`` 契约检查；
本文件对六条修复方针与九条流水线入口做属性级断言，任何一条回退都会失败。
"""

from __future__ import annotations

import json

import pytest

import desktop.tabfocus as mod
from desktop.tabfocus import (
    CANONICAL_CREATION_ORDER,
    CANONICAL_VISUAL_ORDER,
    ENTRY_NAMES,
    FIX_ENTRIES,
    FocusState,
    TabWorld,
    make_world,
    normalize_chord,
    replay_timeline,
    resolve_shortcut,
)


# ---------------------------------------------------------------------------
# 0. 契约与健壮性
# ---------------------------------------------------------------------------

GARBAGE = [None, object(), [1, 2, 3], -5, {"x": [None, 1, object()]},
           "garbage;k=v", "", {"tabs": [{"left": 100}, {"id": None}]},
           {"events": [{"type": "frobnicate"}, None]}, float("nan")]


@pytest.mark.parametrize("name", ENTRY_NAMES)
def test_all_entries_ok_and_json_safe(name):
    result = getattr(mod, name)(1)
    assert isinstance(result, dict)
    assert result.get("ok") is True
    json.dumps(result, ensure_ascii=False, allow_nan=False)


@pytest.mark.parametrize("name", ENTRY_NAMES)
@pytest.mark.parametrize("garbage", GARBAGE)
def test_all_entries_tolerate_garbage(name, garbage):
    result = getattr(mod, name)(garbage)
    assert isinstance(result, dict)
    json.dumps(result, ensure_ascii=False, allow_nan=False)


@pytest.mark.parametrize("seed", [1, 2, 3, 7, 42, 0, -9, "x"])
def test_six_scenarios_stable_across_seeds(seed):
    for name in FIX_ENTRIES:
        report = getattr(mod, name)(seed)
        assert report["ok"] is True
        assert report["proof"]["canonical_fixture_strong"] is True
        assert report["summary"]["checks_total"] >= 7


def test_original_contract_cases_unchanged():
    import tests.test_tabfocus as contract
    assert len(contract.CASES) == 15
    assert [name for name, _ in contract.CASES] == ENTRY_NAMES


# ---------------------------------------------------------------------------
# 1. 焦点按标签作用域
# ---------------------------------------------------------------------------


def test_focus_scope_switches_per_tab():
    world = make_world()
    assert world.live.element == "search-input"
    world.activate("t3")
    assert world.live.element == "code-editor"
    assert world.live.caret == 12
    world.activate("t1")
    assert world.live.element == "search-input"
    assert world.live.caret == 4


def test_focus_scope_saves_live_edits_on_leave():
    world = make_world()
    world.activate("t3")
    world.live.caret = 30          # 用户在编辑器里移动了光标
    world.activate("t1")
    assert world.tab("t3").focus.caret == 30
    world.activate("t3")
    assert world.live.caret == 30


def test_focus_scope_no_cross_tab_leak():
    world = make_world()
    result = mod.tsf_focus_scope(1)
    assert result["fixed"]["cross_tab_leaks"] == 0
    assert result["fixed"]["scopes"]["t1"]["element"] == "search-input"
    assert result["fixed"]["scopes"]["t3"]["element"] == "code-editor"


def test_focus_scope_hidden_tab_not_written():
    result = mod.tsf_focus_scope(1)
    assert result["fixed"]["hidden_text_unchanged"] == "query"
    assert result["legacy"]["hidden_tab_text"] != "query"


# ---------------------------------------------------------------------------
# 2. 快捷键按全局优先
# ---------------------------------------------------------------------------


def test_normalize_chord_variants():
    assert normalize_chord("Ctrl+Tab") == "ctrl+tab"
    assert normalize_chord("CTRL + SHIFT + TAB") == "ctrl+shift+tab"
    assert normalize_chord("Control+PageDown") == "ctrl+pagedown"
    assert normalize_chord("Cmd+W") == "meta+w"
    assert normalize_chord("") == ""
    assert normalize_chord(None) == ""


def test_resolve_shortcut_bindings():
    assert resolve_shortcut("ctrl+tab") == "next"
    assert resolve_shortcut("Ctrl+Shift+Tab") == "prev"
    assert resolve_shortcut("ctrl+w") == "close"
    assert resolve_shortcut("ctrl+3") == "select:3"
    assert resolve_shortcut("ctrl+0") == ""
    assert resolve_shortcut("x") == ""


def test_shortcut_handled_before_text_input():
    world = make_world()
    world.activate("t3")
    before = world.active
    world.route_key("ctrl+tab")
    assert world.active == world.order[world.order.index(before) + 1]
    assert world.counters["shortcut_swallowed"] == 0


def test_rapid_shortcut_burst_not_swallowed():
    world = make_world()
    world.activate("t3")
    start_switches = world.counters["switches"]
    for _ in range(6):
        world.route_key("ctrl+tab")
    assert world.counters["switches"] - start_switches == 6


def test_plain_tab_reaches_editor():
    world = make_world()
    world.activate("t3")
    before = world.tab("t3").text
    world.route_key("Tab", text="\t")
    assert world.tab("t3").text == before + "\t"
    assert world.counters["keys_local"] == 1


def test_select_shortcut_jumps_to_visual_index():
    world = make_world()
    world.route_key("ctrl+2")
    assert world.active == CANONICAL_VISUAL_ORDER[1] == "t3"


# ---------------------------------------------------------------------------
# 3. 滚动按焦点归属
# ---------------------------------------------------------------------------


def test_scroll_restored_not_reset():
    world = make_world()
    world.activate("t2")
    assert world.tab("t2").scroll == 1200.0
    world.activate("t1")
    world.activate("t2")
    assert world.tab("t2").scroll == 1200.0


def test_arrow_scrolls_from_current_position():
    world = make_world()
    world.activate("t2")
    world.route_key("down")
    assert world.tab("t2").scroll == 1240.0
    world.route_key("up")
    assert world.tab("t2").scroll == 1200.0


def test_reveal_is_minimal_and_only_when_out_of_view():
    world = make_world()
    world.activate("t2")            # 恢复 1200 的滚动位置，焦点矩形 [40,80] 在视口外
    reveal = world.reveal_focus()
    assert reveal["changed"] is True
    assert world.tab("t2").scroll == 40.0        # 最小 reveal，只滚到焦点顶边
    # 焦点已可见后再次 reveal 不移动
    assert world.reveal_focus()["changed"] is False


def test_scroll_clamped_to_content():
    world = make_world()
    world.activate("t2")
    world.scroll_by(10_000)
    assert world.tab("t2").scroll == world.tab("t2").max_scroll


def test_scroll_focus_report_legacy_contrast():
    report = mod.tsf_scroll_focus(1)
    fixed = report["fixed"]
    assert fixed["saved_scroll"] == 1200.0
    assert fixed["scroll_after_down"] == 1240.0
    assert report["legacy"]["restored_scroll"] == 0.0


# ---------------------------------------------------------------------------
# 4. 关闭按相邻接管
# ---------------------------------------------------------------------------


def test_close_middle_takes_visual_next():
    world = make_world()
    world.activate("t3")
    result = world.close()
    assert result["successor"] == "t5"
    assert world.active == "t5"
    assert world.live.element == "log-search"


def test_close_last_takes_visual_prev():
    world = make_world()
    world.activate(world.order[-1])
    result = world.close()
    assert result["successor"] == "t2"
    assert world.live.element == "doc-body"


def test_shortcut_works_after_close():
    world = make_world()
    world.activate("t3")
    world.route_key("ctrl+w")
    successor = world.active
    world.route_key("ctrl+tab")
    assert world.active != successor
    assert world.active in world.tabs


def test_closing_inactive_tab_keeps_active():
    world = make_world()
    world.close("t2")
    assert world.active == "t1"
    assert world.live.element == "search-input"


def test_close_all_safe():
    world = make_world()
    while world.order:
        world.close()
    assert world.active == ""
    assert world.live.element == ""
    assert world.route_key("ctrl+tab")["type"] == "switch_rejected"


def test_close_report_focus_restored():
    report = mod.tsf_close_adjacent(1)
    assert report["fixed"]["middle"]["successor"] == "t5"
    assert report["fixed"]["middle"]["successor_focus"]["element"] == "log-search"
    assert report["fixed"]["tail"]["close_to"] == "t2"


# ---------------------------------------------------------------------------
# 5. 顺序按视觉顺序
# ---------------------------------------------------------------------------


def test_visual_order_differs_from_creation_order():
    world = make_world()
    assert world.order == CANONICAL_VISUAL_ORDER
    assert CANONICAL_CREATION_ORDER != CANONICAL_VISUAL_ORDER


def test_next_follows_visual_order_with_wrap():
    world = make_world()
    path = [world.active]
    for _ in range(len(world.order)):
        world.switch(1)
        path.append(world.active)
    assert path == CANONICAL_VISUAL_ORDER + [CANONICAL_VISUAL_ORDER[0]]


def test_prev_is_reverse_with_wrap():
    world = make_world()
    path = [world.active]
    for _ in range(len(world.order)):
        world.switch(-1)
        path.append(world.active)
    assert path[1:] == list(reversed(CANONICAL_VISUAL_ORDER))


def test_drag_reorders_and_changes_next():
    world = make_world()
    world.move("t4", 0)
    assert world.order[0] == "t4"
    world.activate("t4")
    world.switch(1)
    assert world.active == "t1"


def test_visual_order_report_not_creation_based():
    report = mod.tsf_visual_order(1)
    assert report["fixed"]["actual_next"] == "t3"
    assert report["legacy"]["next_after_t1"] == "t2"


# ---------------------------------------------------------------------------
# 6. 输入按活动标签
# ---------------------------------------------------------------------------


def test_input_applies_to_active_only():
    world = make_world()
    world.activate("t3")
    world.route_key("a", text="x")
    assert world.tab("t3").text.endswith("x")
    assert world.tab("t3").text != "query"


def test_stray_input_to_hidden_tab_dropped():
    world = make_world()
    world.activate("t3")
    before = world.tab("t1").text
    event = world.route_key("b", target_tab="t1", text="y")
    assert event["type"] == "key_stray_dropped"
    assert world.tab("t1").text == before
    assert world.counters["stray_dropped"] == 1


def test_unknown_target_dropped():
    world = make_world()
    event = world.route_key("c", target_tab="ghost", text="z")
    assert event["type"] == "key_target_unknown"
    assert world.counters["unknown_target_dropped"] == 1


def test_navigation_keys_scroll_not_insert():
    world = make_world()
    world.activate("t2")
    before = world.tab("t2").text
    world.route_key("down")
    assert world.tab("t2").text == before
    assert world.tab("t2").scroll == 1240.0


def test_input_active_report_legacy_writes_hidden():
    report = mod.tsf_input_active(1)
    assert report["fixed"]["stray_dropped"] >= 1
    assert report["legacy"]["hidden_text"].endswith("y")
    assert report["legacy"]["wrote_invisible"] is True


# ---------------------------------------------------------------------------
# 流水线
# ---------------------------------------------------------------------------


def test_build_reports_all_six_fixes():
    report = mod.build_tabfocus(1)
    assert report["summary"]["fixes_verified"] == 6
    assert report["summary"]["all_fixes_ok"] is True
    assert len(report["scenarios"]) == 6
    assert report["fingerprint"]


def test_build_fingerprint_stable():
    assert mod.build_tabfocus(1)["fingerprint"] == mod.build_tabfocus(1)["fingerprint"]


def test_render_layout_covers_all_tabs():
    report = mod.render_tabfocus(1)
    assert len(report["tabs"]) == 5
    assert report["active_index"] == 0
    assert len(report["frames"]) >= 6
    assert "*" in report["ascii"]


def test_validate_clean_world_and_bad_probes():
    report = mod.validate_tabfocus(1)
    assert report["valid"] is True
    assert report["issues"] == []
    assert all(p["ok"] for p in report["probes"])
    assert report["checks_passed"] == report["checks_total"]


def test_validate_strict_raises_on_bad_world():
    with pytest.raises(ValueError):
        mod.validate_tabfocus(1, {"tabs": [], "active": "ghost"}, strict=True)


def test_metrics_six_requirements_and_dual_counters():
    report = mod.metrics_tabfocus(1)
    assert report["six_fixes_verified"] == 6
    assert report["all_requirements_met"] is True
    assert report["flat"] == report["flat_counters"]
    assert report["flat"]["legacy_swallowed"] == 2


def test_audit_all_stages_and_no_violations():
    report = mod.audit_tabfocus(1)
    assert report["stage_count"] == 8
    assert report["all_ok"] is True
    assert report["violations"] == []
    assert report["trace_length"] >= 6


def test_fallback_matrix_all_ok():
    report = mod.fallback_tabfocus(1)
    assert report["all_fallbacks_ok"] is True
    assert report["passed_count"] == report["total_count"] == 8


def test_fallback_selects_single_case():
    report = mod.fallback_tabfocus(1, {"case": "duplicate-ids"})
    assert report["total_count"] == 1
    assert report["all_fallbacks_ok"] is True
    assert report["cases"]["duplicate-ids"]["duplicates"] == ["t1"]


def test_determinism_all_operations():
    report = mod.determinism_tabfocus(1, runs=3)
    assert report["all_deterministic"] is True
    assert all(count == 1 for count in report["per_operation_unique"].values())


def test_replay_default_timeline_invariants():
    report = mod.replay_tabfocus(1)
    assert report["events"] == len(replay_timeline())
    assert report["all_invariants"] is True
    assert report["final_active"] in report["order"]


def test_replay_custom_timeline():
    events = [{"type": "activate", "tab": "t3"},
              {"type": "shortcut", "chord": "ctrl+w"},
              {"type": "shortcut", "chord": "ctrl+tab"}]
    report = mod.replay_tabfocus(1, {"events": events})
    assert report["custom_timeline"] is True
    assert report["events"] == 3
    assert report["all_invariants"] is True


def test_replay_tolerates_bad_events():
    events = [{"type": "frobnicate"}, None, {"type": "activate", "tab": "ghost"},
              {"type": "shortcut", "chord": "ctrl+tab"}]
    report = mod.replay_tabfocus(1, {"events": events})
    assert report["ok"] is True
    assert report["final_active"] in report["order"]


# ---------------------------------------------------------------------------
# 领域模型
# ---------------------------------------------------------------------------


def test_world_config_custom_tabs():
    world = make_world({"tabs": [{"id": "a", "focus": {"element": "x"},
                                  "scroll": 5, "content": 100, "viewport": 50},
                                 {"id": "b", "focus": {"element": "y"}}],
                        "order": ["a", "b"], "active": "a"})
    assert set(world.tabs) == {"a", "b"}
    assert world.active == "a"
    world.route_key("ctrl+tab")
    assert world.active == "b"
    assert world.live.element == "y"


def test_world_invalid_active_falls_back_to_first():
    world = make_world({"active": "ghost"})
    assert world.active == world.order[0]
    assert world.active_error == "ghost"


def test_world_duplicate_ids_rejected():
    world = make_world({"tabs": [{"id": "a"}, {"id": "a"}]})
    assert list(world.tabs) == ["a"]
    assert world.duplicate_ids == ["a"]


def test_focus_state_roundtrip():
    focus = FocusState(element="box", caret=9, kind="text", selection=[3, 9])
    assert FocusState.from_value(focus.to_dict()) == focus


def test_world_events_bounded():
    world = make_world()
    for _ in range(400):
        world.route_key("down")
    assert len(world.events) <= mod.MAX_SCROLL_EVENTS


def test_load_config_from_mapping_and_kv():
    assert mod.load_tabfocus({"active": "t3"})["active"] == "t3"
    loaded = mod.load_tabfocus("active=t3;scroll_step=20")
    assert loaded["loaded"] is True
    assert loaded["config"]["scroll_step"] == "20"


def test_load_config_from_file(tmp_path):
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps({"active": "t2"}), encoding="utf-8")
    loaded = mod.load_tabfocus(str(path))
    assert loaded["path"] == str(path)
    assert loaded["active"] == "t2"


def test_load_corrupt_file_reports_error(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    loaded = mod.load_tabfocus(str(path))
    assert loaded["loaded"] is False
    assert loaded["error"]
    assert loaded["tab_count"] == 5
