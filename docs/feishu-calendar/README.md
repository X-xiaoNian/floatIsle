# 飞书日历条（Feishu Calendar Strip）

**目的**：收起态时钟视图常驻显示「下一场会议 · 倒计时」，会前 5 分钟岛鼓一下——把岛变成工作机上「不用打开飞书也知道下一件事」的环境伙伴。
**读者**：未来实现这个功能的 AI 或开发者。
**约束**：复用 `services/feishu.py` 已有的 OAuth 令牌体系与轮询骨架；不引入新的授权流程、不新增页面。
**版本**：代码已完成（2026-12-07），待授权后真机验收
**位置**：`docs/feishu-calendar/README.md`
**优先级**：第三个做（在 `docs/agent-watch/` 之后）。默认关（`enabled: false`），工作机按需打开。

> **状态：代码完成，待真机验收（2026-12-07）**。落地位置：`services/feishu_calendar.py`
> （`FeishuCalendar`：轮询 + 选场 + `updated`/`remind`/`state_changed` 三信号；令牌复用
> `FeishuService.ensure_token()`，后者已由 `_ensure_token` 转公开，另加了 `has_token()`）；
> `ui/compact.py` 的 `next_event` + `W_CAL` chip + `_paint_event`（会前 5 分钟倒计时染
> `theme.accent()`）；`app.py` 装配（`ctx.feishu_calendar`，进 start/stop 循环）；
> 设置页「飞书」卡新增「日历条」「会前提醒」两行；`tests/test_feishu_calendar.py` 13 例；
> 探针 `scratch/probe_feishu_calendar.py`。
>
> **已实测（2026-12-07 真账号，探针全链路跑通，含真实事件样本）**：API 命名空间
> `/calendar/v4/`（`calendar/calendar/v4` 与 `calendar/v1` 均为 404）；
> `GET /calendar/v4/calendars/primary` 的 **`calendar_id` 直接挂在 `data` 上**（不是
> `items[0]` 也不是 `calendar` 包裹，服务代码已按真实结构改）；events 的
> `start_time`/`end_time` 参数要 **Unix 秒字符串**（传 ISO 串报 `190014 invalid
> request parameters`）。**事件对象**的 `start_time`/`end_time` 是
> `{timestamp: "Unix 秒字符串", timezone}`——与公开文档写的 `{datetime: ISO 串}`
> 不一致，`_parse_event` 已按实测改写（timestamp 是绝对时刻，timezone 不参与换算）；
> `status="confirmed"`、`event_id`、`summary` 与文档一致；`is_deleted` 字段正常响应里
> 不出现。scope 流程验证通过：控制台加 `calendar:calendar:readonly` → 设置页开
> 「日历条」→ 重新授权 → HTTP 200 code 0，两条真实日程全部正确解析。
> 全天事件的 `{date}` 形态仍未见真实样本（测试建的都不是全天），按文档保留跳过逻辑。
>
> **与规范的偏差**：① 会前提醒做成 `remind` 信号（服务内 5 秒粒度检查，每事件只发
> 一次），`ahead_min=0` 语义定为「只显示不提醒」；② 主日历不再「列全量筛 primary」，
> 直接走 primary 端点（响应形态已按实测收成单形 `data.calendar_id`）；③ 消息通道的
> 授权链路零改动：日历 scope 只在 `feishu.calendar.enabled` 时追加进授权 URL。
>
> **用户侧两步已完成**（2026-12-07）：控制台权限 + 重新授权均已做完，令牌带日历 scope；
> 事件样本验证也已完成（用户建了两条测试日程），探针用完已删。

---

## 0. 现状与复用点（已核实）

| 能力 | 复用点 | 位置 | 说明 |
|------|--------|------|------|
| OAuth 令牌 | `FeishuService` 的授权页回跳、`_adopt()`、`_ensure_token()`（access_token 2 h + refresh_token 30 天一次性，落 `data/feishu_token.json`） | `services/feishu.py` | **令牌体系完全复用**，日历不加第二套授权 |
| 轮询骨架 | `_tick()` → `run_bg(_poll, on_done=...)` + `_busy` 防重入 + `_set_state` | `services/feishu.py` | 照这个模式写日历轮询 |
| 状态上报 | `state_changed(state, note)` 信号 | `services/feishu.py` | 日历服务发自己的状态，设置页同一处展示 |
| 收起态时钟视图 | `_paint_idle()` + `size_hint()` 默认分支（`w = 150 + (64 if self.weather else 0) + ...`） | `ui/compact.py` | 日历条与天气 chip 同列，同样按有无内容撑宽度 |
| 会前提醒 | `Living.bump()` | `ui/living.py` | 直接调，不新做动画 |
| 配置热生效 | `rearm()` 模式 | `services/feishu.py` | 设置改完重新起表 |

**新增内容**：`services/feishu_calendar.py` 一个文件 + `FeishuService` 上一个小重构
（`_ensure_token` 更名为公开的 `ensure_token`，内部两处调用同步改——跨服务借用令牌不该调私有方法）。

## 1. ⚠️ 授权变更：加 scope 必须重新授权

现有 `SCENES` 列表只有 IM 相关权限。日历需要追加**用户身份只读** scope，具体权限串
**以飞书开放平台「权限管理」页实测为准**（本文不臆造，实现时先在控制台查到准确串再写进
`SCENES`，命名风格与现有 `search:message` / `im:message:readonly` 同族）。

关键事实：`refresh_token` 是按已授权 scope 签发的。**给 `SCENES` 加了新 scope 之后，老令牌
（包括还没过期的 refresh_token）拿不到日历数据**——用户必须在设置页重新点一次「去授权」。
处理方式：

