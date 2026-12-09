# -*- coding: utf-8 -*-
"""插件系统：启动时按配置加载，重启生效（热插拔只留口，不实现）。

设计依据：`docs/插件系统/接口规范.md`（长期契约基线）与 `docs/插件系统/实施路线图.md`
（阶段划分）。插件放两个位置：`floatisle/plugins/`（内置，随仓库发布）与
`data/plugins/`（用户自写，目录不存在就跳过，不在启动路径里做 IO 副作用）。

core 红线（AGENTS.md §2）：本模块只依赖标准库与 `cfg`，**不 import 任何业务模块**；
插件代码里的 `floatisle.*` import 是插件自己的事，不算 core 违规。因此页面合法性
用鸭子判定（key/glyph/title/height 四个属性），不做 isinstance。管理器不碰
`ctx.pages` 与 island——页面列表的拼接主动权在 `app.py`，core 不反向指挥装配。

加载规则（接口规范 §2 / §4 / §8）：

- `plugins.enabled` 里的名字才 import；**未启用一个字节都不执行**；
- 模块名统一加 `floatisle_plugin_` 前缀走 `spec_from_file_location`，**不动 sys.path
  的搜索路径**（目录型靠 submodule_search_locations 支持相对导入）；
- 同名冲突外部让位内置；
- import / setup 逐插件 try，失败记 crash.warn 跳过，不拖累启动与别的插件；
- 页面 key 与原生页面或其它插件重复：只丢该页，插件不连坐（错误隔离到页粒度）。

P1（施工单-P1-上下文接口.md）：`setup` 收到的不再是裸宿主 ctx，而是每插件一个的
`PluginContext` 门面——`plugin_id` / `api_version` 只读身份 + `ctx.log` 日志入口
（复用 crash.note/warn，自动带 plugin/{id} 前缀），其余属性动态透传宿主；
旧插件与插件页面按原方式访问服务不受影响。

P2（施工单-P2-插件独立配置.md）：门面新增 `ctx.config`（`PluginConfig`）——按
plugin_id 严格隔离的配置读写，单文件落 `data/plugins_config.json`（与主配置
物理隔离；惰性加载零 IO、原子写、损坏抢救，全部对齐主配置机制）；键值限
JSON 兼容类型，插件无任何途径跨命名空间或写入主程序配置。

P3（施工单-P3-生命周期管理.md）：可选模块级钩子 `on_start(ctx)` / `on_stop(ctx)`。
`start_all()` 由 app.py 在「island 已显示 + 服务已 start」后调用；`stop_all()` 由
shutdown() 最先调用，幂等且按加载逆序清理。阻塞限制是**契约口径**：钩子必须
快速返回，插件违约仍可能阻塞主程序退出——管理器捕获异常 / 隔离插件 / 保证
退出钩子最多调用一次，但不承诺中断无限阻塞（Python 无法安全终止插件代码）。
状态簿记见 `states()`；`_loaded` 表只是 `(module, pages)` 的存量记录，生命周期
以 `_states` / `_order` / `_facades` 为准。

P4（施工单-P4-事件与后台任务.md）：门面新增 `ctx.events` / `ctx.tasks`。

- 事件：只有 `_PLUGIN_EVENTS` 目录里登记的四路环境信息流入公共 API
  （media.changed / notify.notified / mail.new_mail / stocks.alert）——正是主程序
  生命感适配层自己也在消费的四路信号；插件自定义事件必须发在
  `plugin.<自身id>.<名>` 命名空间。订阅返回可释放句柄，stop_all 统一退订；
  分发永远在 Qt 主线程（跨线程发射经 bg.ui 投递），载荷按订阅者各给独立
  深拷贝；回调异常逐个隔离；同名递归发布拒绝、嵌套超限拒绝。
- 后台任务：复用 `core/bg.py` 的共享线程池（`submit_bg`），不另建线程设施；
  句柄给状态 / 协作取消请求 / 结果与异常读取；工作函数签名 `fn(task, *args)`
  （第一个参数即句柄，开局可读取消状态）；单插件在册任务有上限（拒绝
  策略可观测）；提交与关闸同锁协调（close 后必拒新任务、提交失败不留登记）；
  取消是**协作式**语义——不宣称可强杀线程。stop_all 顺序：
  先拒新任务提交，再请求取消在册任务，最后释放订阅，然后才跑 on_stop 钩子
  （钩子在一个不再收事件、任务已被请求停止的安静环境里清理）。

P5（施工单-P5-依赖声明与检查.md）：可选 `plugin.json` 元信息 + 依赖声明的静态检查，
全部在 `core/plugdeps.py`（同包，纯标准库，不 import 插件代码）。要点：

- 元信息读取与依赖检查都发生在 `_import` **之前**；不满足的插件标 `blocked`、
  不 import、不执行任何入口代码，原因进 `_reports` 与 crash.warn；
- 三种模式里 `shared` / `hybrid` 都只是「检查主程序当前环境」，`isolated` 明确判为
  检查器不支持（没有独立环境与子进程，不在同进程里假装隔离）；
- 插件间依赖只检查「存在 + 已启用」，**不自动启用**；声明里的依赖目标必须在
  静态检查里真的可用，不可用就顺着依赖链把依赖者一起 blocked（C → B → A，
  A 死则 B、C 都不加载，原因里指出第一现场的那个插件）；
- 运行时再复核一次：按拓扑序执行前，声明的每个依赖都必须是 `loaded`（import 与
  setup 都成功），否则当前插件标 blocked、记 STATUS_UNAVAILABLE、入口代码不执行；
  该状态继续沿依赖链传播，与本插件无依赖关系的插件照常加载；
- 环与环下游一律 blocked，通过检查的按拓扑序加载（无依赖时顺序与按名排序一致）；
- 不跑安装命令、不改 sys.path / sys.modules、不动主程序依赖清单。
"""
from __future__ import annotations

import functools
import importlib.util
import json
import math
import os
import sys
import threading
import time
import traceback
from concurrent.futures import CancelledError
from copy import deepcopy
from pathlib import Path

from . import crash
from . import plugdeps
from .bg import on_ui_thread, submit_bg, ui as _route_ui
from .config import DATA_DIR, cfg

PAGE_ATTRS = ("key", "glyph", "title", "height")
_BUILTIN_DIR = Path(__file__).resolve().parent.parent / "plugins"

#: 依赖链原因串的截断长度。多层传播会把上游原因一层层嵌进括号里，
#: 不截断会写出几百字符的单行诊断；截断只影响引用的那一段，第一现场的
#: 报告（`_reports[根插件]`）永远是完整原文。
_REASON_CLIP = 120


def _clip(text: str, limit: int = _REASON_CLIP) -> str:
    """把原因串压到一行、限长，供依赖链引用；空输入返回「未知原因」。"""
    flat = " ".join(str(text or "").split())
    if not flat:
        return "未知原因"
    return flat if len(flat) <= limit else flat[:limit] + "…"


#: 插件 API 版本的唯一权威定义（施工单 P1 §3.1）。语义变化时升版本，不回退。
PLUGIN_API_VERSION = 1

#: 诊断用的失败阶段标识（P6）。界面按这张表给中文名，别在界面里自己拼字符串——
#: 阶段名是管理器的事实，UI 只负责翻译。
STAGE_METADATA = "metadata"       # plugin.json 读取 / 结构校验
STAGE_DEPS = "deps"               # 依赖检查（包 / 插件 / 模式 / API 版本）
STAGE_IMPORT = "import"           # 模块导入
STAGE_SETUP = "setup"             # setup(ctx) 与页面收集
STAGE_START = "start"             # on_start 钩子
STAGE_STOP = "stop"               # on_stop 钩子

STAGE_LABELS = {
    STAGE_METADATA: "元信息",
    STAGE_DEPS: "依赖检查",
    STAGE_IMPORT: "导入",
    STAGE_SETUP: "setup",
    STAGE_START: "启动钩子",
    STAGE_STOP: "退出钩子",
}

