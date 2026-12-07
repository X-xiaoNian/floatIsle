# 插件系统 · 一阶段施工单

> **状态：已完成（2026-12-07）。** 落地：`core/plugin.py`（PluginManager）+ `floatisle/plugins/`
> （内置目录，目前只有包占位）+ `app.py` 在 Island 构造前 `load_enabled()` 拼页 +
> 设置页「服务」组插件卡片 + `tests/test_plugins.py`（9 例，总基线 447）。
> 验收对照 §7：1 / 3 / 4 / 5 满足；**2 未真机验**——为不给开发样例多打断两次桌面，
> 改由离屏探针验证真目录加载、真 `Page` 构造与渲染（`data/plugins/hello.py`，验完已删），
> 导航过滤 / 右键菜单机制与原生页同一条路径（`test_desktop.py` 覆盖）。
> 与施工单的差异：① key 去重集合是**跨插件共享**的（测试抓出过按插件各建一份的漏洞，
> 两个插件返回同 key 页面会都通过）；② 设置页用裸 `Switch` 而非 `_switch`（要自定义
> 「（重启后生效）」的提示文案）；③ 插件的设置页标题 / 描述读**模块级** `title` /
> `description`（未 import 时回退插件名）——README 示例因此带上了 `title =` 一行。

**目的**：把 `docs/plugins/README.md`（设计稿，本文的**唯一设计依据**）的 §8「实现顺序」落成可执行的施工单。
**范围**：只做**一阶段**——「启动时加载 + 重启生效 + 设置页开关」。运行时热插拔是二阶段（设计稿 §6.3），本文只保证接口留好，不实现。
**版本**：草案 v1（2026-12-07）
**位置**：`docs/plugins/phase1-implementation.md`
**优先级**：第四个做（`docs/rest-coach/` → `docs/agent-watch/` → `docs/feishu-calendar/` → 本文）。

---

## 0. 已核实的事实（写代码前先读）

1. `cfg.get(key, default=None)` 对**不存在的键直接返回 default**（`core/config.py` 的 `get()`），
   `cfg.set()` 会自动建中间层 dict。所以插件自己的配置键（`plugins.<name>.*`）**不需要**进
   `DEFAULTS` 就能读写；只有 `plugins.enabled` 这个键本身要进三处（见 §4）。
2. `app.py` 的 `pages` 列表在 `Island(pages, ...)` 构造**之前**组装完成。一阶段「重启生效」
   意味着插件加载必须插在这个时点之前——插件页和九个原生页一起进 `Island` 构造，
   导航栏 / `hidden_pages` 过滤 / 右键菜单**全部自动**，不需要额外注册代码。
3. `floatisle/core/` **不许 import 业务模块**（分层红线）。`PluginManager` 放 `core/plugin.py`
   的前提是它只依赖标准库（`importlib` / `os` / `pathlib`）与 `cfg`；`ctx` 是运行时传入的参数，
   不是 import。插件代码里 `from floatisle.ui...` 是**插件自己**的 import，不算 core 违规。
4. 空 `__init__.py` 不需要 coding 头（仓库惯例）；非空新文件按「coding 行 → 空行 → docstring →
   `from __future__ import annotations`」的顺序。
5. 单实例锁与启动顺序：插件加载失败**绝不能**让主窗口起不来——每个插件的 `setup` 单独 try
   （设计稿 §4.2 第 6 条），失败记 `crash.warn` 并跳过。

## 1. `floatisle/core/plugin.py`

```python
class PluginManager:
    def __init__(self, ctx): ...
    def load_enabled(self) -> list[Page]   # 返回收集到的页面；app.py 拼进 pages 列表
    def list_all(self) -> list[dict]       # 设置页用：[{name, title, description, enabled, loaded}]
    def set_enabled(self, name: str, on: bool) -> None   # 一阶段只写 cfg，提示重启
```

加载规则：

| 项 | 规则 |
|----|------|
| 内置目录 | `floatisle/plugins/`（新建，放一个空 `__init__.py` 占位）；扫描其下的**单文件 .py 与子目录**，`_` 开头的跳过 |
| 外部目录 | `data/plugins/`（不存在就跳过，不创建——`data/` 是运行期目录，别在启动路径里做 IO 副作用） |
| 目录型插件 | 用 `importlib.util.spec_from_file_location(name, path/"__init__.py", submodule_search_locations=[path])` 构造 spec 后 `module_from_spec` + `spec.loader.exec_module`，**不动 `sys.path`**（污染全局命名空间是这步最大的坑） |
| 单文件插件 | 同上，不带 `submodule_search_locations` |
| 模块名 | 目录名 / 文件名去后缀 = 插件名；与内置冲突时外部让位内置，记 `crash.warn` |
| 启用判定 | `cfg.get("plugins.enabled", [])` 里的名字才 `setup`；**先 import 后判定**不成立——必须先判再 import，未启用的插件一个字节都不执行（设计稿原则 2） |
| 入口 | 模块级 `setup(ctx) -> list`；返回值里的非 `Page` 项丢弃并告警；可选模块级 `name` / `title` / `description`（缺省用插件名） |
| 异常 | import 或 `setup` 抛任何异常：`crash.warn("plugin/<名> 加载失败: ...")`，跳过，**继续加载下一个** |
| 页面 key 冲突 | 插件页 `key` 与原生九页或其它插件重复：丢弃该页（连同告警），插件其余页面照常进——错误隔离到页粒度 |
| 生命周期钩子 | 模块级 `shutdown(ctx)` 一阶段**不调用**（重启生效用不上），管理器只记录哪些插件有它，给二阶段留口 |

