# 截图与贴图

和 Snipaste 类似的本机实现，只依赖 PySide6 和 Win32 GDI，不上传任何画面。

## 用法

| 操作 | 结果 |
| --- | --- |
| `F1`（默认，可在右键菜单改） | 冻结全屏，进入框选 |
| 拖动 | 新建选区 |
| 选区内部拖动 | 移动选区 |
| 选区边缘 / 角点拖动 | 调整大小 |
| `Enter` / `Ctrl+C` | 复制到剪贴板 |
| `Ctrl+S` | 保存为 PNG |
| `Ctrl+T` | 贴到屏幕上 |
| `Ctrl+Z` | 撤销上一笔标注 |
| `Esc` / 右键 | 退出截图 |

工具条上的工具：选择、矩形、椭圆、箭头、画笔、马赛克、文字、撤销、贴图、复制、保存、关闭。
快捷动作和工具条按钮一一对应，习惯哪个用哪个。

贴图窗口：拖动移动、滚轮缩放、Shift+滚轮调透明度；中键或右键菜单关闭。贴图默认不抢焦点，
所以 `Esc` 关不掉它——这是刻意的，方便边贴边操作别的窗口。

## 快捷键

右键灵动岛 →「设置截图快捷键…」弹出录制小窗，按一次组合键即写回 `config.json` 的
`hotkeys.snip`，留空表示关闭截图功能。也可以直接编辑配置：

```json
"hotkeys": { "snip": "F1" }
```

`F1` 常和 IDE / 浏览器的帮助键冲突，撞车时换成 `Ctrl+Shift+A` 之类。

## 保存位置与内存

```json
"snip": {
  "save_dir": "",
  "max_pins": 3,
  "auto_copy": true,
  "trim_after_close": true
}
```

- `save_dir`：`Ctrl+S` 的默认目录，留空是 `data/snips`。
- `max_pins`：同时存在的贴图上限，超出自动关掉最旧的一张。
- `auto_copy`：`Enter` 完成时是否同时复制。关掉则 `Enter` 直接贴图。
- `trim_after_close`：截图会话结束后把工作集还给系统（`SetProcessWorkingSetSize`），
  4K 屏幕抓一张图约 33 MB，截完立刻释放能明显降下任务管理器里的内存曲线。

## 实现要点

- **只抓一份位图**：一次框选覆盖所有显示器，用 `CreateDIBSection` + `BitBlt` 按「虚拟桌面
  物理像素」抓一张，各显示器的覆盖层都从这张图上切片绘制，内存与显示器数量无关。
- **标注全是矢量**：每个条目只是几个点 + 颜色 + 线宽，撤销就是 `pop` 列表。马赛克不预先渲染，
  绘制时才把底图对应区域缩小再放大，零额外常驻内存。
- **按需导入**：`floatisle/snip/` 只在第一次按截图键或点菜单时 import，平时不占内存。

模块划分见 `floatisle/snip/__init__.py` 的说明；入口是 `SnipService`（`floatisle/snip/service.py`），
由 `app.py` 的 `Actions.snip()` 懒加载并缓存到 `ctx.snip`。