#: 界面状态码（P6）。全部由真实簿记推出：开关读 `cfg`，加载结果读 `_states`，
#: 失败阶段读 `_stages`，元信息错误读 `read_manifest()`。没有后端事实的状态
#: （「热重载中」「已卸载」这类）不在这张表里，界面也不许自己编。
UI_DISABLED = "disabled"              # 开关未开，本次进程也没有加载过
UI_RUNNING_DISABLED = "running_disabled"   # 开关已关，但本次进程仍在跑（重启后停用）
UI_PENDING = "pending"                # 开关开了，但本次进程还没尝试加载（重启后生效）
UI_LOADED = "loaded"                  # import + setup 成功
UI_STARTED = "started"                # on_start 也过了
UI_STOPPED = "stopped"                # 退出钩子跑完
UI_FAILED = "failed"                  # 导入 / setup / on_start 抛错
UI_BLOCKED_DEPS = "blocked_deps"      # 依赖检查没过，或被不可用的依赖连坐
UI_BLOCKED_META = "blocked_meta"      # plugin.json 读不出来或结构非法

UI_STATUS_LABELS = {
    UI_DISABLED: "未启用",
    UI_RUNNING_DISABLED: "当前仍在运行 · 重启后停用",
    UI_PENDING: "已启用 · 待重启生效",
    UI_LOADED: "已加载",
    UI_STARTED: "已启动",
    UI_STOPPED: "已停止",
    UI_FAILED: "启动失败",
    UI_BLOCKED_DEPS: "依赖不满足",
    UI_BLOCKED_META: "元信息错误",
}


#: 生命周期上「此刻确实在这个进程里跑着」的状态。关掉开关不会让它们退回去——
#: 加载与卸载都只在启动时发生，`_states` 必须照实记，界面不许替它改口。
_UI_RUNNING_STATES = ("loaded", "started", "stopping")

#: setup 之后才炸的阶段。它们同样意味着「本进程里还留着东西」：`setup()` 已经
#: 返回、页面已挂进 `self.pages`、门面已记在 `_loaded`，只是 `on_start` 没跑完。
#: 导入 / setup 失败则相反——没有页面、没有门面，进程里什么都没留下，所以那两种
#: 失败关掉开关后仍然如实显示「未启用」（复审单 2026-12-09 第二轮）。
_UI_FAILED_RUNNING_STAGES = (STAGE_START,)


def _ui_holds_resources(state: str, stage: str) -> bool:
    """本次进程是否还持有这个插件的已加载资源（决定关开关后的措辞）。"""
    if state in _UI_RUNNING_STATES:
        return True
    return state == "failed" and stage in _UI_FAILED_RUNNING_STAGES


def plugin_status(*, enabled: bool, state: str = "", stage: str = "",
                  manifest_problem: str = "") -> tuple[str, str]:
    """把「开关 + 生命周期状态 + 失败阶段」压成一个状态码与中文名。

    优先级说明：`manifest_problem` 是**文件层面**的缺陷（JSON 坏了 / 字段类型不对），
    与启不启用无关，所以它压在开关之上；其余先看「此刻是否真在跑」，再看开关——
    开关只写配置、卸载要等重启，所以「已加载 / 已启动 + 开关已关」是一个真实且
    常见的中间态，必须自成一档，不能跟「从没启用过」混成一句话（复审单 2026-12-09）。
    `on_start` 抛错的插件按同一把尺子处理：`setup()` 已经返回、页面还挂在窗口里，
    进程确实仍持有它的资源，关掉开关只能说「重启后停用」；导入 / setup 失败则
    `setup()` 没跑完，没有页面也没有门面，关掉开关如实说「未启用」
    （复审单 2026-12-09 第二轮）。
    从没参与过加载的插件（`state` 为空或 `disabled`）开关没开才说「未启用」，
    把它标成「启动失败」是凭空造状态（施工单 P6 §4/§5）。

    返回 `(code, label)`：`code` 供界面挑颜色，`label` 直接显示，界面不做二次翻译。
    """
    if manifest_problem:
        return UI_BLOCKED_META, UI_STATUS_LABELS[UI_BLOCKED_META]
    if _ui_holds_resources(state, stage):
        # 跑着就是跑着。开关关了只表示「下次启动不加载」，不是「现在已停用」。
        if not enabled:
            return (UI_RUNNING_DISABLED,
                    UI_STATUS_LABELS[UI_RUNNING_DISABLED])
        if state == "failed":
            return UI_FAILED, UI_STATUS_LABELS[UI_FAILED]
        if state == "loaded":
            return UI_LOADED, UI_STATUS_LABELS[UI_LOADED]
        if state == "started":
            return UI_STARTED, UI_STATUS_LABELS[UI_STARTED]
        return UI_STOPPED, UI_STATUS_LABELS[UI_STOPPED]
    if not enabled:
        # 这里只剩「本次进程没跑起来」的那批：没启用、导入/setup 失败、依赖被拦。
        # 失败过的插件关掉开关后如实显示未启用——它本来也没在跑。
        return UI_DISABLED, UI_STATUS_LABELS[UI_DISABLED]
    if state in ("stopping", "stopped"):
        return UI_STOPPED, UI_STATUS_LABELS[UI_STOPPED]
    if state == "failed":
        return UI_FAILED, UI_STATUS_LABELS[UI_FAILED]
    if state == "blocked":
        if stage == STAGE_METADATA:
            return UI_BLOCKED_META, UI_STATUS_LABELS[UI_BLOCKED_META]
        return UI_BLOCKED_DEPS, UI_STATUS_LABELS[UI_BLOCKED_DEPS]
    # 开关开了但还没有加载结果：本次进程启动时它还不存在（手动重扫才发现的），
    # 或者 `load_enabled()` 尚未跑过。这张表里唯一诚实的说法就是「待重启生效」。
    return UI_PENDING, UI_STATUS_LABELS[UI_PENDING]


#: 全部插件配置共用的落盘文件（P2）。与主程序 config.json 物理隔离，data/ 不进仓库。
_PLUGIN_CONFIG_FILE = DATA_DIR / "plugins_config.json"


class PluginLog:
    """插件作用域日志入口（P1 公共 API）。复用 crash.note/warn，每条自动带
    `plugin/<id>` 前缀；crash 没有独立 error 档，error 与 warning 同走 crash.warn
    （`!!` 标记行）。自身任何故障都只丢当条日志——不能反向影响插件加载与主程序
    （接口规范 §8）。

    实例只读：`__setattr__` / `__delattr__` 一律拒写，防插件改 `_prefix` 伪造
    日志身份。`object.__setattr__` / C 级手段不在防线内——同进程无沙箱是
    规范 §1 的前提，防的是普通插件代码的赋值与删除。
    """

    __slots__ = ("_prefix",)

    def __init__(self, plugin_id: str):
        object.__setattr__(self, "_prefix", f"plugin/{plugin_id}")

    def __setattr__(self, name, value):
        raise AttributeError(f"PluginLog 只读，拒绝写入 {name!r}")

    def __delattr__(self, name):
        raise AttributeError(f"PluginLog 只读，拒绝删除 {name!r}")

    def _emit(self, text, is_warn: bool = False, tb: str | None = None) -> None:
        try:
            line = f"{self._prefix} {text}"
            if tb:
                line += f"\n{tb}"
            (crash.warn if is_warn else crash.note)(line)
        except Exception:  # noqa: BLE001
            pass                                  # 日志设施坏了，只丢这一条

    def info(self, message) -> None:
        self._emit(message)

    def warning(self, message) -> None:
        self._emit(message, is_warn=True)

    def error(self, message) -> None:
        self._emit(message, is_warn=True)

    def exception(self, message) -> None:
        """应在 except 块内调用；附带当前异常栈（栈外调用只有 "NoneType: None"）。"""
        self._emit(message, is_warn=True, tb=traceback.format_exc())


#: PluginContext 上禁止插件赋值 / 删除的名字：身份字段、内部槽位、日志、配置
#: 与 P4 设施入口。
_LOCKED_ATTRS = frozenset({"plugin_id", "api_version", "_pid", "_host", "log",
                           "config", "events", "tasks"})


