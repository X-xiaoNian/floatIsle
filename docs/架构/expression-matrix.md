# 表情体系：映射矩阵与过渡规则

**版本**：v1.0（G5 T1，2026-12-08）
**真相来源**：`floatisle/ui/compact.py`（`PetFace`）、`floatisle/ui/life_host.py`
（`mood_candidates` / `expression_for` / `modulated_duration`）。本文只描述
现状与规则；改了代码必须同步改本文。表情全量清单（25 常规 + 3 吞噬 +
2 休息 + surprise）见 `docs/tasks/G5.0-inventory.md` §1。

---

## 1. 表情优先级与过渡规则

`PetFace.update()` 是唯一状态推进入口（paint 只读快照）。每帧的表情判定链
（先到先赢）：

```
1. flash（瞬态：吞噬 devour/chew/spit、休息 stretch/yawn、生命感 flash、poke）
2. surprise（react("surprise")，1.4s，通知到达时两张脸一起）
3. 小剧场（Pet Life 2.0）：在演时逐步给出表情与视线（见 §6），被 1/2/靠近立即打断
4. near ? 随机 mood（靠近池） : default（东张西望）
5. 眨眼叠加：只在 default / pout / shy / star 上发生
```

规则与节流：

| 规则 | 值 | 出处 |
| --- | --- | --- |
| 靠近换表情最短间隔 | `NEAR_MOOD_GAP_S = 6.0s`（离开再靠近 6s 内不换脸，G5 T2 拍板 D2） | `compact.py` |
| poke（点击回应） | happy/love/star 随机短闪 1.2s；回调喂内核 `interaction.poke` | `PetFace.poke()` |
| 久置困倦 | 60s 无注意 → 上眼睑基线 0.55，眨眼间隔 ×1.6 | `update()` |
| 视线偏置 | shy/curious/pleading/confused/eager/down + 吞噬系各有固定注视方向 | `update()` |
| 按压反馈 | 岛体 squash + 两眼分开外倾（spread/tilt），绘制层叠加，不改表情档 | island 按压路径 |
| 表情时刻 | 决策后借形象视图演 `flash_duration + PEEK_TAIL_S`；pet 视图照记档；直显气泡期间脸站图标位陪演、与气泡联动同退场（G4 反馈修正） | `CompactView.peek_pet()` |
| 小剧场打断 | flash / surprise / 光标靠近一出现立即清场让位（后到者赢）；演完、冻结超期、步进异常同样当场清场回常规决策链 | `PetFace._skit_step()` |

## 2. 行为 × 情绪候选矩阵

`expression_for(dec, snap)` 是情绪适配主入口（G2.2 T1）：决策 × 内核快照 →
(表情, 时长)。快照缺失回退 `BEHAVIOR_FACES` 固定映射（G2 行为不变）。
候选权重由 `mood_candidates()` 生成——**情绪只推候选权重与时长，不引入
白名单外的表情，不逐帧重抽**；基准表情在中性情绪下恒占 ≈0.5。

| 行为 | 基准（兜底） | 用户/默认路径候选 | 系统提醒（PRIORITY_SYSTEM）候选 |
| --- | --- | --- | --- |
| ACKNOWLEDGE | wink 1.2s | wink 基准；happy/love/star/shy/relieved/pout 随效价/舒适调制 | 「交互感」池：curious/star/happy/playful/wink/love（探头看你、眼睛亮） |
| CURIOUS | curious 1.6s | curious 基准；star/confused/playful/eager/squint/shy | 同左（不走交互感分支） |
| CELEBRATE | excited 1.4s | excited 基准；laugh/star/love/playful/happy | 同左 |
| COMFORT | content 1.8s | content 基准；relieved/happy/wink/down/shy/sleep | 同左 |
| REST | yawn 2.0s | yawn 基准；sleep/stretch/content/bored（REST_MOODS 白名单内） | 同左 |
| IDLE_VARIATION | 池内随机 1.5s | upbeat/calm/tense 三池按 valence/arousal/comfort 加权 + 顽皮人格 impish 加权 | 不适用 |

权重形态（举例，全部常数见 `mood_candidates`）：`基准 0.50 + 0.10×人格`
`+ 0.22×max(0, valence)` 这类线性项；效价门——v ≥ 0.6 时 pout 权重清零
（开心时不闹别扭）。

**时长调制** `modulated_duration()`：基准 × (1 − 0.22·hi_arousal + 0.16·lo_arousal)
× (1 + 0.24·(calmness−0.5)) × (0.90 + 0.20·intensity)，夹紧 **[0.6, 3.2]s**；
中性快照恰好回基准。

