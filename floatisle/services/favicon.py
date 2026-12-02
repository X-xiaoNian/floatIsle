# -*- coding: utf-8 -*-
"""网站图标与网络图片：下载、格式嗅探、按内容哈希落盘缓存。

主页启动器用它做两件事：
- 网址项自动取网站图标（`fetch_site_async`）；
- 右键「从网址读取图标…」把任意 http(s) 图片存进同一份缓存（`fetch_image_async`）。

缓存目录 `DATA_DIR/favicons`，文件名 `<sha1(raw)[:20]>.<ext>`，命中就不再联网。
这里只负责下载与格式校验，解码成 QPixmap 要回主线程做（见 `ui/icons.py`）。
同一个站点并发只发一次请求：重建启动器时几格会同时要同一张图。
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from urllib.parse import urljoin, urlsplit

import httpx

from ..core.config import DATA_DIR

try:                                    # 只有 Windows 才有；其它平台直接走环境变量
    import winreg
except ImportError:                     # pragma: no cover
    winreg = None

ICON_DIR = DATA_DIR / "favicons"
MAX_BYTES = 512 * 1024
TIMEOUT = 6.0
DEADLINE = 12.0                # 单个站点整轮抓取的时间上限，超了不再试后面的候选
KEEP = 240                      # 缓存文件上限，超了按最近使用时间淘汰
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
      " (KHTML, like Gecko) Chrome/124.0 Safari/537.36 FloatIsle/1.0")

_LINK_RE = re.compile(r"<link\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"""([A-Za-z:_-]+)\s*=\s*["']([^"']*)["']""")
_SIZE_RE = re.compile(r"(\d{1,4})\s*[xX]\s*(\d{1,4})")

_inflight: dict[str, list] = {}
_last_prune = 0.0


# ---------------------------------------------------------------- 地址与缓存键
def is_web(url: str) -> bool:
    """是不是 http(s) 地址。"""
    try:
        return urlsplit(str(url or "").strip()).scheme.lower() in ("http", "https")
    except ValueError:
        return False


def site_of(url: str) -> str:
    """把任意网址收敛成 `scheme://host[:port]`；空串或非法返回 ""。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
        if not host or " " in host:
            return ""
        port = parts.port
    except ValueError:
        return ""
    scheme = "http" if parts.scheme.lower() == "http" else "https"
    tail = f":{port}" if port and port not in (80, 443) else ""
    return f"{scheme}://{host}{tail}"


def _digest(raw: str) -> str:
    return hashlib.sha1(str(raw).encode("utf-8", "ignore")).hexdigest()[:20]


def _find(key: str) -> str:
    try:
        hits = sorted(p for p in ICON_DIR.glob(f"{key}.*")
                      if p.is_file() and p.stat().st_size > 0)
    except OSError:
        return ""
    return str(hits[0]) if hits else ""


def cached_site(url: str) -> str:
    """站点图标的本地缓存路径；没有返回 ""。"""
    site = site_of(url)
    return _find(_digest(site)) if site else ""


def cached_image(url: str) -> str:
    """图片 URL 对应的本地缓存路径；没有返回 ""。"""
    raw = str(url or "").strip()
    return _find(_digest(raw)) if raw else ""


# ---------------------------------------------------------------- 落盘
def _sniff(data: bytes) -> str:
    """按文件头判断图片格式，认不出返回 ""（顺手挡掉 HTML 错误页）。"""
    if len(data) < 8:
        return ""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] in (b"\x00\x00\x01\x00", b"\x00\x00\x02\x00"):
        return "ico"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:2] == b"BM":
        return "bmp"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    head = data[:512].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:4096].lower()):
        return "svg"
    return ""


def _is_placeholder(data: bytes) -> bool:
    """图标服务对查不到的域名会回一张灰色圆圈占位图（svg），别当成真图标存下来。"""
    if len(data) > 600:
        return False
    low = data.lower()
    return b"#808080" in low and b"text-anchor" in low