class PluginConfigStore:
    """全部插件配置的落盘仓（P2）：单文件 `data/plugins_config.json`，按
    plugin_id 分命名空间 `{ "<id>": {键: 值} }`。

    复用主配置的原子写模式（`.tmp` + `os.replace`）与 RLock（对齐
    `core/config.py` `Config.save`）。惰性加载：没有插件碰配置就零 IO、不建
    文件（接口规范 §8）。异常策略（施工单 P2 §4 / 复审修正）：

    - 整文件缺失按空配置；
    - 整文件读不动 / JSON 损坏 / 根非对象——原文另存
      `plugins_config.broken-<时间戳>[-N].json` 后按空继续；
    - **部分命名空间损坏**（值非字典）——原文同样另存留档，丢弃坏命名空间、
      保留其余，并把清洗后的状态写回盘上自愈；
    - 任何一种都不拖累启动；
    - `set` / `delete` **先原子落盘、成功才提交内存**——写入失败时磁盘与内存
      都停在旧值（复审修正 2）。
    """

    def __init__(self, path: Path | None = None):
        self._path = path if path is not None else _PLUGIN_CONFIG_FILE
        self._lock = threading.RLock()
        self._data: dict | None = None       # None = 尚未加载

    # ------------------------------------------------------------ 加载与抢救
    def _ensure(self) -> None:
        """锁内惰性加载；损坏按上面分级策略降级，绝不抛出拖累调用方。"""
        if self._data is not None:
            return
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self._data = {}
            return
        except OSError as e:
            crash.warn(f"plugin-config 读取失败，按空配置继续：{e!r}")
            self._data = {}
            return
        try:
            parsed = json.loads(raw)
        except Exception as e:  # noqa: BLE001
            self._rescue(raw, f"JSON 解析失败：{e!r}")
            return
        if not isinstance(parsed, dict):
            self._rescue(raw, f"根不是对象（{type(parsed).__name__}）")
            return
        clean: dict = {}
        bad: list = []
        for pid, ns in parsed.items():
            if isinstance(pid, str) and isinstance(ns, dict):
                clean[pid] = ns
            else:
                bad.append(pid)
        if not bad:
            self._data = clean
            return
        saved = self._save_broken(raw)
        dropped = ", ".join(repr(p) for p in bad)
        if saved:
            crash.warn(f"plugin-config 部分命名空间损坏（{dropped}），已丢弃并保留"
                       f"其余命名空间；原文另存 {saved}")
        else:
            crash.warn(f"plugin-config 部分命名空间损坏（{dropped}），已丢弃并保留"
                       "其余命名空间（原文另存失败）")
        self._data = clean                   # 正常命名空间不受连坐
        try:
            self._flush_data(clean)          # 自愈：盘上换成清洗后的有效状态
        except OSError as e:
            crash.warn(f"plugin-config 清洗后写回失败（下次保存会再试）：{e!r}")

    def _save_broken(self, text: str) -> str | None:
        """损坏原文另存 `broken-<时间戳>[-N].json`；返回文件名，失败返回 None。"""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = self._path.with_name(f"{self._path.stem}.broken-{stamp}.json")
        n = 1
        while path.exists():
            n += 1
            path = self._path.with_name(f"{self._path.stem}.broken-{stamp}-{n - 1}.json")
        try:
            path.write_text(text, encoding="utf-8")
            return path.name
        except Exception:  # noqa: BLE001
            return None                       # 抢救失败也只能放弃，不能炸启动

    def _rescue(self, text: str, reason: str) -> None:
        """整文件读不动：原文另存一份再按空继续（对齐主配置 `_rescue` 的策略）。"""
        saved = self._save_broken(text)
        note = f"，原文另存 {saved}" if saved else "（原文另存失败，只能放弃）"
        crash.warn(f"plugin-config 损坏已按空配置继续（{reason}）{note}")
        self._data = {}

    # ------------------------------------------------------------ 读写（锁内）
    def get(self, plugin_id: str, key: str, default=None):
        with self._lock:
            self._ensure()
            ns = self._data.get(plugin_id)
            if ns is None or key not in ns:
                return default
            return deepcopy(ns[key])          # 独立副本：调用方改返回值不碰存储（复审修正 1）

    def set(self, plugin_id: str, key: str, value) -> None:
        with self._lock:
            self._ensure()
            ns = dict(self._data.get(plugin_id) or {})
            ns[key] = value
            new_data = dict(self._data)
            new_data[plugin_id] = ns
            self._flush_data(new_data)        # 先落盘……
            self._data = new_data             # ……成功才提交内存（复审修正 2）

    def delete(self, plugin_id: str, key: str) -> None:
        with self._lock:
            self._ensure()
            ns = self._data.get(plugin_id)
            if ns is None or key not in ns:
                return                        # 键本来就不存在：不动文件
            new_ns = dict(ns)
            del new_ns[key]
            new_data = dict(self._data)
            new_data[plugin_id] = new_ns
            self._flush_data(new_data)
            self._data = new_data

    def _flush_data(self, data: dict) -> None:
        """把给定快照原子写盘（不碰内存状态；set / delete 在成功后才提交）。"""
        text = json.dumps(data, ensure_ascii=False, indent=2)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self._path)


class PluginConfig:
    """单个插件的配置视图（P2 公共 API，见接口规范 §5）：绑定发现期注入的
    plugin_id，插件没有任何途径指定或窥视别的命名空间。

    - 键必须是非空 str；值必须 JSON 兼容（dict / list / str / bool / int /
      有限 float / None，嵌套同理，≤32 层），越界当场 TypeError / ValueError，
      不悄悄转字符串（施工单 P2 §3）。
    - `get` 缺键返回调用方 default；**存取双方都是深拷贝**（复审修正 1）——
      改 `get` 返回的嵌套对象、或 `set` 之后再改原对象，都不影响已持久化的值。
      `set` / `delete` 立即原子落盘，**先落盘成功才提交内存**（复审修正 2），
      落盘失败保留原值；键不变时 `delete` 不动文件；落盘失败先记 crash 诊断
      再向调用方抛 OSError——不静默假成功。
    - 实例只读：身份与仓引用不可替换（防线同 PluginContext）。
    """

    __slots__ = ("_store", "_pid")

    def __init__(self, store: PluginConfigStore, plugin_id: str):
        object.__setattr__(self, "_store", store)
        object.__setattr__(self, "_pid", plugin_id)

    def __setattr__(self, name, value):
        raise AttributeError(f"PluginConfig 只读，拒绝写入 {name!r}")

    def __delattr__(self, name):
        raise AttributeError(f"PluginConfig 只读，拒绝删除 {name!r}")

    @staticmethod
    def _check_value(value, depth: int = 0) -> None:
        if depth > 32:
            raise ValueError("配置嵌套超过 32 层")
        if value is None or isinstance(value, (str, bool, int)):
            return
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("配置不支持 NaN / Inf（JSON 无法稳定表达）")
            return
        if isinstance(value, dict):
            for k, v in value.items():
                if not isinstance(k, str):
                    raise TypeError(f"配置字典键必须是 str，得到 {type(k).__name__}")
                PluginConfig._check_value(v, depth + 1)
            return
        if isinstance(value, list):
            for v in value:
                PluginConfig._check_value(v, depth + 1)
            return
        raise TypeError(f"不支持的配置类型 {type(value).__name__}（只支持 JSON 兼容值）")

    def _key(self, key) -> str:
        if not isinstance(key, str) or not key:
            raise TypeError("配置键必须是非空 str")
        return key

    def get(self, key: str, default=None):
        return self._store.get(self._pid, self._key(key), default)

    def set(self, key: str, value) -> None:
        self._key(key)
        self._check_value(value)
        value = deepcopy(value)               # 独立副本：之后改原对象不影响存储
        try:
            self._store.set(self._pid, key, value)
        except OSError as e:
            crash.warn(f"plugin/{self._pid} 配置写入失败：{e!r}")
            raise

    def delete(self, key: str) -> None:
        try:
            self._store.delete(self._pid, self._key(key))
        except OSError as e:
            crash.warn(f"plugin/{self._pid} 配置删除失败：{e!r}")
            raise


