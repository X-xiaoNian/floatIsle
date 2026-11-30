# -*- coding: utf-8 -*-
"""Clash Verge Rev（mihomo 内核）状态与控制。

传输：先试 HTTP external-controller（0.6s 内能连上才用），否则走 Windows 命名管道
（\\\\.\\pipe\\verge-mihomo-*），在管道上手写 HTTP/1.1（Connection: close）。选择结果会缓存，失败时重新探测。

信号 updated(dict):
  {ok, error, running, mode('rule'|'global'|'direct'), tun(bool), up, down (B/s), conns,
   group, node, nodes:[names], delay(ms|None), sysproxy(bool), transport('http'|'pipe'|'')}
"""
from __future__ import annotations

import ctypes
import json
import os
import threading
import time
import winreg
from typing import Callable
from urllib.parse import quote

import httpx
from PySide6 import QtCore

from floatisle.core.bg import launch, run_bg, ui
from floatisle.core.config import cfg, expand

PIPE_DIR = "\\\\.\\pipe\\"
INET_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
SKIP_GROUPS = {"GLOBAL", "DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"}
GROUP_TYPES = {"Selector", "URLTest", "Fallback", "LoadBalance", "Relay"}
DELAY_URL = "http://www.gstatic.com/generate_204"


class ClashError(Exception):
    pass


# ---------------- 极简 HTTP/1.1 over named pipe ----------------

def _parse_response(raw: bytes) -> tuple[int, dict, bytes]:
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        raise ClashError("响应不完整")
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ", 2)
    if len(parts) < 2 or not parts[0].startswith("HTTP/"):
        raise ClashError("响应格式错误")
    status = int(parts[1])
    headers = {}
    for ln in lines[1:]:
        k, _, v = ln.partition(":")
        headers[k.strip().lower()] = v.strip()
    if "chunked" in headers.get("transfer-encoding", "").lower():
        body = _dechunk(body)
    elif "content-length" in headers:
        body = body[: int(headers["content-length"])]
    return status, headers, body


def _dechunk(data: bytes) -> bytes:
    out, i = bytearray(), 0
    while True:
        j = data.find(b"\r\n", i)
        if j < 0:
            break
        size = int(data[i:j].split(b";")[0].strip() or b"0", 16)
        if size == 0:
            break
        out += data[j + 2: j + 2 + size]
        i = j + 2 + size + 2
    return bytes(out)


def _complete(buf: bytes) -> bool:
    """已收到完整响应（不必等对端关闭）。"""
    head, sep, body = buf.partition(b"\r\n\r\n")
    if not sep:
        return False
    h = head.lower()
    if b"transfer-encoding: chunked" in h:
        return body.endswith(b"0\r\n\r\n")
    for ln in h.split(b"\r\n"):
        if ln.startswith(b"content-length:"):
            try:
                return len(body) >= int(ln.split(b":", 1)[1])
            except ValueError:
                return False
    if head.split(b" ", 2)[1:2] in ([b"204"], [b"304"]):
        return True
    return False


def pipe_request(pipe: str, method: str, path: str, secret: str, body: bytes | None = None) -> tuple[int, bytes]:
    req = [f"{method} {path} HTTP/1.1", "Host: localhost", "Connection: close", "Accept: application/json"]
    if secret:
        req.append(f"Authorization: Bearer {secret}")
    if body is not None:
        req.append("Content-Type: application/json")
        req.append(f"Content-Length: {len(body)}")
    data = ("\r\n".join(req) + "\r\n\r\n").encode("utf-8") + (body or b"")
    f = None
    for attempt in range(6):
        try:
            f = open(pipe, "r+b", buffering=0)
            break
        except OSError as e:
            if getattr(e, "winerror", 0) == 231 or e.errno == 16:  # ERROR_PIPE_BUSY
                time.sleep(0.05 * (attempt + 1))
                continue
            raise
    if f is None:
        raise ClashError("管道忙")
    buf = b""
    with f:
        f.write(data)
        while True:
            try:
                chunk = f.read(65536)
            except OSError:  # ERROR_BROKEN_PIPE = 对端关闭
                break
            if not chunk:
                break
            buf += chunk
            if _complete(buf):
                break
    status, _h, payload = _parse_response(buf)
    return status, payload