def prune(keep: int = KEEP) -> None:
    """缓存文件太多时按 mtime 淘汰最旧的一批（30 秒内只扫一次）。"""
    global _last_prune
    now = time.time()
    if now - _last_prune < 30:
        return
    _last_prune = now
    try:
        files = [p for p in ICON_DIR.glob("*") if p.is_file()]
    except OSError:
        return
    if len(files) <= keep:
        return
    try:
        files.sort(key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for old in files[: len(files) - keep]:
        try:
            old.unlink()
        except OSError:
            pass


def _save(key: str, data: bytes) -> str:
    ext = _sniff(data)
    if not ext or _is_placeholder(data):
        return ""
    try:
        ICON_DIR.mkdir(parents=True, exist_ok=True)
        for old in ICON_DIR.glob(f"{key}.*"):
            try:
                old.unlink()
            except OSError:
                pass
        path = ICON_DIR / f"{key}.{ext}"
        path.write_bytes(data)
    except OSError:
        return ""
    prune()
    return str(path)


# ---------------------------------------------------------------- 代理与地址判定
_PROXY_PORTS = (7897, 7890, 7891, 10809, 10808, 1080, 2080)
_PROXY_TTL = 15.0               # 代理开关是热切换的：缓存别存太久，否则开了代理还在直连
_proxy_cache: list = []         # [代理串, 读取时刻]


def system_proxy() -> str:
    """读 WinINET 的系统代理；没有就退环境变量，再没有就探本机常见端口。

    结果只缓存 15 秒：用户中途开/关 Clash 是常态，缓存太久会出现「开了代理还直连超时」。
    """
    if _proxy_cache and time.time() - _proxy_cache[1] < _PROXY_TTL:
        return _proxy_cache[0]
    found = ""
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
                enabled = int(winreg.QueryValueEx(key, "ProxyEnable")[0] or 0)
                server = str(winreg.QueryValueEx(key, "ProxyServer")[0] or "")
            if enabled and server:
                if "=" in server:
                    parts = dict(kv.split("=", 1) for kv in server.split(";") if "=" in kv)
                    server = parts.get("https") or parts.get("http") or ""
                if server:
                    found = server if "://" in server else "http://" + server
        except OSError:
            pass
    if not found:
        for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY"):
            found = os.environ.get(name, "")
            if found:
                break
    if not found:
        # 注册表说没开代理也可能只是「没写」，Clash 常把 7897 留着但 ProxyEnable=0
        # 或干脆只开了 TUN；探一下常见端口，通了就用（探不通也就 0.15 秒一次）。
        import socket

        for port in _PROXY_PORTS:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.15):
                    found = f"http://127.0.0.1:{port}"
                    break
            except OSError:
                continue
    _proxy_cache[:] = [found, time.time()]
    return found


def is_local_url(url: str) -> bool:
    """本机 / 内网地址不走代理，免得 Clash 把回环流量也劫走。"""
    import ipaddress

    try:
        host = (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0") or host.endswith(".local"):
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local)


# ---------------------------------------------------------------- 下载
def _client(url: str, timeout: float = TIMEOUT) -> httpx.Client:
    """本机 / 内网地址直连；外网走系统代理（Clash 之类），没有代理就走环境变量。"""
    proxy = None if is_local_url(url) else system_proxy()
    extra = {"proxy": proxy} if proxy else {}
    return httpx.Client(timeout=timeout, follow_redirects=True,
                        headers={"User-Agent": UA}, **extra)


def download(url: str, limit: int = MAX_BYTES, timeout: float = TIMEOUT) -> bytes:
    if not is_web(url):
        return b""
    try:
        with _client(url, timeout=max(1.0, timeout)) as client, \
                client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                return b""
            size = int(resp.headers.get("content-length") or 0)
            if size > limit:
                return b""
            buf = bytearray()
            for chunk in resp.iter_bytes(16384):
                buf.extend(chunk)
                if len(buf) > limit:
                    return b""
            return bytes(buf)
    except Exception:  # noqa: BLE001
        return b""


def _html(url: str, limit: int = 200_000) -> tuple[str, str]:
    """取页面开头那段 HTML（最多 limit 字节），返回 (html, 最终 URL)。"""
    try:
        with _client(url, timeout=5.0) as client, client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                return "", url
            ctype = str(resp.headers.get("content-type") or "").lower()
            if ctype and "html" not in ctype and "xml" not in ctype:
                return "", url
            buf = bytearray()
            for chunk in resp.iter_bytes(16384):
                buf.extend(chunk)
                if len(buf) >= limit:
                    break
            return bytes(buf).decode("utf-8", "ignore"), str(resp.url)
    except Exception:  # noqa: BLE001
        return "", url