# ===================================================================== P4
#
#: 主程序公开事件目录（P4 公共 API，施工单 P4 §2/§3）：事件名 → (服务名, 信号名)。
#: 只有这四路环境信息流入公共 API——它们正是主程序生命感适配层（ui/life_host.py）
#: 自己也在消费的信号族，载荷为服务原样 dict。未登记的名字不得冒充主程序事件；
#: 插件自定义事件只能发在 `plugin.<自身id>.<名>` 命名空间。载荷字段以各服务的
#: 发射处为准（services/media.py `_empty_state` / notify.py `notified.emit` /
#: mailcheck.py `new_mail.emit` / stocks.py `alert.emit`），文档见接口规范 §5.2。
_PLUGIN_EVENTS = {
    "media.changed": ("media", "changed"),
    "notify.notified": ("notify", "notified"),
    "mail.new_mail": ("mailcheck", "new_mail"),
    "stocks.alert": ("stocks", "alert"),
}

#: 事件分发嵌套深度上限：回调里再发布**别的**事件最多嵌套这么深，防事件循环
#: 失控；同一事件在分发栈上重复出现则无条件拒绝（见 PluginEventHub._dispatch）。
_EVENT_RECURSION_MAX = 8

#: 单插件「排队 + 运行中」任务的在册上限。超出 submit 当场 RuntimeError——
#: 可观测的拒绝策略（施工单 P4 §5），不静默排队膨胀。
_TASK_ACTIVE_MAX = 16


class _Subscription:
    """事件订阅句柄（P4 公共 API）：唯一公开动作 `cancel()`，幂等。

    句柄由 `ctx.events.subscribe` 返回；插件不必手动取消——stop_all 统一退订，
    但提前退订（如页面销毁时）是允许且推荐的。
    """

    __slots__ = ("_hub", "_sid", "_plugin", "_event", "_cb")

    def __init__(self, hub, sid: int, plugin_id: str, event: str, callback):
        object.__setattr__(self, "_hub", hub)
        object.__setattr__(self, "_sid", sid)
        object.__setattr__(self, "_plugin", plugin_id)
        object.__setattr__(self, "_event", event)
        object.__setattr__(self, "_cb", callback)

    def cancel(self) -> None:
        self._hub._cancel(self._sid)


class PluginEventHub:
    """主程序事件 → 插件回调的分发器（P4，`ctx.events` 的引擎）。

    线程模型（接口规范 §5 / 施工单 P4 §3）：分发永远在 Qt 主线程发生——
    源信号从后台线程发射（如 media.changed 的 floatisle-media 线程）时，
    槽先经 `bg.ui` 投递回主线程再分发；主线程发布则同步分发。回调因此全部
    在主线程同步执行，**契约要求回调快速返回**（耗时工作交给 ctx.tasks），
    回调异常逐个隔离并记录插件 ID 与事件名，不牵连其他订阅者。

    载荷契约：发布时整体深拷贝一次做快照（之后改原对象不影响投递内容），
    分发给每个订阅者再各给一份独立深拷贝——订阅者之间、订阅者与发布方之间
    不能通过载荷互通修改（施工单 P4 §3）。

    递归防护：回调里发布**同一**事件无条件拒绝；发布别的事件最多嵌套
    `_EVENT_RECURSION_MAX` 层，超限拒绝。均记诊断、不影响已入栈层的分发。

    惰性接线：某事件第一个订阅出现才 connect 主程序信号，最后一个订阅取消
    即 disconnect——无订阅时对主程序零连接、零回调（接口规范 §8 空载成本）。
    接线失败（来源服务缺失 / connect 抛错）时本次订阅**整体回滚**——不留无效
    订阅、不留残留 `_slots`，异常向调用方明确抛出；修复来源后重新订阅即恢复。
    """

    def __init__(self, host):
        self._host = host                    # 宿主 ctx：_wire 时按目录查服务信号
        self._subs: dict[str, dict[int, _Subscription]] = {}   # 事件 → {sid: 句柄}
        self._slots: dict[str, object] = {}  # 已接线事件的槽（disconnect 要同一对象）
        self._sid_seq = 0
        self._stack: list[str] = []          # 当前分发栈（主线程串行，无需加锁）
        self._closed = False                 # stop_all 后关闸

    # ------------------------------------------------------------ 插件侧
    def subscribe(self, plugin_id: str, event: str, callback) -> _Subscription:
        if self._closed:
            raise RuntimeError("事件设施已随插件系统退出关闭，拒绝新订阅")
        if not callable(callback):
            raise TypeError("事件回调必须可调用")
        if event not in _PLUGIN_EVENTS and not event.startswith("plugin."):
            raise ValueError(f"未登记的事件名 {event!r}：主程序事件以文档目录为准，"
                             "插件自定义事件必须使用 plugin. 前缀命名空间")
        for sub in self._subs.get(event, {}).values():
            if sub._plugin == plugin_id and sub._cb is callback:
                return sub                   # 重复订阅去重：返回既有句柄
        if event in _PLUGIN_EVENTS and event not in self._slots:
            self._wire(event)                # 先接线（复审修正）：失败即整体抛出，
                                             # 不登记无效订阅、不留残留 _slots；
                                             # 修复来源后重新订阅即恢复
        self._sid_seq += 1
        sub = _Subscription(self, self._sid_seq, plugin_id, event, callback)
        self._subs.setdefault(event, {})[sub._sid] = sub
        return sub

    def publish(self, plugin_id: str, event: str, payload=None) -> None:
        if self._closed:
            raise RuntimeError("事件设施已随插件系统退出关闭，拒绝发布")
        if event in _PLUGIN_EVENTS:
            raise ValueError(f"事件 {event!r} 是主程序保留事件，插件不得发布")
        if not event.startswith(f"plugin.{plugin_id}."):
            raise ValueError(f"插件只能发布自己命名空间内的事件 "
                             f"plugin.{plugin_id}.<名>，得到 {event!r}")
        payload = deepcopy(payload)          # 发布快照
        if not on_ui_thread():
            _route_ui(functools.partial(self._dispatch, event, payload))
            return
        self._dispatch(event, payload)

    # ------------------------------------------------------------ 分发（主线程）
    def _dispatch(self, event: str, payload) -> None:
        if self._closed:
            return
        if event in self._stack:
            crash.warn(f"事件 {event} 的递归发布被拒绝（回调内不得再发布同一事件）")
            return
        if len(self._stack) >= _EVENT_RECURSION_MAX:
            crash.warn(f"事件 {event} 的分发嵌套超过 {_EVENT_RECURSION_MAX} 层被拒绝")
            return
        self._stack.append(event)
        try:
            for sub in list(self._subs.get(event, {}).values()):
                data = deepcopy(payload) if payload is not None else None
                try:
                    sub._cb(data)
                except Exception as e:  # noqa: BLE001
                    crash.warn(f"plugin/{sub._plugin} 事件回调失败 event={event}: {e!r}")
        finally:
            self._stack.pop()

    def _on_signal(self, event: str, payload) -> None:
        """源信号槽：跨线程发射时投递回主线程，主线程发射时同步分发。"""
        if self._closed:
            return
        if not on_ui_thread():
            _route_ui(functools.partial(self._on_signal, event, payload))
            return
        self._dispatch(event, payload)

    # ------------------------------------------------------------ 接线
    def _wire(self, event: str) -> None:
        svc_name, sig_name = _PLUGIN_EVENTS[event]
        svc = getattr(self._host, svc_name, None)
        if svc is None:
            raise RuntimeError(f"事件 {event} 的来源服务 ctx.{svc_name} 不存在")
        slot = functools.partial(self._on_signal, event)
        getattr(svc, sig_name).connect(slot)
        self._slots[event] = slot

    def _unwire(self, event: str) -> None:
        slot = self._slots.pop(event, None)
        if slot is None:
            return
        svc_name, sig_name = _PLUGIN_EVENTS[event]
        svc = getattr(self._host, svc_name, None)
        if svc is not None:
            try:
                getattr(svc, sig_name).disconnect(slot)
            except (RuntimeError, TypeError):
                pass                         # 服务已销毁 / 连接已不存在：忽略

    # ------------------------------------------------------------ 清理
    def _cancel(self, sid: int) -> None:
        for event, table in list(self._subs.items()):
            if table.pop(sid, None) is not None:
                if not table:
                    self._subs.pop(event, None)
                    if event in self._slots:
                        self._unwire(event)
                return

    def cancel_plugin(self, plugin_id: str) -> None:
        for table in list(self._subs.values()):
            for sid, sub in list(table.items()):
                if sub._plugin == plugin_id:
                    self._cancel(sid)

    def close(self) -> None:
        """退出：全部退订并断开主程序信号；此后订阅 / 发布一律拒绝。"""
        self._closed = True
        for event in list(self._slots):
            self._unwire(event)
        self._subs.clear()
        self._stack.clear()


