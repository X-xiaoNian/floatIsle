# 休息教练（Rest Coach）

**目的**：让岛在用户连续工作过久时主动提醒休息——用现有的鼓起动画、小形象瞬态表情与收起态气泡表达，不新增页面、不新增窗口。
**读者**：未来实现这个功能的 AI 或开发者。
**约束**：必须复用现有模块；禁止为本功能重新实现已有能力。
**版本**：已完成 v1（2026-12-07）
**位置**：`docs/rest-coach/README.md`
**优先级**：四个新方向（本文件 → `docs/agent-watch/` → `docs/feishu-calendar/` → `docs/plugins/phase1-implementation.md`）中**第一个做**。

> **状态：已完成（2026-12-07）**。落地位置：`RestCoach` 在 `ui/rest.py`（`GetLastInputInfo`
> 经 argtypes/restype 声明，tick 是唯一状态入口，`idle_fn` / `clock` / `tick_s` 可注入）；
> `REST_MOODS = ("stretch", "yawn")` 与两张新手绘嘴在 `ui/compact.py`（`flash()` 放开接受）；
> 配置 `island.living.rest.*` 三处同步；`app.py` 装配（`ctx.rest`，启动区 `start()`、
> `shutdown()` 里 `stop()`）；设置页「活岛效果」卡新增「休息提醒」行。
> 测试 `tests/test_rest.py` 10 例；离屏渲染探针验证过两个表情（验完已删）。
> 与规范的偏差：① 气泡没加新绘制分支——`_paint_activity` 的通用 title/sub 路径本来就支持，
> `size_hint` 同理；② 「收起态 / 展开态」两条路实为一条：`island.activity()` 本身就转发
> `compact.show_activity()`；③ `Living.reload()` 未改动，rest 的启停由设置页 apply 闭包调
> `RestCoach.reload()`，配置每 tick 重读兜底。

---

## 0. 总体原则

1. **不加页面**。提醒全部发生在收起态（气泡 + 表情 + 鼓起）；岛展开时不打扰。
2. **性能预算**：输入空闲检测 30 s 一次（一次 `GetLastInputInfo` 调用，微秒级）；不做任何轮询式前台扫描——前台分类复用 `ForegroundWatcher` 的事件。
3. **可一键关闭**：`island.living.rest.enabled = false` 后，定时器停、所有状态归零，回到当前基线。
4. **不打扰优先**：提醒只发一次，之后进入静默（snooze）；全屏 / 收起态不可见 / 活岛总开关关闭时跳过。
5. **配置向后兼容**：新键走 `DEFAULTS` 深合并，老配置自动补默认值。

## 1. 复用点（全部已存在，实现前先读）

| 能力 | 复用点 | 位置 | 说明 |
|------|--------|------|------|
| 前台分类 | `Living.context` / `context_changed` 信号 | `ui/living.py` | `Living` 是唯一允许判断前台的地方，本功能**不得**再起一个 `ForegroundWatcher` |
| 鼓起动画 | `Living.bump()` | `ui/living.py` | 两段弹簧，直接调 |
| 瞬态表情 | `PetFace.flash(mood, duration)` | `ui/compact.py` | 瞬态表情不进随机池，优先级最高，结束后自动恢复 |
| 收起态气泡 | `compact.show_activity(act, duration)` | `ui/compact.py` | 音量 / 亮度气泡同一条路；`type` 用新值 `"rest"`，绘制分支照 `_paint_activity` 里 volume 的样子加 |
| 展开态提示 | `island.activity(act, duration)` | `ui/island.py` | 展开时用它代替气泡 |
| 配置读取与热生效 | `island.living.*` + `Living.reload()` 模式 | `ui/living.py` | rest 的开关挂在 `island.living` 节点下，`apply_living_cfg()` 已有 |

**新增内容只有两样**：

1. **输入空闲检测**：`GetLastInputInfo`（user32）。全仓目前没有任何地方用过它（已 grep 确认），
   新增时必须按 `ui/island.py` 顶部的纪律声明 `argtypes` / `restype`（64 位指针截断的前车之鉴）。
2. **两个新瞬态表情** `"stretch"`（伸懒腰）与 `"yawn"`（打哈欠）：照 `FLASH_MOODS = ("devour", "chew", "spit")`
   的模式加一个 `REST_MOODS = ("stretch", "yawn")` 模块常量，并让 `PetFace.flash()` 的合法性检查
   接受它（现在只查 `MOODS` 与 `FLASH_MOODS`）。绘制函数按 `_paint_devour` 的手绘路径风格另写，
   随机出现时每次任选其一。**不进** `MOODS` 随机池。

## 2. 状态与判定

