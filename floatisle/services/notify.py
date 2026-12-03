# -*- coding: utf-8 -*-
"""消息提醒：QQ / 微信 / 邮件。

三个来源：
  A. 轮询 Windows 通知数据库 wpndatabase.db（只读），新出现的 toast 按 PrimaryId 前缀映射。
     正文取 toast XML 的第二个 <text>（第一个是发送者 / 群名）；QQ 的「通知显示消息摘要」
     关掉时只有第一段，那就只有发送者。
  B. UI 收到 HSHELL_FLASH 时调用 on_flash(hwnd)，按进程名映射（8 秒内同类去重）。只带发送者。
  C. 邮件兜底：每 20 秒检查 Thunderbird 各账户 INBOX mbox 文件是否变大。

邮件的主通道不在这里：`services/mailcheck.py` 直连 IMAP 拉到新邮件后由 app.py 转成
`source="imap"` 的 mail 事件送进 `_emit()`。QQ 客户端自己的「新邮件来自 …」toast 走 A，
被识别成 `source="qqmail"`，带一个含 `mailid` 的直达链接。同一条邮件被两路各报一次时
按标题 + `DEDUPE_MAIL_S` 合并（imap 更权威）；**同一来源**下标题相同的是不同邮件，
不能合并——连续回复 / 跟帖都是同一个标题，早先一律合并会把它们全吞掉。

隐私：notify.privacy 打开时不记录也不显示正文（只留谁发的），切换为打开时清除已存正文。
历史存 data/messages.json（notify.store 关掉则只留内存）。
"""
from __future__ import annotations

import configparser
import ctypes
import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
import winreg
from ctypes import wintypes
from pathlib import Path

from PySide6 import QtCore

from floatisle.core.bg import launch, run_bg, ui
from floatisle.core.config import DATA_DIR, cfg, expand

WPN_DB = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db")
MSG_STORE = DATA_DIR / "messages.json"
POLL_MS = 1500
MAIL_FILE_MS = 20_000
FLASH_DEDUPE_S = 8.0
MAIL_TOAST_GRACE_S = 60.0
DEDUPE_MAIL_S = 600.0     # 同一封邮件被 IMAP 与 QQ toast 各报一次的去重窗口
HISTORY_MAX = 200


def hist_max() -> int:
    try:
        return max(20, min(1000, int(cfg.get("notify.history_max") or HISTORY_MAX)))
    except (TypeError, ValueError):
        return HISTORY_MAX


_FILETIME_EPOCH_DIFF = 116444736000000000  # 1601 -> 1970，单位 100ns


def filetime_to_epoch(ft) -> float:
    try:
        ft = int(ft)
    except (TypeError, ValueError):
        return time.time()
    if ft <= 0:
        return time.time()
    return (ft - _FILETIME_EPOCH_DIFF) / 1e7


_TEXT_RE = re.compile(r"<text\b[^>]*>(.*?)</text>", re.S | re.I)
_LAUNCH_RE = re.compile(r"""launch\s*=\s*["']([^"']*)["']""", re.I)
# QQ 在正文前加的标记标签，白名单：只有这些才拆出来单独存
_TAG_RE = re.compile(r"^\[([^\[\]\n]{1,8})\]\s*")
_TAG_LABELS = frozenset((
    "特别关心", "我的特别关心", "好友验证", "群消息", "群通知", "群公告", "系统消息",
))

# 点一条消息要打开哪个应用：可执行文件名（按新旧版本依次尝试）
_APP_EXES = {"qq": ("qq.exe",), "wechat": ("weixin.exe", "wechat.exe")}
# 飞书本地客户端：国内版 Feishu.exe，国际版 Lark.exe；没装才退回网页版会话页
_FEISHU_EXES = ("feishu.exe", "lark.exe")
_FEISHU_WEB = "https://www.feishu.cn/messenger/"
# 三种邮箱：IMAP 默认服务器 + 网页版入口
# 点开邮件时统一开网页版：QQ 邮件通知里带的 url 直达那封邮件，163 / Gmail 开各自首页。
MAIL_PROVIDERS = {
    "qq": {"name": "QQ 邮箱", "host": "imap.qq.com", "port": 993,
           "home": "https://mail.qq.com/"},
    "163": {"name": "163 邮箱", "host": "imap.163.com", "port": 993,
            "home": "https://mail.163.com/"},
    "gmail": {"name": "Gmail", "host": "imap.gmail.com", "port": 993,
              "home": "https://mail.google.com/mail/u/0/"},
}
# 用户在配置里写域名 / 旧名字也能认
MAIL_ALIASES = {
    "qqmail": "qq", "qq.com": "qq", "foxmail": "qq", "foxmail.com": "qq",
    "163.com": "163", "126": "163", "126.com": "163", "netease": "163",
    "google": "gmail", "gmail.com": "gmail", "googlemail": "gmail",
}