class PluginTask:
    """插件后台任务句柄（P4 公共 API）。

    状态机：queued → running → done / failed / cancelled。

    - `cancel()`：queued 任务真取消（工作函数不再执行，返回 True）；已在运行
      或已结束的任务只记录**协作式取消请求**（返回 False）——Python 无法安全
      终止线程，是否响应、何时响应由工作函数自行决定：句柄经 `submit` 作为
      **第一个参数**传给工作函数（`fn(task, *args)`），从开始执行起即可读
      `cancel_requested`。不宣称可强杀任意线程（施工单 P4 §4）。
    - `result(timeout=None)`：阻塞至结束后取值，失败重抛任务异常，被取消抛
      concurrent.futures.CancelledError。**勿在主线程不限时调用**（会卡 UI）。
    - `exception()`：结束后返回任务异常（未失败为 None），不阻塞。
    - 任务异常被捕获在句柄上并记 crash 诊断，不影响线程池与其他任务。
    """

    __slots__ = ("_hub", "_plugin", "_future", "_cancel_evt", "_lock",
                 "_state", "_result", "_exc")

    def __init__(self, hub, plugin_id: str):
        object.__setattr__(self, "_hub", hub)
        object.__setattr__(self, "_plugin", plugin_id)
        object.__setattr__(self, "_future", None)
        object.__setattr__(self, "_cancel_evt", threading.Event())
        object.__setattr__(self, "_lock", threading.Lock())
        object.__setattr__(self, "_state", "queued")
        object.__setattr__(self, "_result", None)
        object.__setattr__(self, "_exc", None)

    @property
    def plugin_id(self) -> str:
        return self._plugin

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def done(self) -> bool:
        return self.state in ("done", "failed", "cancelled")

    @property
    def cancel_requested(self) -> bool:
        return self._cancel_evt.is_set()

    def cancel(self) -> bool:
        """取消：queued 真取消返回 True；否则记录协作取消请求返回 False。"""
        if self.state in ("done", "failed", "cancelled"):
            return False
        self._cancel_evt.set()               # 无论如何都记上协作请求
        future = self._future
        if future is not None and future.cancel():
            with self._lock:
                if self._state == "queued":
                    self._state = "cancelled"
            self._hub._retire(self)
            return True
        return False

    def result(self, timeout=None):
        if self._future is not None:
            # cancelled → CancelledError；失败已由包装函数捕获，这里返回后读状态
            self._future.result(timeout)
        with self._lock:
            if self._state == "failed":
                raise self._exc
            return self._result

    def exception(self):
        with self._lock:
            return self._exc if self._state == "failed" else None


class PluginTasksHub:
    """插件后台任务登记处（P4，`ctx.tasks` 的引擎）。

    复用 `core/bg.py` 的共享线程池（`submit_bg`，8 workers，主程序既有设施），
    **不另建线程设施、不为插件预启线程**（接口规范 §8）；只在有任务提交时
    占用池线程。在册（排队 + 运行中）任务按插件计数，单插件超过
    `_TASK_ACTIVE_MAX` 时 submit 当场 RuntimeError（可观测拒绝策略）。

    退出顺序（施工单 P4 §5）：`close()` 先关闸拒绝新提交，再对在册任务逐个
    请求取消（queued 真取消、running 记协作请求）；**不 join、不等待**——
    与 on_stop 钩子同契约：任务必须快速完成并响应取消，违约仍可能拖住进程
    退出（线程池线程随解释器退出被 join，无法安全强杀）。
    """

    def __init__(self):
        self._active: dict[str, list[PluginTask]] = {}   # 插件 → 在册任务
        self._lock = threading.Lock()
        self._closed = False

    def submit(self, plugin_id: str, fn, *args) -> PluginTask:
        """提交后台任务；池线程执行 `fn(task, *args)`——`task` 是本任务句柄，
        工作函数**从第一条指令起**即可读 `cancel_requested` 协作响应取消
        （复审修正：不依赖 submit 返回之后才赋值的外部闭包变量）。

        关闸与登记共用 `self._lock`（复审修正）：closed 检查、上限检查、
        Future 获取与在册登记在同一锁段内完成——close() 与 submit() 并发时，
        要么本任务整体被拒（什么都不登记），要么 close 看到它时 Future 已在册
        可真取消；submit_bg 失败发生在登记之前，不遗留占名额的在册记录。
        """
        if not callable(fn):
            raise TypeError("后台任务必须可调用")
        with self._lock:
            if self._closed:
                raise RuntimeError("任务设施已随插件系统退出关闭，拒绝新任务")
            if len(self._active.get(plugin_id, ())) >= _TASK_ACTIVE_MAX:
                raise RuntimeError(
                    f"plugin/{plugin_id} 在册任务已达上限 {_TASK_ACTIVE_MAX}，"
                    "新任务被拒绝（等待已有任务完成或清理后再试）")
            task = PluginTask(self, plugin_id)
            task._future = submit_bg(self._run, task, fn, args)
            self._active.setdefault(plugin_id, []).append(task)
        return task

    # ------------------------------------------------------------ 池线程侧
    def _run(self, task: PluginTask, fn, args) -> None:
        with task._lock:
            task._state = "running"
        try:
            result = fn(task, *args)          # 句柄作第一个参数：开局即可读取消状态
        except Exception as e:  # noqa: BLE001
            with task._lock:
                task._state = "failed"
                task._exc = e
            crash.warn(f"plugin/{task._plugin} 后台任务失败: {e!r}")
        else:
            with task._lock:
                task._state = "done"
                task._result = result
        finally:
            self._retire(task)                # 无论成败（含取消请求后自行退出）都在册清零

    def _retire(self, task: PluginTask) -> None:
        with self._lock:
            lst = self._active.get(task._plugin)
            if lst is not None:
                try:
                    lst.remove(task)
                except ValueError:
                    pass
                if not lst:
                    self._active.pop(task._plugin, None)

    # ------------------------------------------------------------ 退出
    def cancel_all(self) -> None:
        with self._lock:
            tasks = [t for lst in self._active.values() for t in list(lst)]
        for t in tasks:
            t.cancel()

    def close(self) -> None:
        """退出关闸：先与 submit 同锁置 closed（此后提交必被拒），再请求取消
        全部在册任务（queued 真取消、running 记协作请求）——不 join、不等待。"""
        with self._lock:
            self._closed = True
        self.cancel_all()


class PluginEventsView:
    """`ctx.events`：绑定单个插件的订阅 / 发布视图（P4 公共 API）。"""

    __slots__ = ("_hub", "_pid")

    def __init__(self, hub: PluginEventHub, plugin_id: str):
        object.__setattr__(self, "_hub", hub)
        object.__setattr__(self, "_pid", plugin_id)

    def subscribe(self, event: str, callback) -> _Subscription:
        return self._hub.subscribe(self._pid, event, callback)

    def publish(self, event: str, payload=None) -> None:
        self._hub.publish(self._pid, event, payload)


class PluginTasksView:
    """`ctx.tasks`：绑定单个插件的后台任务提交视图（P4 公共 API）。

    任务在共享池线程执行 `fn(task, *args)`——第一个参数是本任务句柄，工作
    函数从第一条指令起即可读 `cancel_requested`（不依赖 submit 返回后才赋值
    的外部闭包变量）；要更新 UI，把回调经 `bg.ui`（或 Qt 信号）投递回主
    线程——不要在池线程碰 Qt 控件（接口规范 §5）。
    """

    __slots__ = ("_hub", "_pid")

    def __init__(self, hub: PluginTasksHub, plugin_id: str):
        object.__setattr__(self, "_hub", hub)
        object.__setattr__(self, "_pid", plugin_id)

    def submit(self, fn, *args) -> PluginTask:
        return self._hub.submit(self._pid, fn, *args)


