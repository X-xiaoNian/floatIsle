# 插件系统设计

**目的**：为后续新功能提供可选加载、可热插拔的插件入口。工作电脑默认不加载娱乐向功能，避免增加负担。

**范围**：仅针对**以后的新功能**。现有服务与页面保持原样，不迁移、不重构。

**状态**：设计草案（2026-12-07）

---

## 1. 原则

1. **零影响现有代码**。插件目录为空时，行为与现在完全一致。
2. **按需加载**。启动时根据配置决定是否 import，不启用的插件不占内存、不跑轮询。
3. **插件自己管自己**。创建服务、返回页面、连信号、注册热键、清理资源都在插件内完成。
4. **热插拔可做但不强求第一阶段**。设计上支持运行时启用 / 禁用，但可先做「重启生效」。

---

## 2. 加载位置

在 `floatisle/app.py` 的 `main()` 中，现有服务与页面装配完成后，调用一次：

```python
from .core.plugin import PluginManager
ctx.plugins = PluginManager(ctx)
ctx.plugins.load_enabled()
```

`PluginManager` 负责扫描目录、按配置加载、收集页面、提供启用 / 禁用接口。

---

## 3. 插件位置

| 位置 | 用途 |
|------|------|
| `floatisle/plugins/` | 内置插件（随仓库发布） |
| `data/plugins/` | 用户自己写的外部插件（可选） |

每个插件是一个目录（必须含 `__init__.py`）或单个 `.py` 文件，能被 `importlib` 导入。

---

## 4. 插件编写规范

### 4.1 入口

插件必须暴露 `setup` 函数（或类）：

```python
def setup(ctx) -> list:
    """创建服务并返回页面列表。
    
    返回的 Page 会被加入导航栏。没有页面返回 []。
    """
    ctx.my_tool = MyToolService()
    return [MyToolPage(ctx)]
```

可选元信息（模块级）：

```python
name = "my_tool"          # 唯一标识，对应目录名
title = "我的工具"         # 显示名
description = "简短说明"
```

### 4.2 必须遵循

1. **不修改核心行为**。可以读 `ctx`（media、island、notify 等），但不应直接改写核心对象的内部状态。
2. **自己清理自己**。定时器、后台线程、信号连接都必须能在 `shutdown` 里完整停止。
3. **配置走现有机制**。插件自己的配置键放在 `plugins.<name>.*` 下，或直接使用 `cfg.get/set`。
4. **页面遵循现有约定**。继承 `ui/pages/base.py` 的 `Page`，设置 `key` / `glyph` / `title` / `height`。
5. **不引入新的重依赖**。优先复用已有的库；确需新依赖时必须在插件目录声明。
6. **错误自我隔离**。`setup` 内的异常不应让整个应用崩溃；管理器会捕获并记录。
7. **命名冲突**。插件名、页面 `key` 不得与现有的重复。

### 4.3 可选生命周期

如果插件需要热插拔，建议实现对称的清理方法：

```python
def shutdown(ctx) -> None:
    """停止定时器、断开信号、释放资源。"""
    if hasattr(ctx, "my_tool"):
        ctx.my_tool.stop()
        del ctx.my_tool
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

## 6. 热插拔实现思路

目标：设置页或右键菜单里能启用 / 禁用某个插件，无需重启即生效。

### 6.1 基本流程

```
启用：
  import 插件
  → 调用 setup(ctx)
  → 把返回的页面加入 ctx.pages
  → Island.refresh_pages()
  → 写回 config

禁用：
  调用 shutdown(ctx)（如果有）
  → 从 ctx.pages 移除对应页面
  → Island.refresh_pages()
  → 断开该插件连出的信号
  → 写回 config
```

### 6.2 关键点

- **页面管理**：`PluginManager` 记录每个插件注册的页面 key，禁用时按 key 移除。
- **信号清理**：插件在 `setup` 里连的信号，应该在 `shutdown` 里显式 `disconnect`。管理器不负责自动扫信号。
- **定时器与线程**：必须在 `shutdown` 里停止。建议插件服务继承 `QObject`，用 `deleteLater` 或显式 `stop()`。
- **失败回退**：`setup` 抛异常时，管理器应记录错误并不把插件标为已加载；已部分初始化的资源由插件自己在异常处理里清理。
- **重复启用**：同一插件已加载时再次启用直接忽略。
- **依赖**：第一阶段不做插件间依赖。如果 A 依赖 B，由用户保证启用顺序。

### 6.3 第一阶段简化

可先只实现「启动时加载」+ 设置页开关（改配置后提示重启）。热插拔的 `shutdown` 接口先留好，以后再接运行时调用。

---

## 7. 与现有机制的关系

- 插件返回的页面与现有页面一起参与 `Island.refresh_pages()`，受 `island.hidden_pages` 控制
- 插件可以读取现有的 `ctx`（media、notify、island 等）
- 热键、右键菜单等扩展点，插件可以在 `setup` 里自己注册，并在 `shutdown` 里取消

---

## 8. 实现顺序（后续）

1. 新建 `floatisle/core/plugin.py`，实现 `PluginManager`
2. 在 `app.py` 加入调用
3. 在 `DEFAULTS` 与 `config.example.json` 加 `plugins.enabled`
4. 写一个最小示例插件验证流程
5. 设置页增加插件列表与开关
6. 实现运行时启用 / 禁用（可选，第二阶段）

---

## 9. 明确不做

- 不把现有服务（stocks、media、live、agent 等）拆成插件
- 不引入第三方插件框架
- 不改变现有配置键的语义
- 不做插件间的自动依赖解析（第一阶段）
