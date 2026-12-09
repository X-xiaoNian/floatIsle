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
- 页面 key 与原生页面或其它插件重复：只丢该页，插件不连坐（错误隔离到页粒度）；
- 模块级 `shutdown(ctx)` 不调用（重启生效用不上），`_loaded` 表记录哪些插件
  有它，给后续生命周期阶段留口。

P1（施工单-P1-上下文接口.md）：`setup` 收到的不再是裸宿主 ctx，而是每插件一个的
`PluginContext` 门面——`plugin_id` / `api_version` 只读身份 + `ctx.log` 日志入口
（复用 crash.note/warn，自动带 plugin/{id} 前缀），其余属性动态透传宿主；
旧插件与插件页面按原方式访问服务不受影响。
"""
from __future__ import annotations

import importlib.util
import sys
import traceback
from pathlib import Path

from . import crash
from .config import DATA_DIR, cfg

PAGE_ATTRS = ("key", "glyph", "title", "height")
_BUILTIN_DIR = Path(__file__).resolve().parent.parent / "plugins"

#: 插件 API 版本的唯一权威定义（施工单 P1 §3.1）。语义变化时升版本，不回退。
PLUGIN_API_VERSION = 1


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


#: PluginContext 上禁止插件赋值 / 删除的名字：身份字段与内部槽位（含日志）。
_LOCKED_ATTRS = frozenset({"plugin_id", "api_version", "_pid", "_host", "log"})


class PluginContext:
    """每插件一个的上下文门面（P1 公共 API，见接口规范 §5）。

    - `plugin_id` / `api_version`：只读身份，由管理器按发现结果注入；
    - `log`：PluginLog 实例；
    - 其余属性一律 `__getattr__` 动态透传宿主 ctx——`ctx.island` / `ctx.pages`
      都是插件加载**之后**才挂上（app.py），必须透传引用，不能做属性快照。

    写入分类（复审二次修正）：
    - `_LOCKED_ATTRS` 里的身份字段与内部槽位只读，赋值 / 删除一律
      AttributeError——插件不能改身份、换宿主引用或替换日志（施工单验收
      「插件 ID 不可由插件代码覆盖」；`object.__setattr__` 级伪造不在防线内，
      同进程无沙箱是规范 §1 的前提）；
    - **其余属性赋值 / 删除原样透传宿主**，保持 P1 前旧共享命名空间行为：
      `ctx.foo = 1` 后宿主与所有门面都可见，`del ctx.foo` 同理。

    透传属于兼容层，不是插件稳定 API（规范 §5.1）：插件页面按旧方式读
    `ctx.media` 等继续工作，但新插件代码应只依赖上面三样与规范后续正式化的分组。
    """

    __slots__ = ("_host", "_pid", "log")

    def __init__(self, host, plugin_id: str):
        object.__setattr__(self, "_host", host)
        object.__setattr__(self, "_pid", plugin_id)
        object.__setattr__(self, "log", PluginLog(plugin_id))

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
    """扫描、按配置加载、收集页面。一阶段不提供运行时启停。"""

    def __init__(self, ctx, builtin_dir: Path | None = None, external_dir: Path | None = None):
        self.ctx = ctx
        self.builtin_dir = builtin_dir if builtin_dir is not None else _BUILTIN_DIR
        self.external_dir = external_dir if external_dir is not None else DATA_DIR / "plugins"
        self.pages: list = []                 # load_enabled 收集到的页面
        self._all: dict[str, object] = {}     # name -> module（仅已启用过的）
        self._loaded: dict[str, tuple] = {}   # name -> (module, pages)，留给二阶段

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
        """
        existing = set(existing_keys or ())
        self.pages = []
        want = set(self.enabled())
        if not want:
            return self.pages                 # 空配置：连目录都不扫，零开销
        taken = set(existing)                 # 跨插件累积：先加载的插件占住的 key，后来的让位
        for name, path in self.discover():
            if name not in want:
                continue                      # 未启用：不 import（设计稿原则 2）
            try:
                module = self._import(name, path)
                self._all[name] = module
                pages = self._setup(name, module, taken)
                if pages:
                    self.pages.extend(pages)
                    self._loaded[name] = (module, pages)
            except Exception as e:  # noqa: BLE001
                crash.warn(f"plugin/{name} 加载失败: {e!r}")
        return self.pages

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

        传给 setup 的是每插件一个的 PluginContext 门面（P1），不是裸宿主 ctx。
        """
        setup = getattr(module, "setup", None)
        if not callable(setup):
            raise RuntimeError("插件没有可调用的 setup(ctx)")
        pages = setup(PluginContext(self.ctx, name))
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
        return out

    # ------------------------------------------------------------ 出参
    def list_all(self) -> list[dict]:
        """设置页用：发现的全部插件与启用状态；未启用的不 import，标题回退名字。"""
        out = []
        want = set(self.enabled())
        for name, path in self.discover():
            module = self._all.get(name)
            info = {"name": name, "title": name, "description": "",
                    "builtin": path.parent == self.builtin_dir,
                    "enabled": name in want, "loaded": name in self._loaded,
                    "path": str(path)}
            if module is not None:
                info["title"] = str(getattr(module, "title", "") or name)
                info["description"] = str(getattr(module, "description", "") or "")
            out.append(info)
        return sorted(out, key=lambda x: x["name"])