class PluginContext:
    """每插件一个的上下文门面（P1 公共 API，见接口规范 §5）。

    - `plugin_id` / `api_version`：只读身份，由管理器按发现结果注入；
    - `log`：PluginLog 实例；
    - `config`：PluginConfig 实例（P2 落地）——绑定本插件的独立配置命名空间；
    - `events` / `tasks`：P4 设施视图——事件订阅 / 发布与后台任务提交，
      各自绑定本插件的 ID（事件命名空间、任务在册上限都按插件隔离）；
    - 其余属性一律 `__getattr__` 动态透传宿主 ctx——`ctx.island` / `ctx.pages`
      都是插件加载**之后**才挂上（app.py），必须透传引用，不能做属性快照。

    写入分类（复审二次修正）：
    - `_LOCKED_ATTRS` 里的身份字段、内部槽位、日志与配置入口只读，赋值 / 删除
      一律 AttributeError——插件不能改身份、换宿主引用、替换日志或配置视图
      （施工单验收「插件 ID 不可由插件代码覆盖」；`object.__setattr__` 级伪造
      不在防线内，同进程无沙箱是规范 §1 的前提）；
    - **其余属性赋值 / 删除原样透传宿主**，保持 P1 前旧共享命名空间行为：
      `ctx.foo = 1` 后宿主与所有门面都可见，`del ctx.foo` 同理。

    透传属于兼容层，不是插件稳定 API（规范 §5.1）：插件页面按旧方式读
    `ctx.media` 等继续工作，但新插件代码应只依赖上面几样与规范后续正式化的分组。
    """

    __slots__ = ("_host", "_pid", "log", "config", "events", "tasks")

    def __init__(self, host, plugin_id: str, store: PluginConfigStore,
                 events_hub: PluginEventHub, tasks_hub: PluginTasksHub):
        object.__setattr__(self, "_host", host)
        object.__setattr__(self, "_pid", plugin_id)
        object.__setattr__(self, "log", PluginLog(plugin_id))
        object.__setattr__(self, "config", PluginConfig(store, plugin_id))
        object.__setattr__(self, "events", PluginEventsView(events_hub, plugin_id))
        object.__setattr__(self, "tasks", PluginTasksView(tasks_hub, plugin_id))

    def __setattr__(self, name, value):
        if name in _LOCKED_ATTRS:
            raise AttributeError(f"PluginContext 身份字段只读，拒绝写入 {name!r}")
        setattr(self._host, name, value)      # 其余属性：保持旧宿主共享行为

    def __delattr__(self, name):
        if name in _LOCKED_ATTRS:
            raise AttributeError(f"PluginContext 身份字段只读，拒绝删除 {name!r}")
        delattr(self._host, name)

    @property
    def plugin_id(self) -> str:
        return self._pid

    @property
    def api_version(self) -> int:
        return PLUGIN_API_VERSION

    def __getattr__(self, name):
        # 只在常规查找失败时触发；宿主没有该属性就自然抛 AttributeError
        return getattr(self._host, name)


