# -*- coding: utf-8 -*-
"""配置：项目根目录下的 config.json，缺省值见 DEFAULTS。点号路径读写：cfg.get("weather.city")。"""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

from PySide6 import QtCore

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config.json"
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)

CONFIG_VERSION = 5              # config.json 的默认值版本；改默认值并要覆盖旧文件时 +1（见 Config._migrate）

DEFAULTS: dict = {
    "_version": CONFIG_VERSION,
    "island": {
        "edge": "top",              # top / bottom / left / right
        "pos": 0.5,                 # 沿边位置 0..1
        "position": "free",         # 位置固定：free = 自由拖动 / top 中上 / bottom 中下 / left 中左 / right 中右
        "screen": 0,
        "screen_name": "",          # 拖动后记住显示器名称；兼容旧配置的序号
        "hidden_pages": [],         # 隐藏的导航页；关闭股票页也会停止行情和提醒
        "theme": "auto",            # auto / light / dark / rouge / sky / twilight / aurora
                                    # / coral / ink / custom（配色见 ui/theme.py 的 PALETTES）
        "custom_palette": {},       # theme == "custom" 时的色板覆盖；空 = 用 ui/theme.py 的内置默认
        "hide_fullscreen": False,      # True = 前台全屏（游戏/视频）时隐藏灵动岛
        "hover_expand_ms": 120,
        "collapse_delay_ms": 320,
        "exclude_from_capture": False,  # False = 灵动岛出现在截图 / 录屏里（取背景时只临时排除自己）
        "blur_fps": 12,             # 毛玻璃取背景帧率（设置页「毛玻璃帧率」）；越高越顺滑也越费电
        "scale": 1.0,
        "default_tab": "home",
        "expand_mode": "hover",     # hover = 悬停展开 / always = 常驻展开 / never = 保持收起
        "pinned": False,            # 旧版"保持展开"（兼容）
        "compact_view": "clock",    # 收起态视图：clock / pet / music（滚轮切换）
        "edge_strip": False,        # 收起时仅显示沿吸附边的 4 像素细条
        "auto_cycle_s": 30,         # 时间天气与小形象自动轮换的间隔（秒），0 = 不轮换
        "passthrough": False,       # 可穿透：鼠标穿过灵动岛，只响应右键（不影响展开 / 收起）
        "autostart": False,         # 开机自启：启动时按它补写 HKCU\…\Run（设置页开关同步它）
        "living": {                 # Living Island（docs/requirements/living-island.md）
            "enabled": True,        # 总开关：关掉后所有活岛效果立即停工、回到原来行为
            "morph": True,          # 形态记忆：按前台应用变形（细长 / 鼓起 / 细边）
            "visual": True,         # 活的视觉：专辑主色染色、脉搏、全屏透明
            "absorb": True,         # 可吞噬：剪贴板吸入与拖出
            "debug": False,         # 收起态角落显示当前模式与前台分类
            "rest": {               # 休息教练（docs/rest-coach/README.md）
                "enabled": True,    # 连续工作过久时用气泡 + 小形象表情提醒休息
                "work_min": 50,     # 连续工作多少分钟提醒一次
                "afk_reset_min": 5, # 输入空闲多久算「已经休息过」（计时归零）
                "snooze_min": 10,   # 提醒后多少分钟内不再打扰
            },
            "life": {               # 生命感（docs/架构/life-core.md，G2 表现适配）
                "enabled": False,   # 通知/邮件/切歌等事件喂本地内核，偶尔眨眼好奇打哈欠
                "agent_influence": True,  # G4：Agent 说完一轮/出错等事实喂不喂内核（关掉后守望气泡与收起态计数照常）
                "agent_strength": 1.0,    # G4：Agent 事件的情绪强度档 0~1（1=现在的默认观感，0=安静如关）
                "reduce_motion": False,  # 减少动态（G2.2 T3）：消息直显不播 Life Leads 动画
            },
        },
    },
    "hotkeys": {
        "toggle": "Ctrl+Alt+I",
        "translate": "Ctrl+Alt+J",
        "clipboard": "Ctrl+Alt+V",
        "snip": "F1",                # 截图（可在右键菜单里重设；留空 = 关闭）
    },
    "media": {
        "auto_show": True,           # 开始播放时收起态自动切到音乐（暂停 8 秒后切回）
        "lyrics": True,              # 收起态显示歌词（网易云优先，LRCLIB 回退）
        "netease_log": True,         # 读取网易云本地日志获得播放状态与进度（网易云默认不接入系统媒体控件）
        "priority": ["cloudmusic", "bilibili", "chrome", "zen", "msedge", "firefox"],
    },
    "notify": {
        # wpndatabase 中的 NotificationHandler.PrimaryId 前缀 -> 显示名 / 类型
        "toast_apps": {
            "QQ": {"name": "QQ", "kind": "qq"},
            "ThunderbirdToast": {"name": "邮件", "kind": "mail"},
            "Weixin": {"name": "微信", "kind": "wechat"},
        },
        # 任务栏闪烁（FlashWindow）的进程 -> 显示名 / 类型
        "flash_processes": {
            "weixin.exe": {"name": "微信", "kind": "wechat"},
            "wechat.exe": {"name": "微信", "kind": "wechat"},
            "qq.exe": {"name": "QQ", "kind": "qq"},
            "thunderbird.exe": {"name": "邮件", "kind": "mail"},
        },
        "open": {
            "qq": "",          # 例：C:/Program Files/Tencent/QQNT/QQ.exe
            "wechat": "",      # 例：C:/Program Files/Tencent/Weixin/Weixin.exe
            "mail": "",        # 例：C:/Program Files/Mozilla Thunderbird/thunderbird.exe
            # 飞书网页版会话页：只在没装本地客户端时用，例：https://xxxx.feishu.cn/next/messenger
            # 留空则用官方入口 https://www.feishu.cn/messenger/
            "feishu": "",
        },
        # 隐私：true = 不记录也不显示消息正文（只留谁发的）。QQ 自己也有「通知显示消息摘要」开关，
        # 它关掉时 toast 里只有发送者，这里开着或关掉都拿不到正文。
        "privacy": False,
        "store": True,         # 把历史消息存进 data/messages.json（重启后仍在）
        "history_max": 200,
    },
    "stocks": {
        # 自选（腾讯财经代码：sh/sz/bj + 6 位，hk + 5 位，us + 代码）；也可在股票页点 + 搜索添加、右键删除
        "watchlist": ["sh000001", "sz399001", "sz399006", "hk00700", "usAAPL", "usNVDA", "usQQQ"],
        "interval": 5,
        "pct_alert": 3.0,            # 涨跌幅绝对值超过它时提醒（每只每天每个方向一次）
        "alerts": {},                # {"sh688256": {"above": 1500, "below": 1200}}
    },
    "weather": {
        "api_key": "",         # 留空 = 使用 Open-Meteo（免费、无需 Key）；填 OpenWeather Key 则改用 OpenWeather
        "city": "上海",
        "lat": None,
        "lon": None,
        "units": "metric",
        "lang": "zh_cn",
        "interval_min": 15,
        "cities": [],          # [{"name": "上海", "lat": 31.23, "lon": 121.47}]，第一个显示在收起态
    },
    "brightness": {"twinkle": ""},   # 留空 = 直接用 DDC/CI / WMI（便携版 Twinkle 每次调用都会弹"安装中"）
    "clash": {
        "config_dir": "%APPDATA%/io.github.clash-verge-rev.clash-verge-rev",
        "proxy_port": 7897,
        "app": "",                   # clash-verge.exe 路径（「打开 Clash Verge」按钮用）
    },
    "translate": {
        "provider": "deepseek",      # deepseek / youdao
        "from": "ja",                # 源语言：auto/zh/en/ja/ko/fr/de/es/ru/pt/it/vi/th/ar/yue 等，完整表见 core/langs.py
        "to": "zh",                  # 目标语言：同上（实时字幕也用它）
        "api_key": "",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-flash",
        "import_from": "",           # 可选：从另一个 JSON 配置的 translate.api_key 读取 Key
        # 有道智云：控制台 ai.youdao.com 建「API」类型应用，拿到应用 ID 与应用密钥
        "youdao": {
            "app_key": "",
            "app_secret": "",
            "mode": "nmt",           # nmt = 文本翻译（按字符计费，快）/ llm = 大模型翻译（流式，质量好）
            "llm_option": 0,         # 0 = 子曰 pro(14B) / 3 = 子曰 lite(1.5B)
        },
    },
    "apps": {
        # 托盘里的应用（窗口被隐藏）：发送应用自己的"显示窗口"热键让它恢复
        # QQ 默认 Ctrl+Alt+Z，微信默认 Ctrl+Alt+W；改过的话在这里改成一样的
        "restore_hotkey": {
            "qq.exe": "Ctrl+Alt+Z",
            "weixin.exe": "Ctrl+Alt+W",
            "wechat.exe": "Ctrl+Alt+W",
        },
    },
    "mail": {
        "interval_s": 120,
        # IMAP 账户列表：多个账户同时检查、各自维护已读水位；每项形如
        # {"user": "you@qq.com", "password": "授权码", "host": "imap.qq.com", "port": 993,
        #  "provider": "qq", "enabled": true}
        # 首次运行时若为空，会尝试从 Thunderbird 的 prefs.js 导入服务器与用户名
        "imap": [],
        # 兼容旧配置：列表为空时才回退用下面这套单账户字段（迁移时会把它们搬进 imap）
        "provider": "qq",      # qq / 163 / gmail：决定默认 IMAP 服务器和点开邮件时打开哪个网页
        "enabled": False,      # 邮件提醒总开关（关掉后不再连任何服务器）
        "host": "",            # 留空则按 provider 取默认（imap.qq.com / imap.163.com / imap.gmail.com）
        "port": 993,
        "user": "",            # 例：you@qq.com
        "password": "",        # IMAP 授权码 / 应用专用密码，不是登录密码
        "webmail": "",         # 自定义邮箱网址；留空按 provider 自动
    },
    "feishu": {
        # 不装飞书客户端也能收消息：走开放平台的「搜索消息」接口（用户身份）。
        # 在 open.feishu.cn 建一个企业自建应用，拿 App ID / App Secret 填这里，
        # 然后去设置页点「去授权」由本人点一次授权页。
        "enabled": False,
        "app_id": "",
        "app_secret": "",
        "interval_s": 20,          # 检查间隔（秒）；search 接口限额 100 次/分钟
        "redirect_port": 8917,     # 授权回跳的本地端口，需与开放平台的「重定向 URL」一致
        "skip_self": True,         # 自己发的消息不提醒
        "mute_chats": [],          # 不提醒的会话：群名或 oc_ 开头的 chat_id，逐条精确匹配
        "calendar": {              # 日历条（docs/feishu-calendar/README.md）
            "enabled": False,      # 默认关；需要在开放平台给应用加日历只读权限并重新授权一次
            "ahead_min": 5,        # 会前几分钟鼓起提醒
            "interval_s": 300,     # 拉取间隔（秒），下限 60
        },
    },
    "live": {
        "models_dir": "models",     # 识别模型与 silero_vad.onnx 所在目录
        "audio": {"source": "loopback", "device": "", "block_ms": 80},
        "vad": {"threshold": 0.4, "min_silence_ms": 350, "min_speech_ms": 200, "max_segment_s": 10},
        "asr": {"partial": True, "draft_mode": "rolling", "draft_interval_ms": 500, "draft_threads": 4,
                "model": "whisper-base",  # reazonspeech-ja / paraformer-zh-small / whisper-tiny / whisper-base / paraformer-zh / sense-voice / parakeet-ja
                "final_threads": 6, "max_segment_s": 10, "context_prompt": False},
        "translate": {"enabled": True, "live": True, "live_min_interval_ms": 900, "live_min_new_chars": 4,
                      "context_lines": 3},
    },
    "learn": {
        "screenshot": False,          # 加词时截取播放器画面作为卡片配图
        "player_title": "",           # 播放器窗口标题关键字（截图用），如 "Kazumi"
        "source": "",
    },
    "clipboard": {"max": 10},      # 只保留最近 10 条（置顶的不计）
    "snip": {
        "save_dir": "",            # 留空 = data/snips
        "max_pins": 3,             # 同时存在的贴图上限；每张约占 宽×高×4 字节内存，超出关最旧的
        "auto_copy": True,         # 选区里按 Enter 完成时：True = 复制，False = 贴图
        "trim_after_close": True,  # 截完把工作集还给系统，避免看上去"内存下不来"
    },
    "agent": {
        "enabled": ["claude", "dsh", "cursor"],  # 要扫哪些本地 Agent；空列表 = 不探测任何目录
        "refresh_s": 60,               # 进页自动刷新的节流秒数；0 = 只手动刷新，负数按 60
        "max_sessions": 60,            # 列表最多渲染多少条（已按「运行中优先 + 最近活动」排序）
        "watch_enabled": True,         # 守望：会话说完一轮 / 读取失败时主动气泡提醒（docs/agent-watch/README.md）
        "watch_interval_s": 60,        # 守望轮询间隔（秒），下限 30；首轮只建基线不发提醒
        "watch_running_window_s": 120, # Claude 计入收起态脉搏数字的「最近活跃」窗口（秒）
    },
    "launcher": [
        {"name": "文件资源管理器", "path": "C:/Windows/explorer.exe"},
    ],
    "plugins": {
        # 插件系统一阶段（docs/plugins/phase1-implementation.md）：要加载的插件名，
        # 扫 floatisle/plugins/（内置）与 data/plugins/（自写）。空 = 行为与现在一致。
        "enabled": [],
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("alerts",):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def expand(path: str) -> str:
    return os.path.expandvars(os.path.expanduser(str(path or "")))


class Config(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self._lock = threading.RLock()
        self.data: dict = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self):
        user = {}
        original = ""
        if CONFIG_PATH.exists():
            try:
                original = CONFIG_PATH.read_text(encoding="utf-8")
                user = json.loads(original)
            except Exception as e:  # noqa: BLE001
                print("config.json 解析失败，使用默认值：", e)
                original = ""
        with self._lock:
            self.data = _merge(DEFAULTS, user)
            migrated = self._migrate(user)
        if migrated and original:
            self._backup(original, int(user.get("_version") or 0))
        if migrated or not CONFIG_PATH.exists():
            self.save()

    def _backup(self, text: str, version: int):
        """升版本写回之前，先把原文件另存一份。

        迁移会重排字段（比如把单账户搬进 mail.imap），写坏了就没有第二份可查。
        备份只留第一次，不覆盖，也不参与读取。
        """
        path = CONFIG_PATH.with_name(f"config.before-v{version}.json")
        try:
            if not path.exists():
                path.write_text(text, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _migrate(self, user: dict) -> bool:
        """把旧 config.json 里已经过时的默认值换成新的；需要写回时返回 True。

        只处理「字段还在用旧默认值」的情况：用户自己改过的值一律不动。
        """
        if int(user.get("_version") or 0) >= CONFIG_VERSION:
            return False
        island = self.data.get("island") or {}
        # v1：毛玻璃帧率默认 8 -> 30（仍停在 8 的旧配置跟着升级）
        if island.get("blur_fps") == 8:
            island["blur_fps"] = 30
        # v2：单账户字段（mail.user/password/host/port）搬进 mail.imap 列表，
        #     让多邮箱在界面上同时生效；搬完把单账户字段清空，避免两处都算一遍。
        self._migrate_single_mail()
        # v3：毛玻璃帧率默认 30 -> 12（省电；仍停在 30 的旧配置跟着降）
        if island.get("blur_fps") == 30:
            island["blur_fps"] = 12
        # v4：「用量」页换成了「Agent」页，页面 key 从 usage 改名成 agent。
        #     记着上次停在用量页的人要跟着搬过去，否则 island.py 认不出这个 key，
        #     会静默回落到首页，并在下次收起时把 last_tab 永久写成 home。
        if island.get("last_tab") == "usage":
            island["last_tab"] = "agent"
        if island.get("default_tab") == "usage":
            island["default_tab"] = "agent"
        hidden = island.get("hidden_pages")
        if isinstance(hidden, list) and "usage" in hidden:
            island["hidden_pages"] = ["agent" if k == "usage" else k for k in hidden]
        # v5：内置 Provider 加了第三家 Cursor，agent.enabled 仍停在旧默认
        #     ["claude","dsh"] 的配置跟着补入；用户自己删改过的列表不动。
        agent = self.data.get("agent")
        if isinstance(agent, dict) and agent.get("enabled") == ["claude", "dsh"]:
            agent["enabled"] = ["claude", "dsh", "cursor"]
        self.data["_version"] = CONFIG_VERSION
        return True

    def _migrate_single_mail(self):
        """v2：把设置页填的那一个账户搬进 mail.imap。

        搬的时候**不清空单账户字段**。授权码是用户去邮箱后台现生成的一次性凭据，
        一旦擦掉就找不回来；而 `MailCheckService._accounts()` 在列表非空时本来就不看
        单账户字段，留着不会重复检查。宁可多留一份，也不能丢。
        """
        mail = self.data.get("mail")
        if not isinstance(mail, dict):
            return
        user = str(mail.get("user") or "").strip()
        pwd = str(mail.get("password") or "").strip()
        if not user or not pwd:
            return
        rows = mail.get("imap")
        rows = rows if isinstance(rows, list) else []
        if any(isinstance(a, dict) and str(a.get("user") or "").strip() == user for a in rows):
            return
        rows.append({
            "user": user,
            "password": pwd,
            "host": str(mail.get("host") or "").strip(),
            "port": int(mail.get("port") or 993),
            "provider": str(mail.get("provider") or "").strip() or "qq",
            "enabled": True,
        })
        mail["imap"] = rows

    def save(self):
        with self._lock:
            text = json.dumps(self.data, ensure_ascii=False, indent=2)
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)

    def get(self, key: str, default=None):
        with self._lock:
            cur = self.data
            for part in key.split("."):
                if not isinstance(cur, dict) or part not in cur:
                    return default
                cur = cur[part]
            return cur

    def set(self, key: str, value, save: bool = True):
        with self._lock:
            parts = key.split(".")
            cur = self.data
            for part in parts[:-1]:
                cur = cur.setdefault(part, {})
            cur[parts[-1]] = value
        if save:
            self.save()


cfg = Config()