def _icon_links(html: str, base: str) -> list[str]:
    """从 <link rel=...icon...> 里挑候选，尺寸大的排前面。

    `rel` 拆词匹配：`mask-icon` 是 Safari 的标签页遮罩图（单色剪影），不能当图标用。
    """
    found: list[tuple[int, str]] = []
    for tag in _LINK_RE.findall(html or ""):
        attrs = {k.lower(): v for k, v in _ATTR_RE.findall(tag)}
        rels = attrs.get("rel", "").lower().split()
        if not any("icon" in r and r != "mask-icon" for r in rels):
            continue
        href = attrs.get("href", "").strip()
        if not href or href.startswith("data:"):
            continue
        score = 10
        if "apple-touch-icon" in rels:
            score = 60
        size = _SIZE_RE.search(attrs.get("sizes", "") or "")
        if size:
            score = max(score, min(58, int(size.group(1)) // 4))
        found.append((score, urljoin(base, href)))
    found.sort(key=lambda x: -x[0])
    return [u for _s, u in found]


# ---------------------------------------------------------------- 对外入口
def fetch_site(url: str, force: bool = False) -> str:
    """同步抓一个站点的图标，返回本地缓存路径；失败返回 ""。后台线程调用。"""
    site = site_of(url)
    if not site:
        return ""
    key = _digest(site)
    if not force:
        hit = _find(key)
        if hit:
            return hit
    host = urlsplit(site).hostname or ""
    started = time.monotonic()
    # 直连站点的 favicon.ico 放第一位：快、不用先下 HTML；连不上再换快照服务
    # （不少站点被墙/限速，直连会一路超时到把预算烧完，所以快照紧跟着排）。
    candidates: list[str] = [site + "/favicon.ico"]
    if host:
        candidates.append(f"https://favicon.im/{host}")
        candidates.append(f"https://icons.duckduckgo.com/ip3/{host}.ico")
    seen: set[str] = set()
    for url_c in candidates:
        if url_c in seen:
            continue
        seen.add(url_c)
        left = DEADLINE - (time.monotonic() - started)
        if left <= 0.5:
            break                       # 站点连不上时别把线程挂太久
        data = download(url_c, timeout=min(TIMEOUT, left))
        path = _save(key, data) if data else ""
        if path:
            return path
    # 还没拿到才去解析页面里的 <link rel=icon>（高分辨率 PNG / SVG 大多在这里）
    left = DEADLINE - (time.monotonic() - started)
    if left > 1.0:
        html, final = _html(site)
        for url_c in _icon_links(html, final or site)[:3]:
            left = DEADLINE - (time.monotonic() - started)
            if left <= 0.5:
                break
            path = _save(key, download(url_c, timeout=min(TIMEOUT, left)))
            if path:
                return path
    return ""


def fetch_image(url: str, force: bool = False) -> str:
    """把一个图片 URL 抓到缓存，返回本地路径；失败返回 ""。后台线程调用。"""
    raw = str(url or "").strip()
    if not is_web(raw):
        return ""
    key = _digest(raw)
    if not force:
        hit = _find(key)
        if hit:
            return hit
    return _save(key, download(raw))


def fetch_site_async(url: str, callback, force: bool = False) -> None:
    """后台取站点图标，回主线程 `callback(本地路径或 "")`；同站点并发只发一次。"""
    from ..core.bg import run_bg

    site = site_of(url)
    if not site:
        callback("")
        return
    if not force:
        hit = cached_site(site)
        if hit:
            callback(hit)
            return
    _fan_out("site:" + site, callback, lambda: run_bg(fetch_site, site, force,
                                                     on_done=lambda p: _settle("site:" + site, p)))


def fetch_image_async(url: str, callback, force: bool = False) -> None:
    """后台取一张网络图片，回主线程 `callback(本地路径或 "")`。"""
    from ..core.bg import run_bg

    raw = str(url or "").strip()
    if not is_web(raw):
        callback("")
        return
    if not force:
        hit = cached_image(raw)
        if hit:
            callback(hit)
            return
    _fan_out("img:" + raw, callback, lambda: run_bg(fetch_image, raw, force,
                                                   on_done=lambda p: _settle("img:" + raw, p)))


def _fan_out(key: str, callback, start) -> None:
    waiters = _inflight.setdefault(key, [])
    waiters.append(callback)
    if len(waiters) > 1:
        return                      # 已经有人在抓，等它回来一起发
    start()


def _settle(key: str, path: str) -> None:
    for cb in _inflight.pop(key, []):
        try:
            cb(path)
        except RuntimeError:
            pass                    # 控件已经随页面重建销毁