1. 日历服务首次拉取收到权限类错误（HTTP 403 / 飞书 code 非零且文案含权限字样）时，
   `state_changed("need_auth", "日历需要重新授权")`，消息通道**不受影响**（老令牌还能刷新，
   只是 scope 不含日历）；
2. 设置页「飞书」组的说明文字补一句「改过日历开关后需重新授权一次」。

## 2. 设计

### 2.1 服务：`services/feishu_calendar.py`

```python
class FeishuCalendar(QtCore.QObject):
    updated = QtCore.Signal(dict)          # 下一场会议（None 字段表示没有）
    state_changed = QtCore.Signal(str, str)
```

- 构造时接收 `FeishuService` 引用（同 `Living` 接收 `WindowService` 的模式），令牌走
  `feishu.ensure_token()`。
- `QtCore.QTimer` 每 `interval_s`（默认 300 s，日历不需要 20 s 级轮询）跑一轮：
  1. 主日历：用户身份 `GET {API}/calendar/v4/calendars/primary`，`calendar_id` 直接在
     `data` 上（已实测，见顶部状态）；
  2. 拉事件窗 `[now, now + 24 h]`：`GET {API}/calendar/v4/calendars/{calendar_id}/events`，
     `start_time`/`end_time` 传 Unix 秒字符串（已实测；分页参数照 messages/search 的
     `page_token` 模式处理）；
  3. 挑「现在还没结束的最早一场」作为下一场，发 `updated`。
- 返回结构已全部按真实响应核实（2026-12-07，见顶部状态）：`items[].start_time/end_time`
  是 `{"timestamp": "Unix 秒", "timezone": ...}`；全天事件按文档是 `{"date": ...}`
  形态，保留跳过逻辑。
- 只取 `summary`（标题）与开始/结束时间；**不取**参会人、描述、附件（隐私最小化，
  与消息通道「只投正文摘要」的口径一致）。
- 错误处理照 `_on_poll_error` 模式：权限错误 → `need_auth`；网络错误 → 状态栏报错、
  不推时间水位、下一轮重试。

### 2.2 界面：收起态时钟视图加一截

- `CompactView` 加 `next_event: dict | None`；`size_hint()` 默认分支里
  有会议时比照天气 chip 撑宽（预留 `+ (96 if self.next_event else 0)` 量级，实际以字体量宽为准）。
- `_paint_idle()` 里在天气 chip 旁边画：「`14:30 评审` · `25 分`」（开始时间 + 倒计时，
  倒计时每分钟随钟面刷新）；已开始的会议显示「进行中」直到结束时间。
- **会前提醒**：进入 `ahead_min` 窗口且本事件未提醒过 → `Living.bump()` 一次 + 该事件标记已提醒
  （内存标记即可，不落盘；重复提醒靠「每事件一个已提醒位」防）。
- 事件过期（结束 10 min 后）从显示里消失，等下一轮拉取自然更新。

### 2.3 状态机交互

- `feishu.enabled=false` 或未授权 → 日历服务不启动（`start()` 里直接 `off`）。
- 消息通道与日历通道**互不阻塞**：日历轮询失败不碰 `FeishuService._since` 水位，
  各自独立的 `_busy` 与定时器。

## 3. 配置键（必须同时改三处）

```json
"feishu": {
  "calendar": {
    "enabled": false,
    "ahead_min": 5,
    "interval_s": 300
  }
}
```

| 键 | 默认 | 含义 |
|----|------|------|
| `calendar.enabled` | `false` | 总开关；开且已授权才轮询 |
| `calendar.ahead_min` | `5` | 会前几分钟鼓起提醒 |
| `calendar.interval_s` | `300` | 拉取间隔，下限 60（配额友好） |

新增键走深合并自动补默认，不需要升 `CONFIG_VERSION`。
同步修改：`floatisle/core/config.py` 的 `DEFAULTS`、`config.example.json`、README 配置段。

## 4. 明确不做（Non-goals）

- 不做日历页、月视图、事件详情、创建 / 改期（岛只做「下一件事」一件事）。
- 不读共享日历 / 订阅日历（只看主日历；同事的日程不是你的日程）。
- 不做全天事件的常驻显示（全天事件不是「倒计时」语义，跳过）。
- 不取参会人 / 描述 / 附件。
- 不为日历做第二条授权通道（复用 `FeishuService` 的令牌与回调服务器）。

## 5. 测试与验收

1. 质量门照跑。
2. `tests/test_feishu_calendar.py`：事件列表 JSON（真实响应录样）→ 选「最早未结束」的规则、
   跨 `datetime/date` 两种时间形态、全天事件跳过、已取消事件跳过；
   `ahead_min` 窗口内提醒恰一次（注入时钟）；`enabled=false` 时不发任何请求（替身断言）。
3. 手动验收：真账号建一场 10 分钟后的测试会议 → 时钟视图在一个拉取周期内出现条目；
   到 `ahead_min` 岛鼓一次；会议开始显示「进行中」；结束后消失；
   消息提醒通道在整个过程中不受影响；关开关后回到基线。

## 6. 实现顺序

1. `FeishuService.ensure_token` 更名（含内部调用点）。
2. 用真账号 + 临时探针脚本（`scratch/`，用完删）实测日历 API 的 scope 串、路径与响应结构，
   把结论回填本文 §2.1。
3. `services/feishu_calendar.py`：轮询 + 选场 + `updated` 信号。
4. `ui/compact.py`：`next_event` 字段、`size_hint`、`_paint_idle` 绘制、提醒标记。
5. `app.py` 装配（放在 `ctx.feishu` 之后）、`shutdown()` 停表、设置页「飞书」组加三行。
6. 配置三处同步 + `tests/test_feishu_calendar.py` + README / `docs/PROJECT.md`。