def find_pipe(configured: str = "") -> str:
    try:
        names = os.listdir(PIPE_DIR)
    except OSError:
        names = []
    if configured:
        base = configured.replace("/", "\\").split("\\")[-1]
        if base in names:
            return PIPE_DIR + base
    for n in names:
        if n.lower().startswith("verge-mihomo") and not n.lower().startswith("clash-verge-service"):
            return PIPE_DIR + n
    return ""


# ---------------- 系统代理 ----------------

def read_sysproxy() -> tuple[bool, str]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INET_KEY) as k:
            en = winreg.QueryValueEx(k, "ProxyEnable")[0]
            try:
                srv = winreg.QueryValueEx(k, "ProxyServer")[0]
            except OSError:
                srv = ""
        return bool(en), str(srv or "")
    except OSError:
        return False, ""


def read_pac() -> str:
    """当前 WinINET 的「自动配置脚本」地址（`AutoConfigURL`）。

    它在 WinINET 里的优先级**高于**手动代理：只要 `AutoConfigURL` 有值，
    `ProxyEnable=1` + `ProxyServer` 就是摆设 —— 流量按 PAC 走，看起来像"代理没打开"。
    Clash Verge 的「代理自动配置」模式、公司组策略都会写它。
    """
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INET_KEY) as k:
            return str(winreg.QueryValueEx(k, "AutoConfigURL")[0] or "")
    except OSError:
        return ""


# 开代理时被临时摘掉的 PAC 地址，关代理时还原
_PAC_BACKUP: str = ""


def clear_pac() -> str:
    """摘掉会抢在手动代理前面的 PAC，返回摘掉前的地址以便还原。"""
    url = read_pac()
    if not url:
        return ""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INET_KEY, 0, winreg.KEY_SET_VALUE) as k:
        try:
            winreg.DeleteValue(k, "AutoConfigURL")
        except OSError:
            winreg.SetValueEx(k, "AutoConfigURL", 0, winreg.REG_SZ, "")
    return url


def restore_pac(url: str) -> None:
    """把 clear_pac() 摘掉的 PAC 地址写回去。"""
    if not url:
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INET_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "AutoConfigURL", 0, winreg.REG_SZ, url)