`RestCoach(QtCore.QObject)`，放 `ui/rest.py`（不塞进 `living.py`——那是活岛状态机的地盘，
规范里明确「不在 island.py 堆业务逻辑」，同理也别把休息逻辑混进状态机）。

```
工作计时（working_s）
    每 tick（30 s）：
      idle_ms = GetLastInputInfo()
      idle_s = idle_ms / 1000
      如果 idle_s >= afk_reset_min*60   → 用户离开了：working_s 归零，状态推回基线
      如果 idle_s < tick 间隔（刚动过）  → working_s += tick；其余情况不加（挂着没动不算工作）
      全屏（island 被隐藏 / living.wants_strip()）→ 本轮跳过，不提醒但**继续计时**
      working_s >= work_min*60 且未在静默期 → 触发提醒
```

触发提醒时一次做完三件事（顺序固定）：

1. `PetFace.flash(random.choice(REST_MOODS), 2.0)`
2. `Living.bump()`
3. 收起态：`compact.show_activity({"type": "rest", "title": "起来走走", "sub": "连续工作 N 分钟了"}, 6.0)`；
   展开态：`island.activity(同上, 6.0)`。绘制分支加在 `_paint_activity` 的 type 分支里。

之后进入静默：`snooze_until = now + snooze_min*60`，期间不再提醒（计时**不清零**——
提醒过了但人没走，工作时长继续累积，静默期一过若仍超阈值就再提一次）。

## 3. 配置键（必须同时改三处）

挂在现有 `island.living` 节点下（深合并自动为老配置补默认值，**不需要**升 `CONFIG_VERSION`）：

```json
"island": {
  "living": {
    "rest": {
      "enabled": true,
      "work_min": 50,
      "afk_reset_min": 5,
      "snooze_min": 10
    }
  }
}
```

| 键 | 默认 | 含义 |
|----|------|------|
| `rest.enabled` | `true` | 总开关；`Living.reload()` 里同步处理它的启停 |
| `rest.work_min` | `50` | 连续工作多少分钟提醒 |
| `rest.afk_reset_min` | `5` | 输入空闲多久算「已经休息过」，计时归零 |
| `rest.snooze_min` | `10` | 提醒后多少分钟内不再打扰 |

同步修改：`floatisle/core/config.py` 的 `DEFAULTS`、`config.example.json`、README 配置段。

## 4. 明确不做（Non-goals）

- 不做久坐健康统计、周报、任何持久化（`data/` 下不新增文件）。
- 不做强制锁屏 / 弹窗拦截（岛只是提醒者，永远不抢用户控制权）。
- 不做「喝水 / 喝茶」等多提醒种类（一个「起来走走」就够）。
- 不新增前台钩子——只消费 `Living` 已有的分类结果。
- 展开态不打断用户正在看的页面，只用 `island.activity`。

## 5. 测试与验收

1. 跑质量门（`compileall` + 全部单测，`--buffer`）。
2. 单测可测部分（`tests/test_rest.py`，替身写在测试文件里，不给生产代码加钩子）：
   - 把 `work_min` 设 0、`tick` 间隔经构造参数注入（默认 30 s，测试传 0.05），
     断言触发顺序：表情 → bump → 气泡文案里带分钟数；
   - `GetLastInputInfo` 的返回值经注入的 callable 提供（生产代码默认真调用，测试注入假值），
     验证 `idle_s >= afk_reset_min` 时计时归零、静默期内不重复触发；
   - `rest.enabled=false` 时构造 `RestCoach` 后启动，断言没有任何计时器在跑。
3. 手动验证（配置临时改成 `work_min=1`）：连续用机 1 分钟 → 岛鼓起 + 小形象伸懒腰/打哈欠 + 气泡文案；
   静默期再久也不重复；离开 5 分钟回来计时从零开始；关掉开关后 CPU/内存回到基线。

## 6. 实现顺序

1. `ui/rest.py`：`REST_MOODS` 之外的全部逻辑（计时、判定、触发），`GetLastInputInfo` 声明齐全。
2. `ui/compact.py`：`REST_MOODS` 常量、`flash()` 合法性放开、`_paint_stretch` / `_paint_yawn`、
   `_paint_activity` 的 `"rest"` 分支与 `size_hint`。
3. `app.py`：`Living` 装配处实例化 `RestCoach`（依赖 `island.living`、`compact`、`island`），
   连 `Living.reload()`；`shutdown()` 里停表。
4. 配置三处同步 + 设置页「外观」组里「活岛效果」附近加一行开关（照现有 `Row` + `_switch` 模式）。
5. `tests/test_rest.py` + 文档（README 设置页段、`docs/PROJECT.md` 代码地图）。
