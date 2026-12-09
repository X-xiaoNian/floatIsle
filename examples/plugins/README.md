# 示例插件（不随主程序捆绑）

这个目录**不会**被打进安装包，也不会被主程序自动加载——它只是给人看的拷贝样本。
（`packaging/build_installer.py` 只复制白名单文件与 `floatisle/**/*.py`，`examples/` 天然缺席。）

## 怎么用

1. 把下面任一文件（或整个目录）复制到 `data/plugins/`：
   - 单文件插件：`hello_world.py` → `data/plugins/hello_world.py`
   - 目录型插件：`clock_card/` → `data/plugins/clock_card/`（目录里必须有 `__init__.py`）
2. 重启浮屿（或先不重启，直接跳到第 3 步看列表）。
3. 打开设置 → 服务 → 插件。刚复制的插件会以「未启用」列出来，带标题、描述、版本与路径。
4. 打开它的开关。**开关只写 `config.json`，不会热加载**——状态会显示成「已启用 · 待重启生效」。
5. 再重启一次浮屿，插件页出现（`hello_world` 是「示例」，`clock_card` 是「时钟卡」）。

`data/plugins/` 的绝对路径在设置页那两行「插件目录」旁边能直接看到，点「打开」会用资源管理器打开。

## 插件列表的四种状态要分清

| 你看到 | 意思 | 下一步 |
| --- | --- | --- |
| 未启用 | 文件在目录里，开关是关的，**代码一个字节都没执行** | 打开开关并重启 |
| 已启用 · 待重启生效 | 配置已写入，本次进程还没加载它 | 重启浮屿 |
| 已加载 / 已启动 | 本次进程里真的加载成功 | 正常使用 |
| 启动失败 / 依赖不满足 / 元信息错误 | 加载被拦下了，行下方写着原因 | 点「详情」，诊断会写进 `data/crash/` 当日日志 |

「重新扫描」只重新读目录、刷新列表，**不会执行任何插件代码**，也不会改你的启用配置。

## 最小接口

一个插件只需要一个模块级函数：

```python
def setup(ctx):
    return []          # 返回页面对象列表；不需要页面就返回空列表
```

- `ctx` 是 `PluginContext` 门面：`ctx.plugin_id`、`ctx.log`（`debug/info/warn/error`）、`ctx.config`（本插件独占的配置命名空间）、`ctx.events`、`ctx.tasks`，其余属性透传宿主（`ctx.island`、`ctx.pages`…）。
- 页面必须继承 `floatisle.ui.pages.base.Page`，设 `key` / `glyph` / `title` / `height`；`key` 与现有页面重复时只丢那一页，不影响别的。
- 可选钩子：`on_start(ctx)`、`on_stop(ctx)`。`on_stop` 必须快速返回（禁止无限等待），主程序不会强杀它。
- 可选元信息：模块级 `title` / `description` 字符串，或同目录的 `<插件名>.json`（格式见 `docs/插件系统/依赖检查.md` §2）。元信息文件在**插件代码执行之前**就被读取，所以插件列表能显示名称与版本而不必 import。

## 这个目录里有什么

| 文件 | 演示什么 |
| --- | --- |
| `hello_world.py` | 最小单文件插件：一个页面 + 一个按钮，只用模块级 `title`/`description` |
| `clock_card/` | 目录型插件 + 同名 `plugin.json`（声明版本与依赖）+ `on_start`/`on_stop` + 用 `ctx.config` 存一个计数器 |

把两个都放进去再重启，就能同时看到「单文件」和「目录」两种形态在列表里的区别（列表行会标「内置」或「自写」）。
