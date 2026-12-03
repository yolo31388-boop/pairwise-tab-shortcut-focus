# pairwise-tab-shortcut-focus

## 领域

应用开发

## 主题

标签快捷键与焦点归属

## 说明

焦点按标签作用域、快捷键按全局优先、滚动按焦点归属、关闭按相邻接管、
顺序按视觉顺序、输入按活动标签。

题面给出的六类故障各对应一个修复原语，`desktop/tabfocus.py` 是纯标准库
（无第三方依赖）的确定性行为模型，每个场景在同一组 canonical 夹具上实跑
“修复后行为”并与“修复前朴素实现”做数值对照：

| 缺陷 | 入口 | 关键不变量 / 证据（`f(1)` 实算值） |
| --- | --- | --- |
| 切换标签后焦点仍停在被切走页面的输入框，按键写进不可见页面 | `tsf_focus_scope` | 每个标签持有独立的 `FocusState`（元素/光标/选区）；离开时把实时焦点写回作用域、进入时从目标作用域恢复。切到编辑器得到 `code-editor`、切回首页恢复 `search-input@4`；打字只进活动标签，隐藏页面正文保持 `query`、跨标签泄漏 0。旧实现只有一个全局焦点指针，按键写进不可见的首页输入框 |
| 快速切换时快捷键被输入框拦截 | `tsf_global_priority` | `normalize_chord` 归一 `"Control+Tab"`、`"Ctrl + Shift + Tab"` 等写法；全局分发器先于焦点控件处理保留和弦（Ctrl+Tab / Ctrl+Shift+Tab / Ctrl+PageUp/Down / Ctrl+W / Ctrl+1..9）。文本焦点下连按 6 次全部切换（`swallowed=0`），裸 Tab/Enter 仍进编辑器插入 `\t\n`；旧实现在输入框里优先吞键（2 次按下 0 次切换） |
| 恢复标签后滚动位置是旧的，但焦点在顶部，按方向键位置突然跳到焦点处 | `tsf_scroll_focus` | 滚动位置属于标签视图状态：恢复长文档保留 1200，按 ↓ 到 1240、↑ 回 1200，不整页跳到 `focus_top`；`reveal_focus` 只在焦点矩形真出视口时做最小移动（1200→40），已在视口内则 `changed=False`。旧实现恢复即重置为 0，方向键后停在焦点处 |
| 关闭当前标签后焦点没有转移，快捷键失效 | `tsf_close_adjacent` | 关闭活动标签后由视觉下一标签接管（中间 t3→t5，末尾 t4→t2），焦点随之恢复（`log-search` / `doc-body`），接着按 Ctrl+Tab 仍有效；只剩一个标签时仍保持活动，关到空条时安全收敛且按键返回 `switch_rejected`。旧实现活动指针悬空，快捷键直接失效 |
| 拖拽调整顺序后切换仍按创建时间 | `tsf_visual_order` | 视觉顺序 `t1,t3,t5,t2,t4` ≠ 创建顺序 `t1..t5`；next/prev 沿视觉顺序前进并环形回绕（`t1→t3`，不是创建序的 `t2`）；拖拽 `t4` 到首位后 `next` 立即变为 `t1` |
| 输入写到了用户看不见的页面 | `tsf_input_active` | 键盘/文本事件只投递活动标签焦点控件；带目标指向不可见标签的迟到事件被计数丢弃（`key_stray_dropped`），未知目标返回 `key_target_unknown`；显式指向活动标签才落地。旧实现按事件目标/全局焦点投递，隐藏页面正文被追加 `y` |

九个生命周期入口把上述机制组装成流水线：`load_tabfocus`（宽松配置载入，
支持标量/dict/JSON 串/`k=v` 串/文件路径）、`build_tabfocus`（六场景实跑 +
canonical 时间线重放 + SHA-256 指纹）、`render_tabfocus`（标签条布局 +
ASCII + 6 个关键状态帧）、`validate_tabfocus`（世界不变量 + 10 个坏配置探针、
`strict` 抛结构化错误）、`metrics_tabfocus`（6/6 需求与扁平/`counters` 双份
计数器 + legacy 对照）、`audit_tabfocus`（8 个阶段全 ok、`violations=[]`）、
`fallback_tabfocus`（8 类降级矩阵，支持 `{"case": ...}`）、
`determinism_tabfocus`（build/scenarios/replay/metrics/render 五种操作
N 次 SHA-256 全一致）、`replay_tabfocus`（默认重放 26 事件时间线；自定义
事件序列宽容处理）。

## 目录

- `desktop/__init__.py`
- `desktop/tabfocus.py`：15 个入口的完整确定性实现（纯标准库），内含可驱动的
  `TabWorld` / `FocusState` / `Tab` 引擎，`route_key_legacy` 等旧行为对照模型
- `tests/test_tabfocus.py`：仓库自带 15 个参数化契约用例（原样未改）
- `tests/test_tabfocus_behavior.py`：六项修复与九条流水线的深度行为用例
- `verify_behaviors.py`：仓库根独立自检，纯标准库，可在 `python3 -I` 下运行
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q                  # 15 契约 + 226 行为 = 241 passed
python3 -I verify_behaviors.py       # 258 checks, 0 failures -> ALL PASS
```

单独查看某个修复的数值报告：

```bash
python3 -c "import desktop.tabfocus as m; \
r=m.tsf_scroll_focus(1); print(r['fixed']['saved_scroll'], r['fixed']['scroll_after_down'])"
# 期望输出：1200.0 1240.0

python3 -c "import desktop.tabfocus as m; \
r=m.tsf_visual_order(1); print(r['fixed']['actual_next'], r['legacy']['next_after_t1'])"
# 期望输出：t3 t2
```

## 调用约定

所有公开入口接受统一契约 `fn(1)`：返回内置确定性场景的富 dict（带 `ok` 与
`proof.checks`，输出 JSON 安全）；也接受配置 dict、JSON 字符串、`k=v` 串、
事件序列与 `*args/**kwargs`，对 `None`、畸形对象、NaN/Inf、损坏事件流都安全
收敛而不抛异常。模块不读墙钟、不用随机源，同输入跨进程 SHA-256 一致。