def mail_provider() -> str:
    """当前选的是哪种邮箱（qq / 163 / gmail），认不出来按 qq 处理。"""
    raw = str(cfg.get("mail.provider") or "qq").strip().lower()
    raw = MAIL_ALIASES.get(raw, raw)
    return raw if raw in MAIL_PROVIDERS else "qq"


# 邮箱域名 → 邮箱类型（写地址就不用再选一次）
_MAIL_DOMAINS = {
    "qq.com": "qq", "foxmail.com": "qq", "vip.qq.com": "qq",
    "163.com": "163", "126.com": "163", "yeah.net": "163",
    "gmail.com": "gmail", "googlemail.com": "gmail",
}


def provider_of(addr: str) -> str:
    """按邮箱地址的域名判断是哪家；认不出来返回空串。"""
    addr = str(addr or "").strip().lower()
    if "@" not in addr:
        return ""
    return _MAIL_DOMAINS.get(addr.rsplit("@", 1)[-1], "")


def mail_host(addr: str = "") -> str:
    """IMAP 服务器：地址能认出来就按地址，认不出按设置里选的邮箱类型。"""
    return MAIL_PROVIDERS[provider_of(addr) or mail_provider()]["host"]


def mail_home(addr: str = "") -> str:
    """网页版入口：同上，地址优先。"""
    return MAIL_PROVIDERS[provider_of(addr) or mail_provider()]["home"]


# 应用装在哪：新版 QQ / 微信都只把自己的安装目录写在注册表里，没有 App Paths
_HKLM = winreg.HKEY_LOCAL_MACHINE
_HKCU = winreg.HKEY_CURRENT_USER
_APP_REG = {
    "qq.exe": ((_HKLM, r"SOFTWARE\WOW6432Node\Tencent\QQNT", "Install", "QQ.exe"),
               (_HKCU, r"Software\Tencent\QQNT", "Install", "QQ.exe")),
    "weixin.exe": ((_HKCU, r"Software\Tencent\Weixin", "InstallPath", "Weixin.exe"),),
    "wechat.exe": ((_HKCU, r"Software\Tencent\WeChat", "InstallPath", "WeChat.exe"),),
}
_APP_CACHE: dict[str, str] = {}
_FEISHU_CACHE: dict[str, str] = {}


def _clean_root(root: str) -> str:
    """注册表里的安装目录可能把反斜杠写重了（微信写的是 `D:\\\\Weixin\\\\`），压回单个。"""
    root = str(root or "").strip()
    if root.startswith("\\\\"):        # UNC 路径本来就以 \\ 开头，原样返回
        return root
    while "\\\\" in root:
        root = root.replace("\\\\", "\\")
    return root


def app_path(exe: str) -> str:
    """按注册表里的安装目录拼出应用可执行文件路径；找不到返回空串。"""
    exe = os.path.basename(str(exe or "")).lower()
    if not exe:
        return ""
    if exe in _APP_CACHE:
        return _APP_CACHE[exe]
    found = ""
    for hive, key, value, name in _APP_REG.get(exe, ()):
        try:
            with winreg.OpenKey(hive, key) as k:
                root = _clean_root(winreg.QueryValueEx(k, value)[0])
        except OSError:
            continue
        cand = os.path.join(os.path.expandvars(root), name)
        if os.path.isfile(cand):
            found = cand
            break
    _APP_CACHE[exe] = found
    return found


def _exe_running(exe: str) -> bool:
    """进程里有没有这个 exe（只比文件名，不管路径）。"""
    exe = os.path.basename(str(exe or "")).lower()
    if not exe:
        return False
    try:
        import psutil
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() == exe:
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _running_exe_path(exe: str) -> str:
    """进程在跑时直接问它自己的路径——安装目录被改过、注册表里没写也能拿到。"""
    exe = os.path.basename(str(exe or "")).lower()
    if not exe:
        return ""
    try:
        import psutil
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() != exe:
                continue
            try:
                return p.exe() or ""
            except (psutil.Error, OSError):
                return ""
    except Exception:  # noqa: BLE001
        pass
    return ""