`load_enabled()` 的返回值就是页面列表；管理器自己**不碰** `ctx.pages`、不碰 `island`——
拼列表的主动权留给 `app.py`，core 不反向指挥装配。

## 2. `app.py` 接线（两处）

```python
# pages 列表组装完、Island 构造前：
from .core.plugin import PluginManager
ctx.plugins = PluginManager(ctx)
pages = pages + ctx.plugins.load_enabled()

# shutdown() 里（一阶段只做列表记录，不调 shutdown(ctx)，注释说明留给二阶段）：
# ctx.plugins 属纯内存对象，随进程退出，无需显式清理
```

服务依赖红线（`AGENTS.md` §2）：页面构造读 `ctx.*`，插件页在 `load_enabled()` 时被构造——
此时 16 个服务必须**已就绪**。所以 `ctx.plugins = PluginManager(ctx)` 的位置在现有
`pages` 列表组装语句之后（那里所有服务已挂好），不要提前。

## 3. 样例插件（开发期验证用，验完删）

设计稿 §8 第 4 步要求「最小示例插件验证流程」。按仓库「临时脚本用完理掉」的惯例：

- 验证期在 `data/plugins/hello.py` 写一个 20 行插件：一个 `Page` 子类（`key="hello"`、
  `glyph` 取 `theme.G` 里的现成码位、`height=120`），`setup` 里返回 `[HelloPage(ctx)]`，
  `cfg.get("plugins.hello.text", "你好，插件")` 读自己的配置键；
- 手动验收清单：空目录时启动行为与现在逐字节一致（对照 `data/floatisle.log` 无新增行）；
  `enabled` 加 `"hello"` 重启 → 导航栏多一项、页面能开、设置页列表出现；
  key 改成 `"home"` → 该页被丢弃且有告警、插件不连坐；`setup` 里手动抛异常 → 其余插件照常、
  主窗口照常起；
- 验完删 `data/plugins/hello.py`，配置还原。**不在仓库里留休眠的样例代码**
  （仓库对死代码的既定态度：`PerfService` 那类「写好了没人用」的东西就是要还的债）。

## 4. 配置（三处同步，不需要升 CONFIG_VERSION）

```json
"plugins": {
  "enabled": []
}
```

- 新增顶层键：`DEFAULTS`、`config.example.json`、README 配置段三处同步。
- 深合并会把 `plugins.enabled` 补给老配置，不涉及旧值改写，**不升 `CONFIG_VERSION`**
  （版本迁移只在「改已有键的默认值」时需要）。
- 插件自己的键（`plugins.<name>.*`）不进 `DEFAULTS`——插件没启用时 `get(key, default)`
  兜底，见 §0.1。

## 5. 设置页

「服务」组尾部加一组：每个发现的插件一行 `Row`（`title` + 描述 + `_switch`），
开关只写 `cfg.set("plugins.enabled", ...)` 并在旁边标「重启后生效」——一阶段不做运行时启停，
文案要诚实。`list_all()` 返回顺序按名字排序，保证每次进页顺序一致。

## 6. 测试（`tests/test_plugins.py`）

替身插件写在测试文件里（临时目录落一个 `hello.py`，`monkeypatch` 管理器的扫描目录——
扫描目录作为 `PluginManager` 的构造参数注入，生产代码不为此加钩子）：

- 空目录 → `load_enabled()` 返回 `[]`，`cfg` 不被写；
- 正常插件 → 返回 1 页、`key` 正确、`setup` 收到的 `ctx` 是同一个对象；
- `setup` 抛异常 → 返回 `[]`，不抛出；
- 页面 key 冲突 → 冲突页被丢弃，同类插件其它页保留；
- 未启用的插件 → 模块**不被 import**（在替身插件模块体里写副作用标记，断言标记未发生）；
- 外部与内置同名 → 内置胜出。

Qt 相关用例照 `tests/test_desktop.py` 抄（offscreen + `setUpClass` 建 `QApplication`）。

## 7. 验收标准（全部满足才算一阶段完成）

1. `plugins.enabled` 为空 / 目录不存在时，启动日志、导航栏、内存与现在完全一致。
2. 启用样例插件重启 → 页面出现、受 `hidden_pages` 控制、能被右键菜单隐藏。
3. 坏插件不拖累启动、不拖累其它插件。
4. 设置页能看到全部插件与开关状态，开关写入配置且标注重启生效。
5. 质量门通过；`docs/PROJECT.md` 代码地图补 `core/plugin.py` 与 `floatisle/plugins/`；
   README 的「有什么」补插件一节（含「怎么写一个插件」三行示例，指向设计稿 §4）。

## 8. 留给二阶段的口（本文只记录，不实现）

- 管理器记录每个插件的模块对象与其返回页面（`self._loaded[name] = (module, pages)`），
  二阶段的运行时禁用按这个表调 `shutdown(ctx)` + 从 `ctx.pages`/`island` 移除 + `refresh_pages()`；
- `set_enabled()` 一阶段写完配置就返回，签名不因为是二阶段而变。