## 3. 调度与冷却（谁在什么时候演）

- **事件驱动**：`LifeHost` 七路信号（notify/mail/stock/media/agent/absorb/
  context）→ `RecentGate` 语义合并键 → 内核 → 决策 → `apply_decision`
  双脸同快照双演（单适配器异常互不拖累）。
- **自主行为**：内核按类节奏窗（curious 30–90s / rest 120–300s / idle
  180–480s）+ 人格概率门；宿主 30s 一问；用户事件抢占。
- **Agent 联动**：G4 R3 节奏摘要——同一提供方 20 分钟窗内 ≥3 轮 turn_done
  算「持续工作」（`KIND_AGENT_ACTIVITY`，intensity 0.7×用户档位），一波
  至多一条；`agent_influence` 开关与 `agent_strength` 档位（0~1）在宿主
  门口生效，关/零档 = 清节奏账安静。
- **用户互动**：靠近（60s 合并窗）、poke（15s 合并窗）、吞噬成功
  （intensity 1.0，8s 窗）。

## 4. 颜色与主题边界

- 眼睛 `theme.text()`、暗色光晕 `theme.on_color()`——随五套主题。
- **装饰色（腮红 / 爱心 / 星星）为品牌粉硬编码，不随主题**（2026-12-08
  用户拍板 D3：表情装饰色是形象识别度，主题 API 只管界面）。
- 收起态小脸与展开态大脸**常态随机表情各自独立**（拍板 D4）；事件表情
  同快照双演，天然同步。

## 5. 验收锚点

| 关注点 | 测试 |
| --- | --- |
| paint 只读、update 唯一推进、全表情渲染 | `tests/test_petface.py` |
| poke 轮换 / 回调隔离 / 靠近节流 | `tests/test_petface.py` PetPokeTests |
| 情绪候选分布 / 时长夹紧 / 种子复现 / 白名单 | `tests/test_life_host.py`（EmotionModulationTests 等） |
| 表情时刻借还 / 气泡联动 / pet 视图记档 | `tests/test_life_host.py` CompactViewPeekTests |
| 节奏摘要 / 强度档 / 开关门 | `tests/test_life_host.py` AgentRhythmTests / AgentTests |
| 剧本 / 生命周期 / 打断恢复 / 排期口 / 宿主分派 | `tests/test_skits.py` |

## 6. 表情小剧场（Pet Life 2.0 第一批，2026-12-10）

把现有表情组合成 3~7 秒的连贯小动作（`ui/skits.py` 剧本 + `PetFace.start_skit()`）。
每步 = 既有表情 + 可选视线覆盖 + 区间随机时长——同一场每次节奏不同；剧场由
`PetFace.update()` 在既有推进节奏里步进，**无新定时器 / 线程 / 资源**，窗口隐藏
时冻结、恢复可见后一场 update 内过期自愈。

| 场 | 剧本 | 触发 |
| --- | --- | --- |
| peek 偷偷观察 | 看一边 → 回中 → 看另一边 → surprise（睁大）→ 若无其事；先看哪边随机 | 自主 curious（PRIORITY_IDLE）× 0.35 |
| sleepy 困困了 | bored（眼皮垂）→ yawn（既有打哈欠）→ sleep（小 Z 小憩）→ 回神 | 自主 rest × 0.40；深夜 23–5 点独立加场（45min 冷却 × 0.30） |
| joy 突然开心 | surprise（愣一下）→ laugh/excited/star 随机一款 → happy 余韵 | 自主 idle_variation × 0.30（彩蛋）；G4 R3「持续工作一波」里程碑轮 × 0.60 |

排期与优先级：

- `SkitDirector` 是唯一排期口：在册占用 → 同名冷却（peek 480s / sleepy 1500s /
  joy 900s）→ 全局间隔 240s → 概率骰子（宿主同种子 rng，全链可复现）；深夜加场
  另有 45min 独立窗。`reload()` 关闭生命感时一并复位。
- 表现优先级在 flash / surprise 之下（§1 链第 3 层）：任何高优先级表现一出现
  立即打断清场；内核调度（节奏窗 / 冷却 / 抢占 / 概率门）原样运转，升级只发生在
  表现适配层（`LifeHost._act` → `_try_skit_for`）。
- 脸不支持小剧场（测试替身）或排期口拒绝时一律落回原 `expression_for` flash
  路径，原表现零变化；G4 摘要事件照旧喂内核（`test_agent_rhythm_summary_fed_on_third_turn`
  钉住），里程碑轮的「突然开心」只替换该轮决策的表现，不新增事件。
