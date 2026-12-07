# 插件系统设计

**目的**：为后续新功能提供可选加载的插件入口。工作电脑默认不加载娱乐向功能，避免增加负担。

**范围**：仅针对**以后的新功能**。现有服务与页面保持原样，不迁移、不重构。

**状态**：设计草案（2026-12-07）

---

## 1. 原则

1. **零影响现有代码**。插件目录为空时，行为与现在完全一致。
2. **按需加载**。启动时根据配置决定是否 import，不启用的插件不占内存、不跑轮询。
3. **不做真正的运行时热插拔**。加载 / 卸载需要重启。动态卸载 Qt 信号与线程复杂度高，后期再考虑。
4. **插件自己管自己**。创建服务、返回页面、连信号、注册热键都在插件内完成。

---

## 2. 加载位置

在 `floatisle/app.py` 的 `main()` 中，现有服务与页面装配完成后，调用一次：

```python
from .core.plugin import load_plugins
load_plugins(ctx)
```

`load_plugins` 负责：
- 扫描插件目录
- 读取配置中的 enabled 列表
- 对启用的插件执行 import + setup
- 收集返回的页面，合并进 `ctx.pages` 并通知 Island 刷新导航

---

## 3. 插件位置

| 位置 | 用途 |
|------|------|
| `floatisle/plugins/` | 内置插件（随仓库发布） |
| `data/plugins/` | 用户自己写的外部插件（可选） |

每个插件是一个目录（或单个 `.py` 文件），必须能被 `importlib` 导入。

---

## 4. 插件入口

插件目录的 `__init__.py` 暴露 `setup` 函数：

```python
def setup(ctx) -> list:
    """创建服务、返回页面列表。
    
    返回的列表中的 Page 对象会被加入导航栏。
    没有页面就返回空列表。
    """
    ctx.my_tool = MyToolService()
    return [MyToolPage(ctx)]
```

可选：如果需要元信息（显示名、描述），可在模块级定义：

```python
name = "my_tool"
title = "我的工具"
description = "简短说明"
```

---

## 5. 配置

在 `config.json` 增加（默认空列表）：

```json
"plugins": {
  "enabled": []
}
```

- `enabled` 中的名称对应插件目录名
- 没写进去的插件不加载
- 两台电脑各自维护自己的 `config.json` 即可

同步修改：`floatisle/core/config.py` 的 `DEFAULTS`、`config.example.json`。

---

## 6. 与现有机制的关系

- 插件返回的页面与现有页面一起参与 `Island.refresh_pages()`，受 `island.hidden_pages` 控制
- 插件可以读取现有的 `ctx`（media、notify、island 等），但不应修改核心行为
- 热键、右键菜单等扩展点，插件可以在 `setup` 里自己注册

---

## 7. 实现顺序（后续）

1. 新建 `floatisle/core/plugin.py`，实现 `load_plugins`
2. 在 `app.py` 加入调用
3. 在 `DEFAULTS` 与 `config.example.json` 加 `plugins.enabled`
4. 写一个最小示例插件验证流程
5. 设置页可选：增加插件列表与开关（重启生效）

---

## 8. 明确不做

- 不把现有服务（stocks、media、live、agent 等）拆成插件
- 不做运行时动态加载 / 卸载（至少第一阶段不做）
- 不引入第三方插件框架
- 不改变现有配置键的语义