class PluginManager:
    """扫描、按配置加载、收集页面。一阶段不提供运行时启停。

    P5：启用插件在 `_import` **之前**先过 `core.plugdeps` 的元信息 + 依赖检查，
    不通过的标 `blocked` 并跳过导入；通过检查的按插件间依赖拓扑序加载。
    """

    def __init__(self, ctx, builtin_dir: Path | None = None, external_dir: Path | None = None,
                 config_path: Path | None = None, env=None):
        self.ctx = ctx
        self.builtin_dir = builtin_dir if builtin_dir is not None else _BUILTIN_DIR
        self.external_dir = external_dir if external_dir is not None else DATA_DIR / "plugins"
        self.config_store = PluginConfigStore(config_path)   # 惰性：不碰配置就零 IO
        self.pages: list = []                 # load_enabled 收集到的页面
        self._all: dict[str, object] = {}     # name -> module（仅已启用过的）
        self._loaded: dict[str, tuple] = {}   # name -> (module, pages)，存量记录（list_all 兼容）
        # ---- P3 生命周期簿记（真实状态，非 UI 文案）----
        self._states: dict[str, str] = {}     # name -> disabled/blocked/loaded/started/failed/stopping/stopped
        self._order: list[str] = []           # 到达 loaded 的插件，按加载顺序（退出逆序用它）
        self._facades: dict[str, PluginContext] = {}   # name -> setup 成功后发给它的门面
        self._stopped = False                 # stop_all 已执行过：退出幂等闸
        # ---- P4 事件 / 任务设施（纯 Python 对象，无线程无定时器；空插件零开销）----
        self._events_hub = PluginEventHub(ctx)
        self._tasks_hub = PluginTasksHub()
        # ---- P5 依赖检查 ----
        self.env = env                        # 环境快照注入（测试用）；None = 启动时现取
        self._reports: dict[str, plugdeps.DependencyReport] = {}   # name -> 检查结果
        # ---- P6 诊断（界面用；与生命周期状态分开记，避免把「依赖满足」当「运行正常」）----
        self._stages: dict[str, str] = {}     # name -> 失败/停下所在阶段（"" = 未涉及）
        self._errors: dict[str, str] = {}     # name -> 一句话错误摘要
        self._scans = 0                       # 手动重新扫描次数（只读目录，不加载）
        self._found: dict[str, Path] | None = None   # 发现快照；None = 还没有人扫过

    # ------------------------------------------------------------ 发现
    def discover(self) -> list[tuple[str, Path]]:
        """内置 + 外部两个目录里的插件，按名排序；同名内置胜出。

        目录型必须带 `__init__.py`；`_` 开头的条目与 `__pycache__` 跳过；
        `floatisle/plugins/__init__.py`（包占位）不是插件。
        """
        found: dict[str, Path] = {}
        bases = ((self.builtin_dir, True), (self.external_dir, False))
        for base, is_builtin in bases:
            if not is_builtin and not base.is_dir():
                continue                      # data/plugins 不存在就跳过，不创建
            if not base.is_dir():
                continue
            for entry in sorted(base.iterdir()):
                name = entry.name
                if name.startswith("_") or name == "__pycache__":
                    continue
                if entry.is_file() and entry.suffix == ".py":
                    found.setdefault(entry.stem, entry)
                elif entry.is_dir() and (entry / "__init__.py").is_file():
                    found.setdefault(entry.name, entry)
        return sorted(found.items())

    def plugin_dirs(self) -> list[dict]:
        """两个插件目录的真实位置（界面用来告诉用户「东西放哪」）。

        路径全部来自本对象实际持有的 `builtin_dir` / `external_dir`，不由界面拼字符串，
        也不假设 `data/` 一定叫这个名字——`DATA_DIR` 变了这里跟着变。
        """
        out = []
        for path, label, hint in ((self.external_dir, "自写插件", "放这里，不进仓库"),
                                  (self.builtin_dir, "内置插件", "随程序自带，通常为空")):
            try:
                exists = path.is_dir()
            except OSError:  # noqa: BLE001  —— 目录不可读也只影响显示
                exists = False
            out.append({"path": str(path), "label": label, "hint": hint, "exists": exists})
        return out

    def skipped(self) -> list[dict]:
        """目录里看着像插件、但 `discover()` 不会收的条目（P6「入口无效」诊断）。

        两种典型：目录缺 `__init__.py`（复制时漏了文件，或解压成了一层多余外壳），
        以及 `_` 开头的条目被当成私有内容跳过。这两类在界面上原本完全不可见——
        用户放好插件却发现列表里没有它，无从查起，所以单独列出来。

        读的是发现快照对应的两个目录，不 import、不执行任何插件代码。
        """
        out: list[dict] = []
        for base in (self.external_dir, self.builtin_dir):
            try:
                if not base.is_dir():
                    continue
                entries = sorted(base.iterdir())
            except OSError as e:  # noqa: BLE001 —— 目录不可读就在这块报一条
                out.append({"name": base.name, "path": str(base),
                            "reason": f"目录无法读取：{e}", "kind": "dir"})
                continue
            for entry in entries:
                name = entry.name
                if name == "__pycache__":
                    continue
                if entry.is_file():
                    if name.startswith("_") or entry.suffix != ".py":
                        out.append({"name": name, "path": str(entry),
                                    "reason": "不是 .py 文件（或以 _ 开头，视为私有）",
                                    "kind": "file"})
                    continue
                if entry.is_dir():
                    if not (entry / "__init__.py").is_file():
                        out.append({"name": name, "path": str(entry),
                                    "reason": "目录里没有 __init__.py，不会当成插件",
                                    "kind": "dir"})
                    continue
                out.append({"name": name, "path": str(entry),
                            "reason": "既不是文件也不是目录", "kind": "other"})
        return out

    def rescan(self) -> list[dict]:
        """手动重新扫描：只重读两个目录，刷新发现快照，**不加载也不卸载任何插件**。

        不 import、不跑 setup、不改 `plugins.enabled`、不碰生命周期状态——已加载的插件
        保持原样，新出现的插件只是「被发现」，要生效仍然得启用 + 重启（施工单 P6 §7）。
        """
        self._found = dict(self.discover())
        self._scans += 1
        crash.note(f"plugin 手动重新扫描：发现 {len(self._found)} 个插件（不加载）")
        return self.list_all()

    def discovered(self) -> dict[str, Path]:
        """发现快照：最近一次 `load_enabled()` / `rescan()` 的结果；没扫过就现扫一次。"""
        if self._found is None:
            self._found = dict(self.discover())
        return dict(self._found)

    # ------------------------------------------------------------ 配置
    def enabled(self) -> list[str]:
        raw = cfg.get("plugins.enabled")
        if not isinstance(raw, (list, tuple)):
            return []
        return [str(x) for x in raw if isinstance(x, str) and x]

    def set_enabled(self, name: str, on: bool) -> None:
        """写 plugins.enabled。一阶段重启生效，这里只管配置。"""
        cur = self.enabled()
        if on and name not in cur:
            cur.append(name)
        elif not on and name in cur:
            cur.remove(name)
        cfg.set("plugins.enabled", cur)

    # ------------------------------------------------------------ 加载
    def load_enabled(self, existing_keys=None) -> list:
        """按 plugins.enabled 加载插件，返回页面列表给 app.py 拼进 pages。

        `existing_keys` 是原生页面的 key 集合（app.py 传入）；页面撞 key 时只丢该页、
        插件不连坐，且同一次调用里先加载的插件占住的 key 后来的插件让位。
        管理器不自己构造 Island，也不改 ctx.pages。

        P5 顺序：先逐个读 `plugin.json` + 核对依赖（纯静态，不 import 插件），把
        不通过的标 `blocked` 并跳过导入；通过检查的按插件间依赖拓扑序加载——无
        依赖声明时顺序与 `discover()` 的按名排序完全一致（旧测试依赖这一点）。
        """
        existing = set(existing_keys or ())
        self.pages = []
        want = set(self.enabled())
        if not want:
            return self.pages                 # 空配置：连目录都不扫，零开销
        # 重新加载 = 生命周期与设施重来一遍（正常只在启动时调用一次）
        self._states.clear()
        self._order.clear()
        self._facades.clear()
        self._reports.clear()
        self._stages.clear()
        self._errors.clear()
        self._stopped = False
        self._events_hub = PluginEventHub(self.ctx)
        self._tasks_hub = PluginTasksHub()
        found = dict(self.discover())
        self._found = found                   # 发现快照：界面重扫 / 列列表都读它，不再重复扫盘
        taken = set(existing)                 # 跨插件累积：先加载的插件占住的 key，后来的让位
        for name in found:
            if name not in want:
                self._states[name] = "disabled"    # 未启用：不读元信息、不 import
        # ---- P5：静态依赖检查（发生在任何 _import 之前）----
        env = self.env if self.env is not None else plugdeps.Env.from_runtime()
        edges: dict[str, list[str]] = {}
        unavailable: dict[str, str] = {}      # 静态检查判死的插件 → 原始原因
        for name in sorted(n for n in found if n in want):
            meta, problem = plugdeps.read_manifest(name, found[name])
            if problem is not None:
                report = plugdeps.invalid_report(name, problem)
            else:
                report = plugdeps.check(name, meta, env, set(found), want,
                                        PLUGIN_API_VERSION)
            self._reports[name] = report
            # 声明照样记下来：依赖者也在表里，故障才能顺着依赖链传下去
            edges[name] = plugdeps.declared_plugin_deps(meta)
            if report.ok:
                continue
            self._states[name] = "blocked"
            # P6 诊断：元信息读坏与「依赖不满足」是两件事，阶段要分开记
            self._stage_of(name, STAGE_METADATA if problem is not None else STAGE_DEPS,
                           report.summary())
            unavailable[name] = _clip(report.summary())
            crash.warn(f"plugin/{name} 依赖检查未通过，跳过加载：{report.summary()}")
        order, blocked = plugdeps.plan_load(edges, unavailable)
        root = dict(unavailable)              # 故障第一现场，供链条引用
        reason_of: dict[str, str] = {}
        for name, reason in blocked.items():
            self._states[name] = "blocked"
            self._reports[name].fail(plugdeps.STATUS_UNAVAILABLE, reason)
            reason_of[name] = _clip(reason)
            root.setdefault(name, reason_of[name])
            self._stage_of(name, STAGE_DEPS, reason)
            crash.warn(f"plugin/{name} 依赖不可用，跳过加载：{reason}")
        # ---- 加载（拓扑序；每步都复核依赖是否真的就绪）----
        for name in order:
            dep = self._unready_dep(edges.get(name) or ())
            if dep is not None:
                reason = f"依赖插件 {dep} 未就绪（{root.get(dep, '未加载')}）"
                self._states[name] = "blocked"
                self._reports[name].fail(plugdeps.STATUS_UNAVAILABLE, reason)
                reason_of[name] = _clip(reason)
                root.setdefault(name, root.get(dep, reason_of[name]))
                self._stage_of(name, STAGE_DEPS, reason)
                crash.warn(f"plugin/{name} 依赖不可用，跳过加载：{reason}")
                continue
            path = found[name]
            try:
                module = self._import(name, path)
            except Exception as e:  # noqa: BLE001
                self._states[name] = "failed"
                reason_of[name] = f"加载失败（导入）：{e!r}"
                root.setdefault(name, _clip(reason_of[name]))
                self._stage_of(name, STAGE_IMPORT, reason_of[name])
                crash.warn(f"plugin/{name} 导入失败: {e!r}")
                continue
            self._all[name] = module
            try:
                pages = self._setup(name, module, taken)
            except Exception as e:  # noqa: BLE001
                self._states[name] = "failed"
                reason_of[name] = f"加载失败（setup）：{e!r}"
                root.setdefault(name, _clip(reason_of[name]))
                self._stage_of(name, STAGE_SETUP, reason_of[name])
                crash.warn(f"plugin/{name} setup 失败: {e!r}")
                continue
            self._states[name] = "loaded"
            self._order.append(name)
            if pages:
                self.pages.extend(pages)
                self._loaded[name] = (module, pages)
        return self.pages

    def _stage_of(self, name: str, stage: str, text: str) -> None:
        """记一条失败诊断（阶段 + 一句话摘要）。首条胜出，后到的只补摘要为空的情况。

        阶段是管理器的事实，界面只按 `STAGE_LABELS` 翻译；不在这里写中文，
        免得同一件事在日志与界面里两种措辞。
        """
        if not self._stages.get(name):
            self._stages[name] = stage
        flat = " ".join(str(text or "").split())
        if flat and not self._errors.get(name):
            self._errors[name] = _clip(flat, 240)

    def _unready_dep(self, deps) -> str | None:
        """返回第一个「状态不是 loaded」的依赖插件名；全都就绪（或没声明）时 None。

        拓扑序里依赖在前，所以这里读到的状态必然已经落定：静态 blocked、运行时
        failed、尚未加载，都会让依赖者停下，且它的入口代码一个字节都不会执行。
        """
        for dep in deps:
            if self._states.get(dep) != "loaded":
                return dep
        return None

    def _import(self, name: str, path: Path):
        """目录型 / 单文件统一走 spec，不动 sys.path 的搜索路径。"""
        mod_name = f"floatisle_plugin_{name}"
        if path.is_dir():
            spec = importlib.util.spec_from_file_location(
                mod_name, path / "__init__.py", submodule_search_locations=[str(path)])
        else:
            spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"无法构造 import spec：{path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module       # 目录型插件的相对导入依赖这一条
        spec.loader.exec_module(module)
        return module

    def _setup(self, name: str, module, taken: set) -> list:
        """校验并收集该插件的页面；`taken` 是共享的可变集合，接受的 key 写回去。

        传给 setup 的是每插件一个的 PluginContext 门面（P1，含 P2 的独立配置
        视图与 P4 的事件 / 任务视图），不是裸宿主 ctx；门面存进 `_facades`
        供生命周期钩子复用。
        """
        setup = getattr(module, "setup", None)
        if not callable(setup):
            raise RuntimeError("插件没有可调用的 setup(ctx)")
        facade = PluginContext(self.ctx, name, self.config_store,
                               self._events_hub, self._tasks_hub)
        pages = setup(facade)
        if pages is None:
            pages = []
        out: list = []
        for p in pages:
            missing = [a for a in PAGE_ATTRS if not hasattr(p, a)]
            if missing:
                crash.warn(f"plugin/{name} 返回了非页面对象 {type(p).__name__}，丢弃")
                continue
            if p.key in taken:
                crash.warn(f"plugin/{name} 的页面 key {p.key!r} 与现有页面重复，丢弃该页")
                continue
            taken.add(p.key)
            out.append(p)
        self._facades[name] = facade          # setup 成功：生命周期后续用它
        return out

    # ------------------------------------------------------------ 生命周期（P3）
    def start_all(self) -> None:
        """主程序就绪后调用（app.py：island.show + 服务 start 之后）。

        只对到达 loaded 的插件按**加载顺序**逐个调用可选 `on_start(ctx)`——
        收到与 setup 相同的门面。没有钩子视作 started（它已就绪运行）；钩子
        抛错标记 failed（页面保留），不牵连其他插件（施工单 P3 §3）。
        """
        for name in list(self._order):
            if self._states.get(name) != "loaded":
                continue                      # failed / 已 stopped：跳过
            module = self._all.get(name)
            hook = getattr(module, "on_start", None) if module is not None else None
            if not callable(hook):
                self._states[name] = "started"
                continue
            try:
                hook(self._facades[name])
                self._states[name] = "started"
            except Exception as e:  # noqa: BLE001
                self._states[name] = "failed"
                self._stage_of(name, STAGE_START, f"on_start 失败：{e!r}")
                crash.warn(f"plugin/{name} on_start 失败: {e!r}")

    def stop_all(self) -> None:
        """退出收尾（app.py shutdown 最先调用）。

        幂等：重复触发（多重退出路径 / aboutToQuit 二次进入）直接返回，有效
        清理只做一次。对 setup 成功的插件按**加载逆序**逐个调用可选
        `on_stop(ctx)`——包括 on_start 失败的插件：setup 期创建的页面与资源
        不因启动失败而免于清理（语义在文档与测试固定，施工单 P3 §3/§4）。

        P4 设施在钩子之前静默（施工单 P4 §5 顺序）：先关闭任务闸（拒绝新
        提交）、再请求取消全部在册任务（queued 真取消、running 记协作请求，
        **不 join 不等待**）、最后释放全部事件订阅——之后 on_stop 钩子在一个
        不再收事件、任务已被请求停止的安静环境里清理。

        阻塞契约（复审修正单统一口径）：钩子全部 Qt 主线程同步调用；管理器
        负责捕获异常、隔离插件、保证退出钩子最多调用一次；插件作者负责保证
        清理逻辑可及时完成——on_stop 必须快速返回，禁止无限等待、长时间同步
        网络请求和无界阻塞操作。Python 无法安全终止正在执行的插件代码，因此
        不通过后台线程强行执行 Qt 清理，也不引入不安全的线程终止机制，同样
        不承诺能中断违反契约的钩子：**插件违反上述约定时，仍可能阻塞主程序
        退出**（后台任务同理：任务不响应协作取消时，线程池 join 会拖住进程
        退出，管理器不等待也不强杀）。
        """
        if self._stopped:
            return
        self._stopped = True
        self._tasks_hub.close()               # 先拒新提交，再请求取消在册任务
        self._events_hub.close()              # 最后释放全部订阅并断开主程序信号
        for name in reversed(list(self._order)):
            facade = self._facades.get(name)
            if facade is None:
                continue                      # 没到过 loaded：不在清理范围
            self._states[name] = "stopping"
            module = self._all.get(name)
            hook = getattr(module, "on_stop", None) if module is not None else None
            if callable(hook):
                try:
                    hook(facade)
                except Exception as e:  # noqa: BLE001
                    self._stage_of(name, STAGE_STOP, f"on_stop 失败：{e!r}")
                    crash.warn(f"plugin/{name} on_stop 失败: {e!r}")
            self._states[name] = "stopped"    # 抛过错也判 stopped：清理机会已给到

    def states(self) -> dict[str, str]:
        """生命周期状态快照（副本；调用方改动不影响簿记）。"""
        return dict(self._states)

    def reports(self) -> dict[str, dict]:
        """P5 依赖检查结果（name → 可序列化快照；副本，界面/诊断用）。

        只有本次加载里**启用过**的插件才有条目——未启用插件不读元信息、不做检查，
        这是「不为未启用插件做任何执行」的一部分。
        """
        return {name: report.to_dict() for name, report in self._reports.items()}

    # ------------------------------------------------------------ 出参
    def list_all(self) -> list[dict]:
        """设置页用：发现的全部插件与启用状态；未启用的不 import，标题回退名字。

        P5 补充：`plugin.json` 只解析 JSON（不执行插件代码），因此未启用插件也能显示
        声明里的 `name` / `version` / 依赖模式与本次检查结论（`dependency_*` 几项）。
        没声明过元信息的插件，这几个字段是空串 / 空列表，不影响旧界面。

        P6 补充：`stage` / `stage_label` / `error` / `manifest_problem` 四项给出「哪一步
        出的问题」，界面据此显示诊断详情；`state` 仍是生命周期状态，两者不混为一谈
        （依赖满足不等于运行成功）。元信息读坏时 `manifest_problem` 非空且 `state`
        为空——那种插件根本没参与过加载，不属于生命周期状态机。

        读的是发现快照（最近一次 `load_enabled()` / `rescan()`），不再每次扫盘。
        """
        out = []
        want = set(self.enabled())
        found = self.discovered()
        for name, path in sorted(found.items()):
            module = self._all.get(name)
            meta, problem = plugdeps.read_manifest(name, path)
            declared_title = meta.get("name") if isinstance(meta, dict) else None
            report = self._reports.get(name)
            enabled = name in want
            state = self._states.get(name, "")
            stage = self._stages.get(name, "")
            code, label = plugin_status(enabled=enabled, state=state, stage=stage,
                                        manifest_problem=problem or "")
            info = {"name": name, "title": name, "description": "",
                    "builtin": path.parent == self.builtin_dir,
                    "enabled": enabled, "loaded": name in self._facades,
                    "state": state,
                    "status": code, "status_label": label,
                    "version": str(meta.get("version") or "") if isinstance(meta, dict) else "",
                    "api_version": (meta.get("api_version")
                                    if isinstance(meta, dict)
                                    and isinstance(meta.get("api_version"), int)
                                    and not isinstance(meta.get("api_version"), bool) else None),
                    "dependency_mode": (plugdeps.declared_mode(meta)
                                        if isinstance(meta, dict) else ""),
                    "dependency_mode_supported": (report.mode_supported
                                                  if report is not None
                                                  else plugdeps.declared_mode(meta)
                                                  in plugdeps.SUPPORTED_MODES),
                    "dependency_status": report.status if report is not None else "",
                    "dependency_reasons": list(report.reasons) if report is not None else [],
                    "stage": stage,
                    "stage_label": STAGE_LABELS.get(stage, ""),
                    "error": self._errors.get(name, ""),
                    "manifest_problem": problem or "",
                    "kind": "dir" if path.is_dir() else "file",
                    "path": str(path)}
            if isinstance(declared_title, str) and declared_title:
                info["title"] = declared_title
            if module is not None:
                info["title"] = str(getattr(module, "title", "") or info["title"])
                info["description"] = str(getattr(module, "description", "") or "")
            elif isinstance(meta, dict) and isinstance(meta.get("description"), str):
                info["description"] = meta["description"]
            out.append(info)
        return out