def _first_exe(root: Path, names: tuple[str, ...], depth: int = 3) -> str:
    """在 root 下（含子目录）找名字在 names 里的 exe，最多下钻 depth 层。"""
    if not root.is_dir():
        return ""
    base = len(root.parts)
    try:
        for dirpath, dirs, files in os.walk(root):
            if len(Path(dirpath).parts) - base >= depth:
                dirs[:] = []
            for f in files:
                if f.lower() in names:
                    return str(Path(dirpath) / f)
    except OSError:
        return ""
    return ""


def _exe_from_uninstall(key, names: tuple[str, ...]) -> str:
    """从卸载项的 DisplayIcon / InstallLocation 里挖出 exe 路径。"""
    for val in ("DisplayIcon", "InstallLocation"):
        try:
            raw = str(winreg.QueryValueEx(key, val)[0] or "")
        except OSError:
            continue
        p = raw.strip().split(",")[0].strip().strip('"')
        if not p:
            continue
        cand = Path(os.path.expandvars(p))
        if cand.is_file() and cand.name.lower() in names:
            return str(cand)
        if cand.is_dir():
            hit = _first_exe(cand, names, 2)
            if hit:
                return hit
    return ""


def _uninstall_exe(names: tuple[str, ...]) -> str:
    """卸载项兜底：自定义安装目录（装在 Program Files 等）走这条。"""
    keys = ((_HKCU, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
            (_HKLM, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (_HKLM, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"))
    for hive, key in keys:
        try:
            root = winreg.OpenKey(hive, key)
        except OSError:
            continue
        with root:
            try:
                total = winreg.QueryInfoKey(root)[0]
            except OSError:
                continue
            for i in range(total):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        name = str(winreg.QueryValueEx(k, "DisplayName")[0] or "")
                        if not re.search(r"feishu|lark|飞书", name, re.I):
                            continue
                        hit = _exe_from_uninstall(k, names)
                        if hit:
                            return hit
                except OSError:
                    continue
    return ""


def feishu_exe() -> str:
    """本机飞书客户端的 exe 路径；没装返回空串。

    官方默认装在 %LOCALAPPDATA%\\Feishu（国际版是 Lark），有时还带 app-<版本>
    子目录；私有化版本可能落在 Program Files。正结果缓存，负结果不缓存——
    用户装完客户端不用重启浮屿。
    """
    cached = _FEISHU_CACHE.get("exe")
    if cached:
        return cached
    names = _FEISHU_EXES
    roots = []
    for var in ("LOCALAPPDATA", "APPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(var)
        if base:
            roots.extend((Path(base) / "Feishu", Path(base) / "Lark"))
    found = next((hit for hit in (_first_exe(r, names) for r in roots) if hit), "")
    if not found:
        found = _uninstall_exe(names)
    if found:
        _FEISHU_CACHE["exe"] = found
    return found


_ENTITIES = (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&"))
_NUM_ENTITY_RE = re.compile(r"&#(?:[xX]([0-9a-fA-F]{1,6})|(\d{1,7}));")



def _unescape(t: str) -> str:
    def num(m):
        code = m.group(1)
        try:
            return chr(int(code, 16)) if code else chr(int(m.group(2)))
        except (ValueError, OverflowError):
            return m.group(0)
    t = _NUM_ENTITY_RE.sub(num, t)
    for a, b in _ENTITIES:
        t = t.replace(a, b)
    return t.strip()


def toast_texts(payload) -> list[str]:
    """toast XML 里全部 <text> 文本，按出现顺序（已反转义、去标签、不截断）。

    Windows toast 的约定：<text id="1"> 是标题/发送者，<text id="2"> 是正文。
    QQ 的「通知显示消息摘要」关掉时只有第一段。
    """
    try:
        s = payload.decode("utf-8", "replace") if isinstance(payload, (bytes, bytearray)) else str(payload or "")
        out = []
        for m in _TEXT_RE.finditer(s):
            t = _unescape(re.sub(r"<[^>]+>", "", m.group(1)))
            if t:
                out.append(t)
        return out
    except Exception:  # noqa: BLE001
        return []


def toast_first_text(payload) -> str:
    """toast XML 的第一个 <text>（通常是发送者 / 群名）。解析失败返回空串。"""
    t = toast_texts(payload)
    return t[0][:40] if t else ""


_MAILID_RE = re.compile(r"[?&]mailid=([A-Za-z0-9_\-]+)")
# QQ toast 第二行开头的未读标记：「？   」/「2   」/「99+   」这类
_MAIL_MARK_RE = re.compile(r"^(?:[？?]|\d{1,3}\+?)\s+")


def mail_id_of(url: str) -> str:
    """QQ 邮件 toast 的直达链接里带 `mailid=`，一封邮件一个；没有则空串。"""
    m = _MAILID_RE.search(str(url or ""))
    return m.group(1) if m else ""


def mail_subject(body: str) -> str:
    """取邮件标题。

    QQ 把 toast 第二段写成「标题\\r\\n序号 账号 原始邮件 发件人：…」，整段是一个多行
    blob。气泡和消息列表要的是第一行那句标题，别把发件人摘要一起塞进去。
    """
    t = str(body or "").replace("\r\n", "\n").replace("\r", "\n")
    for line in t.split("\n"):
        line = line.strip()
        if line:
            return line[:160]
    return ""


def mail_preview(body: str) -> str:
    """title 之后的摘要（发件人 / 时间 / 收件人），压成一行，供详情用。"""
    t = str(body or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [x.strip() for x in t.split("\n") if x.strip()]
    rest = lines[1:]
    if rest:
        # QQ 在第二行开头塞了个未读标记：48266 是「？   」，48269 是「2   」
        rest[0] = _MAIL_MARK_RE.sub("", rest[0])
    return re.sub(r"[ \t]{2,}", " ", " · ".join(x for x in rest if x))[:300]


def mail_key(d: dict) -> str:
    """一封邮件的稳定身份：qqmail 认 mailid，imap 认 uid+uidvalidity+账号。

    两种来源拿不到对方的标识，所以只能各自唯一；跨来源的合并另靠标题 + 时间窗。
    空串表示这条是邮件兜底（Thunderbird mbox）之类的无身份记录。
    """
    mid = str(d.get("mailid") or "").strip() or mail_id_of(d.get("url") or "")
    if mid:
        return "m:" + mid
    uid = d.get("uid")
    if uid:
        return f"u:{d.get('account') or ''}:{d.get('uidvalidity') or ''}:{uid}"
    return ""


def split_tag(body: str) -> tuple[str, str]:
    """拆出 QQ 的正文前缀标签。返回 (tag, body)；没有标签时 tag 为空串。

    '[特别关心] 258' -> ('特别关心', '258')
    '[图片]'        -> ('', '[图片]')   # 消息类型占位，是内容本身
    """
    m = _TAG_RE.match(body or "")
    if not m:
        return "", (body or "")
    tag = m.group(1)
    rest = (body or "")[m.end():]
    if tag not in _TAG_LABELS or not rest:
        return "", (body or "")
    return tag, rest


def toast_meta(payload) -> dict:
    """从 QQ toast 的 launch URI 里取结构化字段。

    ntqq-notification://externalCommand?subcmd=openExternalWindow;
    peerUid=…;peerUin=…;peerName=…;chatType=…;fuin=…;windowName=ChatWindow;
    """
    try:
        s = payload.decode("utf-8", "replace") if isinstance(payload, (bytes, bytearray)) else str(payload or "")
        m = _LAUNCH_RE.search(s)
        if not m:
            return {}
        q = m.group(1).split("?", 1)
        if len(q) < 2:
            return {}
        out = {}
        for part in re.split(r"[;&]", q[1]):
            if "=" in part:
                k, v = part.split("=", 1)
                k, v = k.strip(), _unescape(v)
                try:
                    v = urllib.parse.unquote(v)
                except Exception:  # noqa: BLE001
                    pass
                if k and v:
                    out[k] = v
        return out
    except Exception:  # noqa: BLE001
        return {}


# ---------------- hwnd -> exe ----------------

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def exe_of_hwnd(hwnd: int) -> str:
    """窗口句柄 -> 小写 exe 文件名（失败返回空串）。"""
    try:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(wintypes.HWND(int(hwnd)), ctypes.byref(pid))
        if not pid.value:
            return ""
        h = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return os.path.basename(buf.value).lower()
            finally:
                _kernel32.CloseHandle(h)
        try:
            import psutil
            return psutil.Process(pid.value).name().lower()
        except Exception:  # noqa: BLE001
            return ""
    except Exception:  # noqa: BLE001
        return ""


# ---------------- Thunderbird ----------------

def thunderbird_profile() -> Path | None:
    root = Path(os.path.expandvars(r"%APPDATA%\Thunderbird"))
    ini = root / "profiles.ini"
    if not ini.exists():
        return None
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(ini, encoding="utf-8")
    except Exception:  # noqa: BLE001
        return None
    cand: list[tuple[str, bool]] = []
    for sec in cp.sections():
        if sec.lower().startswith("install") and cp[sec].get("default"):
            cand.append((cp[sec]["default"], True))
    for sec in cp.sections():
        s = cp[sec]
        if sec.lower().startswith("profile") and s.get("path") and s.get("default") == "1":
            cand.append((s["path"], s.get("isrelative", "1") == "1"))
    for sec in cp.sections():
        s = cp[sec]
        if sec.lower().startswith("profile") and s.get("path"):
            cand.append((s["path"], s.get("isrelative", "1") == "1"))
    for path, rel in cand:
        p = (root / path) if rel else Path(path)
        if (p / "ImapMail").is_dir() or (p / "Mail").is_dir():
            return p
    return None


def inbox_files(profile: Path) -> list[Path]:
    out = []
    for sub in ("ImapMail", "Mail"):
        base = profile / sub
        if not base.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(base):
            for f in files:
                if f in ("INBOX", "Inbox"):
                    out.append(Path(dirpath) / f)
    return out


# ---------------- service ----------------

class NotifyService(QtCore.QObject):
    notified = QtCore.Signal(dict)        # {kind, name, source:'toast'|'flash'|'file', time, [sender]}
    counts_changed = QtCore.Signal(dict)  # {kind: n}

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)  # 让 bg 的 invoker 在主线程创建（否则 on_done 回调发不回来）
        self.counts: dict[str, int] = {}
        self.history: list[dict] = []
        self._last_by_kind: dict[str, float] = {}
        self._last_mail_toast = 0.0
        self._max_id: int | None = None
        self._busy = False
        self._mail_busy = False
        self._lock = threading.Lock()
        self._inbox_state: dict[str, tuple[int, float]] | None = None
        self._profile: Path | None = None
        self._running = False

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._tick)
        self._mail_timer = QtCore.QTimer(self)
        self._mail_timer.setInterval(MAIL_FILE_MS)
        self._mail_timer.timeout.connect(self._mail_tick)

    # ---------- lifecycle ----------
    def start(self):
        self._running = True
        self._load_store()
        self._timer.start()
        self._mail_timer.start()
        self._tick()
        self._mail_tick()

    def stop(self):
        self._running = False
        self._timer.stop()
        self._mail_timer.stop()

    # ---------- public ----------
    def clear(self, kind: str):
        if self.counts.get(kind):
            self.counts[kind] = 0
            self.counts_changed.emit(dict(self.counts))

    def open(self, kind: str, row: dict | None = None) -> bool:
        """点开某类消息：QQ / 微信唤出各自的面板，邮件打开对应邮箱的网页版。

        返回 True 表示已经交给目标应用（无论它最后有没有抢到前台）。
        """
        row = row or {}
        done = False
        if kind == "mail":
            done = self._open_mail(row)
        elif kind == "feishu":
            done = self._open_feishu(row)
        elif kind in _APP_EXES:
            done = self._open_chat(kind)
        if not done:
            path = self._target_path(kind)
            if path:
                opener = getattr(self, "opener", None)     # app.py 注入：已打开则切换窗口
                if opener is not None:
                    done = opener(expand(path)) != "failed"
                else:
                    done = launch(expand(path))
        self.clear(kind)
        return done

    def _target_path(self, kind: str) -> str:
        """兜底用：配置里写的打开目标 → 注册表里的安装路径 → 进程映射里的 exe 名。"""
        raw = str(cfg.get(f"notify.open.{kind}") or "").strip()
        if raw:
            return raw
        for exe in _APP_EXES.get(kind, ()):
            p = app_path(exe)
            if p:
                return p
        exe = next((e for e, m in (cfg.get("notify.flash_processes") or {}).items()
                    if m.get("kind") == kind), "")
        return app_path(exe) if exe else ""

    def _open_chat(self, kind: str) -> bool:
        """QQ / 微信：进程在跑就唤出它自己的面板，没跑才启动。

        在跑但唤不出来时也不重启一份——QQ / 微信都只允许单实例，再拉一次只会
        多出一个卡在登录界面的进程，所以这种情况直接算处理完。
        """
        exes = _APP_EXES.get(kind, ())
        summoner = getattr(self, "summoner", None)
        for exe in exes:
            if not _exe_running(exe):
                continue
            if summoner is not None:
                summoner(exe)
            return True
        path = self._target_path(kind)
        return bool(path) and launch(expand(path))

    def _open_mail(self, row: dict) -> bool:
        """邮件：开它对应的网页版。

        消息里带着 QQ 给的直达链接（`https://wx.mail.qq.com/login/login?...&mailid=...`），
        交给浏览器就是 Windows 通知中心点邮件时的效果——落地的窗口标题就叫「QQ邮箱」。
        试过更"原生"的 `ntqq-notification://…subcmd=openEmail`：QQ 收到后只是把它自己那个
        「QQ邮箱提醒」窗口选中/激活，托盘态下那个窗口是隐藏的，而且 `ShowWindow(SW_SHOW)`
        强显出来是白屏（Chromium 外壳不走自己的显示流程），所以这条路不可靠，不用。
        163 / Gmail 没有直达链接，开各自网页版。
        """
        url = str(row.get("url") or "").strip()
        return launch(url or self._webmail(row))

    @staticmethod
    def _webmail(row: dict | None = None) -> str:
        """该开哪个网页版：配置里的自定义入口优先，否则按账号/设置推。"""
        custom = str(cfg.get("mail.webmail") or "").strip()
        return custom or mail_home(str((row or {}).get("account") or ""))

    def _open_feishu(self, row: dict) -> bool:
        """飞书：装了本地客户端就打开它，没装才开网页版会话页。

        客户端在托盘里收着时没有可见窗口，`summon()` 那套「找窗口 / 发显示热键」
        可能都落空；飞书是单实例，再拉一次 exe 会把已有主窗口顶到前台，所以最后
        用这条路兜底。网页版地址优先用 `notify.open.feishu`，留空用官方入口。
        """
        running = next((n for n in _FEISHU_EXES if _exe_running(n)), "")
        if running:
            summoner = getattr(self, "summoner", None)
            if summoner is not None and summoner(running):
                return True
            exe = _running_exe_path(running) or feishu_exe()
            if exe and launch(exe):
                return True
        else:
            exe = feishu_exe()
            if exe and launch(exe):
                return True
        url = str(cfg.get("notify.open.feishu") or "").strip() or _FEISHU_WEB
        return launch(expand(url))

    def on_flash(self, hwnd: int):
        try:
            exe = exe_of_hwnd(int(hwnd))
            if not exe:
                return
            m = (cfg.get("notify.flash_processes") or {}).get(exe)
            if not m:
                return
            kind = m.get("kind", exe)
            now = time.time()
            if now - self._last_by_kind.get(kind, 0) < FLASH_DEDUPE_S:
                return
            self._emit({"kind": kind, "name": m.get("name", kind), "source": "flash", "time": now})
        except Exception:  # noqa: BLE001
            pass

    # ---------- internal ----------
    def _emit(self, d: dict):
        kind = d["kind"]
        self._last_by_kind[kind] = time.time()
        if kind == "mail":
            if d.get("source") in ("toast", "qqmail"):
                self._last_mail_toast = time.time()
            if d.get("source") not in ("imap", "qqmail"):
                d.pop("sender", None)
            # 身份先补齐：toast 的直达链接就带 mailid，不用等 _on_rows 去填
            if not d.get("mailid"):
                mid = mail_id_of(d.get("url") or "")
                if mid:
                    d["mailid"] = mid
            if not str(d.get("subject") or "").strip():
                # 历史记录里老的邮件没有 subject 字段，只存过整段 blob
                subj = mail_subject(d.get("body") or "")
                if subj:
                    d["subject"] = subj
            # QQ 客户端自己也会为 QQ 邮箱弹「新邮件来自 …」，和 IMAP 拉到的同一封：
            # 跨来源按标题 + 时间窗配对，只留一条（imap 更权威）。同来源同标题的两封
            # 是两封不同的信（连续回复 / 跟帖都长这样），不能合并。
            if self._dup_mail(d):
                return
        # 隐私门必须在落盘与 emit 之前：否则正文已经写进 messages.json，遮挡就成了摆设。
        # subject 不清：标题不是正文（通知 toast 本来就显示它），而且跨来源去重要靠它。
        if cfg.get("notify.privacy"):
            d.pop("body", None)
            d.pop("tag", None)
            d.pop("url", None)
        if d.get("body"):
            d["body"] = d["body"][:400]
        self.history.insert(0, d)
        del self.history[hist_max():]
        self.counts[kind] = self.counts.get(kind, 0) + 1
        self._save_store()
        self.notified.emit(d)
        self.counts_changed.emit(dict(self.counts))

    def _dup_mail(self, d: dict) -> bool:
        """同一封邮件被 IMAP 和 QQ toast 各报一次时去重。返回 True 表示应丢弃 d。

        只合并**来源不同**的两条：QQ 客户端给 QQ 邮箱弹的 toast 与 IMAP 拉到的那封
        是同一封信。两个 imap（同标题的两次不同来信）或两个 qqmail（同标题的两封
        邮件，mailid 不同）都是各自独立的信，必须各自提醒一次——早先按标题一律
        `return True` 会把它们全部吞掉，用户看到的就是「有新邮件但没通知」。
        """
        subj = str(d.get("subject") or "").strip() or mail_subject(d.get("body") or "")
        if not subj:
            return False
        mid = str(d.get("mailid") or "").strip()
        now = d.get("time") or time.time()
        src = d.get("source")
        for i, r in enumerate(self.history):
            if r.get("kind") != "mail":
                continue
            if abs((r.get("time") or 0) - now) > DEDUPE_MAIL_S:
                continue
            same_src = r.get("source") == src
            if same_src:
                # 同一来源：只有 mailid 相同才是同一封（qqmail 之间）；imap 的 uid 已经
                # 保证不重复入库，这里不用再管
                if mid and mid == str(r.get("mailid") or ""):
                    return True
                continue
            rsub = str(r.get("subject") or "").strip() or mail_subject(r.get("body") or "")
            if rsub != subj:
                continue
            # 撞上了：imap 比 qqmail 权威（有 uid、能点开看正文）
            if src == "qqmail" and r.get("source") == "imap":
                return True
            if src == "imap" and r.get("source") == "qqmail":
                # 用 imap 这条替换掉先前那条（有 uid），但别再弹一次气泡
                d["mailid"] = str(r.get("mailid") or "")
                if not d.get("url") and r.get("url"):
                    d["url"] = r["url"]
                self.history[i] = d
                self._save_store()
                self.notified.emit({**d, "silent": True})
                return True
            return True
        return False

    @staticmethod
    def _normalize_row(r: dict) -> dict:
        """补齐老记录的邮件身份：subject / mailid 是后加的字段，旧 messages.json 没有。

        不补的话历史的邮件行在去重比对里只有整段 blob 当键，标题相同就互相吞。
        """
        if r.get("kind") == "mail":
            if not str(r.get("subject") or "").strip():
                subj = mail_subject(r.get("body") or "")
                if subj:
                    r["subject"] = subj
            if not r.get("mailid"):
                mid = mail_id_of(r.get("url") or "")
                if mid:
                    r["mailid"] = mid
        return r

    # ---------- store ----------
    def _load_store(self):
        if not cfg.get("notify.store"):
            return
        try:
            rows = json.loads(MSG_STORE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        hist = [self._normalize_row(r) for r in rows
                if isinstance(r, dict) and r.get("kind")][:hist_max()]
        if not hist:
            return
        self.history = hist
        counts: dict[str, int] = {}
        for r in hist:
            counts[r["kind"]] = counts.get(r["kind"], 0) + 1
        self.counts = counts

    def _save_store(self):
        if not cfg.get("notify.store"):
            return
        try:
            tmp = MSG_STORE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.history, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, MSG_STORE)
        except Exception:  # noqa: BLE001
            pass

    def _forget_bodies(self):
        """隐私开关打开时，抹掉内存与磁盘上已存的正文（标题留着，它本来就在通知里）。"""
        for r in self.history:
            r.pop("body", None)
            r.pop("tag", None)
        self._save_store()

    def set_privacy(self, on: bool):
        cfg.set("notify.privacy", bool(on))
        if on:
            self._forget_bodies()
        self.counts_changed.emit(dict(self.counts))

    @staticmethod
    def _map_handler(primary: str, apps: dict):
        # 前缀后必须是结尾或非字母数字（'ThunderbirdToast-990…' 命中，'QQExtension_…' 不命中）
        for prefix, m in apps.items():
            if primary and primary.startswith(prefix):
                rest = primary[len(prefix):]
                if not rest or not rest[0].isalnum():
                    return m
        return None

    def _tick(self):
        if self._busy or not self._running:
            return
        self._busy = True
        run_bg(self._poll_db, on_done=self._on_rows, on_error=lambda e: setattr(self, "_busy", False))

    def _query(self, sql: str, args=()):
        uri = "file:" + WPN_DB.replace("\\", "/") + "?mode=ro"
        last = None
        for _ in range(4):
            try:
                con = sqlite3.connect(uri, uri=True, timeout=1.0)
                try:
                    return con.execute(sql, args).fetchall()
                finally:
                    con.close()
            except sqlite3.OperationalError as e:
                last = e
                if "locked" in str(e).lower() or "busy" in str(e).lower():
                    time.sleep(0.15)
                    continue
                raise
        raise last  # type: ignore[misc]

    def _poll_db(self):
        if not os.path.exists(WPN_DB):
            return []
        if self._max_id is None:
            r = self._query("SELECT MAX(Id) FROM Notification")
            self._max_id = int(r[0][0] or 0) if r else 0
            return []
        rows = self._query(
            "SELECT n.Id, h.PrimaryId, n.ArrivalTime, n.Type, n.Payload FROM Notification n "
            "JOIN NotificationHandler h ON h.RecordId = n.HandlerId WHERE n.Id > ? ORDER BY n.Id",
            (self._max_id,))
        if rows:
            self._max_id = max(int(r[0]) for r in rows)
        return rows

    def _on_rows(self, rows):
        self._busy = False
        if not rows:
            return
        apps = cfg.get("notify.toast_apps") or {}
        for _id, primary, arrival, ntype, payload in rows:
            try:
                if str(ntype or "").lower() not in ("toast", ""):
                    continue
                m = self._map_handler(str(primary or ""), apps)
                if not m:
                    continue
                kind = m.get("kind", "other")
                d = {"kind": kind, "name": m.get("name", kind), "source": "toast",
                     "time": filetime_to_epoch(arrival)}
                if kind in ("qq", "wechat"):
                    # QQ 客户端的「新邮件来自 …」和聊天消息共用同一个 handler，
                    # 只能靠 launch 里的 subcmd 区分：聊天是 openExternalWindow，邮箱是 openEmail。
                    # 邮箱那条归到 mail，且不参与 QQ 未读计数，否则一封邮件会被算两次。
                    meta = toast_meta(payload)
                    if m.get("kind") == "qq" and meta.get("subcmd") == "openEmail":
                        kind = "mail"
                        d["kind"] = "mail"
                        d["name"] = "邮件"
                        d["source"] = "qqmail"
                        # QQ 给的 url 直达这封邮件；留着点开时用
                        if meta.get("url"):
                            d["url"] = meta["url"]
                            d["mailid"] = mail_id_of(meta["url"])
                    texts = toast_texts(payload)
                    if texts:
                        d["sender"] = texts[0][:40]
                    if len(texts) > 1:
                        tag, body = split_tag(texts[1])
                        if tag:
                            d["tag"] = tag
                        if body:
                            d["body"] = body
                    if kind == "mail":
                        # 第二段是「标题\r\n序号 账号 原始邮件 发件人：…」的多行 blob，
                        # 气泡 / 列表 / 去重都只该看第一行的标题
                        d["subject"] = mail_subject(d.get("body") or "")
                    if meta.get("peerUin"):
                        d["peer"] = meta["peerUin"]
                    if meta.get("chatType"):
                        d["chat"] = meta["chatType"]
                self._emit(d)
            except Exception:  # noqa: BLE001
                continue

    # ---------- recent (debug / test) ----------
    def recent_mapped(self, n: int = 3) -> list[dict]:
        """数据库里最近 n 条已映射通知（阻塞，供测试；不含正文）。"""
        apps = cfg.get("notify.toast_apps") or {}
        rows = self._query(
            "SELECT n.Id, h.PrimaryId, n.ArrivalTime, n.Type, n.Payload FROM Notification n "
            "JOIN NotificationHandler h ON h.RecordId = n.HandlerId ORDER BY n.Id DESC LIMIT 500")
        out = []
        for _id, primary, arrival, ntype, payload in rows:
            m = self._map_handler(str(primary or ""), apps)
            if m and str(ntype or "").lower() == "toast":
                d = {"id": _id, "kind": m.get("kind"), "time": filetime_to_epoch(arrival),
                     "sender_len": len(toast_first_text(payload))}
                out.append(d)
                if len(out) >= n:
                    break
        return out

    # ---------- mail file fallback ----------
    def _mail_tick(self):
        if self._mail_busy or not self._running:
            return
        self._mail_busy = True
        run_bg(self._scan_inbox, on_done=self._on_inbox, on_error=lambda e: setattr(self, "_mail_busy", False))

    def _scan_inbox(self):
        if self._profile is None:
            self._profile = thunderbird_profile()
        if self._profile is None:
            return None
        st = {}
        for p in inbox_files(self._profile):
            try:
                s = p.stat()
                st[str(p)] = (s.st_size, s.st_mtime)
            except OSError:
                continue
        return st

    def _on_inbox(self, st):
        self._mail_busy = False
        if st is None:
            return
        prev = self._inbox_state
        self._inbox_state = st
        if prev is None:
            return
        grew = any(path in prev and size > prev[path][0] for path, (size, _m) in st.items())
        if grew and time.time() - self._last_mail_toast > MAIL_TOAST_GRACE_S:
            m = (cfg.get("notify.toast_apps") or {}).get("ThunderbirdToast") or {}
            self._emit({"kind": "mail", "name": m.get("name", "邮件"), "source": "file", "time": time.time()})