def write_sysproxy(enable: bool, port: int):
    """开关 Windows 系统代理（WinINET）。

    开的时候顺手摘掉 `AutoConfigURL`：PAC 在 WinINET 里优先于手动代理，留着它
    就会出现「注册表 ProxyEnable=1、磁贴也亮了，但流量还是按 PAC 走」的假开启。
    关的时候把摘掉的 PAC 写回去，不动 `AutoDetect`（「自动检测设置」不抢手动代理）。
    """
    global _PAC_BACKUP
    if enable:
        _PAC_BACKUP = clear_pac()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INET_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1 if enable else 0)
        if enable:
            winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, f"127.0.0.1:{int(port)}")
    wininet = ctypes.WinDLL("wininet")
    wininet.InternetSetOptionW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
    wininet.InternetSetOptionW(None, 39, None, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
    wininet.InternetSetOptionW(None, 37, None, 0)  # INTERNET_OPTION_REFRESH
    if not enable and _PAC_BACKUP:
        restore_pac(_PAC_BACKUP)       # 放在刷新之后：写太早会被 WinINET 归一化时清掉
        _PAC_BACKUP = ""
        wininet.InternetSetOptionW(None, 39, None, 0)
        wininet.InternetSetOptionW(None, 37, None, 0)


# ---------------- service ----------------

class ClashService(QtCore.QObject):
    updated = QtCore.Signal(dict)
    notice = QtCore.Signal(str)          # 需要用户知道的失败原因（主线程）

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)  # 确保 bg 回调 invoker 在主线程创建
        self._secret = ""
        self._controller = ""
        self._pipe_cfg = ""
        self._transport: str = ""   # 'http' | 'pipe' | ''
        self._pipe = ""
        self._http = httpx.Client(timeout=httpx.Timeout(3.0, connect=0.6), trust_env=False)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_totals: tuple[float, int, int] | None = None
        self._last_proxies_t = 0.0
        self._proxy_info: dict = {"group": "", "node": "", "nodes": [], "delay": None}
        # 刚点过「系统代理」时先按住这个读数，等下一轮轮询把注册表的真实值读回来再放开：
        # 写入只要几毫秒，而轮询是 1s 一轮，不按住的话点完这一秒里 UI 还是旧状态，
        # 看着像"没反应"，用户会再点一次，两次切换正好抵消。
        self._proxy_hold: bool | None = None
        self._proxy_hold_until = 0.0
        self.last: dict = {}

    # ---------- lifecycle ----------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="floatisle-clash", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    # ---------- config / transport ----------
    def _load_config(self):
        d = expand(cfg.get("clash.config_dir") or "")
        for name in ("config.yaml", "clash-verge.yaml"):
            p = os.path.join(d, name)
            if not os.path.exists(p):
                continue
            try:
                import yaml
                with open(p, encoding="utf-8") as f:
                    c = yaml.safe_load(f) or {}
            except Exception:  # noqa: BLE001
                continue
            self._secret = str(c.get("secret") or "")
            self._controller = str(c.get("external-controller") or "")
            self._pipe_cfg = str(c.get("external-controller-pipe") or "")
            return

    def _detect(self):
        self._load_config()
        self._transport = ""
        if self._controller:
            host = self._controller
            if host.startswith(":"):
                host = "127.0.0.1" + host
            host = host.replace("0.0.0.0", "127.0.0.1")
            try:
                r = self._http.get(f"http://{host}/version", headers=self._auth(),
                                   timeout=httpx.Timeout(1.0, connect=0.6))
                if r.status_code < 500:
                    self._controller = host
                    self._transport = "http"
                    return
            except Exception:  # noqa: BLE001
                pass
        self._pipe = find_pipe(self._pipe_cfg)
        if self._pipe:
            self._transport = "pipe"

    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self._secret}"} if self._secret else {}

    def _request(self, method: str, path: str, payload=None, timeout: float = 3.0):
        """返回解析后的 JSON（或 None）。失败抛异常。"""
        with self._lock:
            if not self._transport:
                self._detect()
            transport = self._transport
        if not transport:
            raise ClashError("Clash 未运行")
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        try:
            if transport == "http":
                r = self._http.request(method, f"http://{self._controller}{path}", content=body,
                                       headers={**self._auth(), "Content-Type": "application/json"},
                                       timeout=httpx.Timeout(timeout, connect=0.6))
                status, data = r.status_code, r.content
            else:
                status, data = pipe_request(self._pipe, method, path, self._secret, body)
        except (OSError, httpx.TransportError, ClashError):
            with self._lock:
                self._transport = ""  # 下次重新探测
            raise
        if status == 401:
            with self._lock:
                self._transport = ""
            raise ClashError("鉴权失败（secret）")
        if status >= 400:
            msg = ""
            try:
                msg = json.loads(data).get("message", "")
            except Exception:  # noqa: BLE001
                pass
            raise ClashError(f"HTTP {status} {msg}".strip())
        if not data:
            return None
        try:
            return json.loads(data)
        except ValueError:
            return None

    # ---------- polling ----------
    def _loop(self):
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                d = self._poll()
            except Exception as e:  # noqa: BLE001
                en, _ = read_sysproxy()
                self._last_totals = None
                down_err = isinstance(e, (FileNotFoundError, httpx.ConnectError)) or "未运行" in str(e)
                d = {"ok": False, "error": "Clash 未运行" if down_err else f"Clash 连接失败：{str(e)[:60]}",
                     "running": False, "mode": "", "tun": False, "up": 0, "down": 0, "conns": 0,
                     "group": "", "node": "", "nodes": [], "delay": None, "sysproxy": en, "transport": ""}
            self.last = d
            self.updated.emit(d)
            wait = (1.0 if d.get("ok") else 3.0) - (time.monotonic() - t0)
            self._wake.wait(max(0.05, wait))
            self._wake.clear()

    def _poll(self) -> dict:
        conf = self._request("GET", "/configs") or {}
        mode = str(conf.get("mode") or "").lower()
        tun = bool((conf.get("tun") or {}).get("enable"))
        conn = self._request("GET", "/connections") or {}
        now = time.monotonic()
        upt, dnt = int(conn.get("uploadTotal") or 0), int(conn.get("downloadTotal") or 0)
        up = down = 0.0
        if self._last_totals:
            t, u0, d0 = self._last_totals
            dt = max(0.2, now - t)
            if upt >= u0 and dnt >= d0:
                up, down = (upt - u0) / dt, (dnt - d0) / dt
        self._last_totals = (now, upt, dnt)
        if time.time() - self._last_proxies_t > 5 or self._proxy_info.get("_mode") != mode:
            try:
                self._proxy_info = self._proxies(mode)
                self._proxy_info["_mode"] = mode
                self._last_proxies_t = time.time()
            except Exception:  # noqa: BLE001
                pass
        en, _srv = read_sysproxy()
        en, stale = self._resolve_proxy_hold(en)
        if stale:
            self.notice.emit("系统代理被其他程序改回了")
        pi = self._proxy_info
        return {"ok": True, "error": "", "running": True, "mode": mode, "tun": tun,
                "up": up, "down": down, "conns": len(conn.get("connections") or []),
                "group": pi.get("group", ""), "node": pi.get("node", ""), "nodes": list(pi.get("nodes", [])),
                "delay": pi.get("delay"), "sysproxy": en, "transport": self._transport}

    def _resolve_proxy_hold(self, actual: bool) -> tuple[bool, bool]:
        """把轮询读到的注册表值跟「刚点下去的目标值」对一下，返回 (对外显示值, 是否被改回)。

        点完到下一轮轮询之间（最多 1s）先用目标值显示，避免 UI 停在上一个状态；
        轮询把真值读回来后：一致就放开，不一致说明被别的程序（例如 Clash Verge 的
        proxy guard）改回去了，这时放开并报告一次。
        """
        target, until = self._proxy_hold, self._proxy_hold_until
        if target is None:
            return actual, False
        if actual == target:
            self._proxy_hold = None
            return actual, False
        if time.monotonic() < until:
            return target, False               # 还没等到新读数：先按目标值显示
        self._proxy_hold = None
        return actual, True

    @staticmethod
    def _last_delay(proxies: dict, name: str, depth: int = 0):
        p = proxies.get(name) or {}
        hist = p.get("history") or []
        if hist:
            dl = hist[-1].get("delay")
            if dl:
                return int(dl)
            if p.get("type") not in GROUP_TYPES:
                return None
        if p.get("now") and depth < 4:
            return ClashService._last_delay(proxies, p["now"], depth + 1)
        return None

    def _proxies(self, mode: str) -> dict:
        data = (self._request("GET", "/proxies") or {}).get("proxies") or {}
        glob = data.get("GLOBAL") or {}
        group = ""
        if mode == "global" and glob:
            group = "GLOBAL"
        else:
            order = list(glob.get("all") or []) or list(data.keys())
            for n in order:
                p = data.get(n) or {}
                if n not in SKIP_GROUPS and p.get("type") == "Selector":
                    group = n
                    break
        if not group:
            return {"group": "", "node": "", "nodes": [], "delay": None}
        g = data.get(group) or {}
        node = g.get("now") or ""
        return {"group": group, "node": node, "nodes": list(g.get("all") or []),
                "delay": self._last_delay(data, node) if node else None}

    def _after_change(self, _res=None):
        self._last_proxies_t = 0
        self._wake.set()

    # ---------- controls ----------
    def set_mode(self, mode: str):
        if mode not in ("rule", "global", "direct"):
            return
        run_bg(self._request, "PATCH", "/configs", {"mode": mode}, on_done=self._after_change)

    def select(self, group: str, name: str):
        run_bg(self._request, "PUT", "/proxies/" + quote(group, safe=""), {"name": name},
               on_done=self._after_change)

    def set_tun(self, enable: bool):
        run_bg(self._request, "PATCH", "/configs", {"tun": {"enable": bool(enable)}}, on_done=self._after_change)

    def test_delay(self, name: str, cb: Callable[[int | None], None]):
        """测速 -> cb(ms 或 None)（主线程回调）。"""
        def work():
            path = (f"/proxies/{quote(name, safe='')}/delay?timeout=3000&url={quote(DELAY_URL, safe='')}")
            try:
                d = self._request("GET", path, timeout=5.0) or {}
            except ClashError:
                return None
            dl = d.get("delay")
            return int(dl) if dl else None
        run_bg(work, on_done=lambda ms: (cb(ms), self._after_change()), on_error=lambda e: cb(None))

    def set_sysproxy(self, enable: bool | None = None):
        """切换系统代理。

        `enable=None` 表示「按当前真实状态取反」——**以注册表为准，不看界面上的显示**。
        界面读数最多落后一轮轮询（成功 1 秒、失败 3 秒），拿它取反会出现
        「点了却什么都没变」：界面以为开着、实际是关的，取反得到 False，
        于是又写了一次「关」——磁贴看着没反应，系统代理也没打开。

        另外先乐观更新 UI，写入后回读校验，失败就说清原因。
        """
        if enable is None:
            # 上一次切换还没落定时以目标值为基准，否则连点两下会都往同一个方向写
            enable = not (self._proxy_hold if self._proxy_hold is not None else read_sysproxy()[0])
        enable = bool(enable)
        self._proxy_hold = enable
        self._proxy_hold_until = time.monotonic() + 2.0
        self._push_sysproxy(enable)        # 立刻反映到磁贴，不等轮询

        def work() -> bool:
            write_sysproxy(enable, int(cfg.get("clash.proxy_port") or 7897))
            return read_sysproxy()[0]      # 回读：确认真的写进去了

        def done(actual: bool):
            if actual != enable:
                self._proxy_hold = None
                self._push_sysproxy(actual)
                self.notice.emit("系统代理没能切换（注册表被拒绝写入）")
                return
            self._wake.set()

        run_bg(work, on_done=done, on_error=lambda e: self._sysproxy_failed(enable, e))

    def _sysproxy_failed(self, enable: bool, err: Exception):
        self._proxy_hold = None
        try:
            actual = read_sysproxy()[0]
        except Exception:  # noqa: BLE001
            actual = not enable
        self._push_sysproxy(actual)
        self.notice.emit(f"系统代理切换失败：{str(err)[:60]}")

    def _push_sysproxy(self, on: bool):
        """把系统代理状态立刻推给界面，不等下一轮轮询。

        轮询线程维护的 self.last 不在这里改，所以复制一份再覆盖 sysproxy。
        """
        d = dict(self.last)
        if not d:
            d = {"ok": True, "error": "", "running": True, "mode": "", "tun": False,
                 "up": 0.0, "down": 0.0, "conns": 0, "group": "", "node": "", "nodes": [],
                 "delay": None, "transport": ""}
        d["sysproxy"] = bool(on)
        self.updated.emit(d)

    def open_app(self):
        p = expand(cfg.get("clash.app") or "")
        if p:
            launch(p)
