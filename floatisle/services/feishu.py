# -*- coding: utf-8 -*-
"""飞书消息提醒：不解密本地库、不依赖飞书客户端，直接走开放平台 API 拿消息。

为什么不用长连接 / 事件订阅：那些只能收到「发给机器人」的消息，个人会话根本进不来。
这里用的是**用户身份**（user_access_token）的搜索接口：

    每 interval_s 秒：POST im/v1/messages/search   空 query + 时间窗 [水位, now]
      → 翻页到 has_more=false，按 message_id 去重
      → 只对新消息 GET im/v1/messages/:id 取完整正文
      → 交给 NotifyService._emit()，与 QQ / 微信 / 邮件走同一条展示链

群名与发送人不需要通讯录权限：search 返回的 display_info 第一行是会话名、第二行是
「发送人: 内容」，直接解析即可（单聊时第一行就是对方的名字）。

授权：飞书不能只给 app_secret 就代表某个人，必须由本人点一次授权页换取
user_access_token（2 小时）+ refresh_token（30 天、一次性）。授权一次之后靠
refresh 续期，令牌存 data/feishu_token.json。授权满 365 天需重新授权。

配额：search 100 次/分钟；单轮翻页数按检查间隔动态封顶，另有 80 次/分钟的
滚动窗口硬闸（进程内自限），im/v1/messages/:id 1000 次/分钟。

水位：一轮没翻完（truncated）时 _since 停在原处，下一轮同窗口续拉——
推到「现在」会把没取到的那几页消息永远留在窗外；重复靠 message_id 去重。
"""
from __future__ import annotations

import http.server
import json
import os
import secrets
import threading
import time
import urllib.parse
import webbrowser
from collections import deque
from datetime import datetime, timedelta, timezone

import httpx
from PySide6 import QtCore

from floatisle.core import crash
from floatisle.core.bg import run_bg
from floatisle.core.config import DATA_DIR, cfg

API = "https://open.feishu.cn/open-apis"
AUTH_PAGE = "https://accounts.feishu.cn/open-apis/authen/v1/authorize"
TOKEN_URL = "https://open.feishu.cn/open-apis/authen/v2/oauth/token"

TOKEN_FILE = DATA_DIR / "feishu_token.json"

SCENES = [
    "offline_access",                    # 换 refresh_token 的前提
    "search:message",                    # 搜索消息（主通道）
    "im:message:readonly",               # 读消息内容
    "im:message.p2p_msg:get_as_user",    # 以本人身份读单聊
    "im:message.group_msg:get_as_user",  # 以本人身份读群聊
    "contact:user.base:readonly",        # 取自己的 open_id，用来跳过自己发的消息
]

# 日历条（docs/feishu-calendar/README.md）的只读 scope。**只在 feishu.calendar.enabled
# 时追加进授权 URL**：scope 串没在开放平台控制台加过会导致整张授权页报错，
# 不能让开日历之前的老授权链路背这个锅。名字以控制台「权限管理」页为准——
# 授权失败或拉日历 403 时先来这里核对串。
CALENDAR_SCENES = ("calendar:calendar:readonly",)

POLL_DEFAULT_S = 20
SEEN_MAX = 600          # 去重窗口：记住最近多少条 message_id
PAGE_MAX = 10           # 单次最多翻几页搜索结果（30 条/页）
WINDOW_MAX_S = 7200     # 单次最多回看多久；机器睡了一夜醒来也不会一次拉几百条
BODY_MAX = 400          # 与 NotifyService._emit 的截断保持一致

# search 接口配额 100 次/分钟（见模块 docstring）。翻页数必须跟检查间隔联动：
# 5 秒一轮 × 10 页 = 120 次/分钟会超限（实测遇到 9499），按预算动态封顶。
SEARCH_QUOTA_PER_MIN = 100
QUOTA_HEADROOM = 0.8    # 留 20% 余量给可能共用同一应用的其它请求
SEARCH_LIMIT_PER_MIN = int(SEARCH_QUOTA_PER_MIN * QUOTA_HEADROOM)   # 80 次/分钟硬闸
API_MIN_GAP_S = 0.25    # 同一应用连续请求的最小间隔（4 次/秒），压住突发尖峰
BACKOFF_START_S = 180.0  # 真被限流后的首次退避（实测冷却约 2 分钟）
BACKOFF_MAX_S = 1800.0   # 退避上限（30 分钟）

STATE_OK = "ok"
STATE_OFF = "off"
STATE_NEED_AUTH = "need_auth"
STATE_ERROR = "error"
STATE_WAIT = "wait"     # 限流退避中：不弹气泡，状态行说明还要等多久


def _pages_for_interval(interval_s) -> int:
    """一轮最多翻几页，把 search 调用压在配额内（留 headroom）。

    间隔越短，单轮允许的页数越少：5 s → 6 页（72 次/分钟），20 s 及以上 → 10 页
    （满 PAGE_MAX，最多 30 次/分钟）。下限 1 页，避免间隔极小时算出 0 却永远不查。
    """
    try:
        interval = float(interval_s)
    except (TypeError, ValueError):
        interval = float(POLL_DEFAULT_S)
    budget = int(SEARCH_QUOTA_PER_MIN * QUOTA_HEADROOM * max(interval, 1.0) / 60.0)
    return max(1, min(PAGE_MAX, budget))


def _is_rate_limited(exc: Exception) -> bool:
    """飞书限流：9499 / 99991400 / "too many request" / 频率限制。"""
    text = str(exc).lower()
    return ("9499" in text or "99991400" in text
            or "too many request" in text or "频率" in text)


def _text_of(msg_type: str, raw: str) -> str:
    """把 body.content 的 JSON 还原成能读的一段文字。"""
    try:
        d = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return str(raw or "")[:BODY_MAX]
    if not isinstance(d, dict):
        return str(raw or "")[:BODY_MAX]

    t = (msg_type or "").lower()

    if t == "text":
        return str(d.get("text") or "")

    if t in ("post", "rich_text"):
        # {"title": "...", "content": [[{"tag":"text","text":"a"}, …], …]}
        bits = [str(d.get("title") or "")]
        for line in d.get("content") or []:
            if not isinstance(line, list):
                continue
            seg = []
            for node in line:
                if not isinstance(node, dict):
                    continue
                if node.get("tag") in ("text", "a", "at", "code_block"):
                    seg.append(str(node.get("text") or ""))
                elif node.get("tag") == "img":
                    seg.append("[图片]")
                elif node.get("tag") == "emotion":
                    seg.append("[表情]")
            if seg:
                bits.append("".join(seg))
        return "\n".join(x for x in bits if x.strip())

    if t == "image":
        return "[图片]"
    if t in ("file", "audio", "media"):
        name = str(d.get("file_name") or "").strip()
        return f"[文件] {name}" if name else "[文件]"
    if t == "sticker":
        return "[表情]"
    if t in ("interactive", "card"):
        # 卡片消息没有纯文本形态，把标题捞出来就够了
        head = str(d.get("header") or "")
        if isinstance(d.get("header"), dict):
            title = (d.get("header") or {}).get("title") or {}
            head = str((title or {}).get("content") or "")
        return head or "[卡片消息]"
    if t == "share_chat":
        return "[群名片]"
    if t == "share_user":
        return "[个人名片]"
    if t == "merge_forward":
        return "[合并转发]"
    if t == "location":
        return f"[位置] {d.get('name') or ''}".strip()

    # 认不出的类型：把能读的字段拼一拼，别整段 JSON 倒给用户
    for key in ("text", "content", "title", "file_name"):
        v = d.get(key)
        if isinstance(v, str) and v.strip():
            return v
    return f"[{t or '消息'}]"


def _parse_display(info: str) -> tuple[str, str]:
    """display_info → (会话名, '发送人: 摘要')。

    群聊是「群名\\n发送人: 内容」，单聊是「发送人\\n发送人: 内容」；命中关键词的片段
    会被 <h></h> 包起来，解析前先摘掉。
    """
    text = (info or "").replace("<h>", "").replace("</h>", "")
    lines = [x for x in text.split("\n") if x.strip()]
    if len(lines) >= 2:
        return lines[0].strip(), lines[1].strip()
    return "", (lines[0].strip() if lines else "")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _ts(v) -> float:
    """把飞书的时间字段换成 epoch 秒。

    两种格式都见过，必须都认：
      - search 接口的 meta_data.create_time 是 ISO8601 字符串（'2026-12-02T08:06:39Z'）
      - im/v1/messages 列表里的是毫秒时间戳字符串（'1796176495666'）
    """
    if isinstance(v, (int, float)):
        n = float(v)
    else:
        s = str(v or "").strip()
        if not s:
            return time.time()
        if s[0].isdigit() and s.isdigit():
            n = float(s)
        else:
            # ISO8601：把结尾的 Z 换成 +00:00，兼容 Python 3.10 及以前的 fromisoformat
            try:
                return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
            except ValueError:
                return time.time()
    # 13 位是毫秒，10 位是秒；2026 年的秒级时间戳在 1.7e9 量级
    return n / 1000.0 if n > 1e11 else n


class _Callback(http.server.BaseHTTPRequestHandler):
    """承接授权页回跳，把 code 塞进 server.holder。只监听 127.0.0.1。"""

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 的接口
        q = urllib.parse.urlparse(self.path)
        if q.path != "/callback":
            self.send_error(404)
            return
        params = urllib.parse.parse_qs(q.query)
        code = (params.get("code") or [""])[0]
        err = (params.get("error") or [""])[0]
        self.server.holder["code"] = code          # type: ignore[attr-defined]
        self.server.holder["error"] = err          # type: ignore[attr-defined]
        self.server.found.set()                    # type: ignore[attr-defined]
        ok = bool(code) and not err
        body = (
            "<!doctype html><meta charset='utf-8'>"
            "<body style=\"font-family:'Microsoft YaHei UI',sans-serif;padding:56px;text-align:center\">"
            f"<h2>{'授权完成' if ok else '授权未完成'}</h2>"
            f"<p style='color:#666'>{'可以关掉这个页面，回到浮屿。' if ok else (err or '没有拿到授权码')}</p>"
            "</body>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class FeishuService(QtCore.QObject):
    """飞书消息源。只做「拉取 + 解析」，展示完全交给 NotifyService。"""

    state_changed = QtCore.Signal(str, str)   # (state, 给人看的一句话)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.state = STATE_OFF
        self.note = ""
        self._token = ""
        self._refresh = ""
        self._expires_at = 0.0
        self._open_id = ""
        self._since = 0.0
        self._seen: dict[str, None] = {}          # 有序去重窗口（dict 保插入序）
        self._busy = False
        self._running = False
        self._lock = threading.Lock()
        self._authing = False
        self._server: http.server.HTTPServer | None = None
        self._client: httpx.Client | None = None
        self._http_lock = threading.Lock()
        self._backoff_s = 0.0                   # 限流退避：0 = 正常
        self._retry_at = 0.0                    # monotonic；退避期间 _tick 直接跳过
        self._last_warn_at = -1e9               # 同类错误日志节流（60s 一条）
        self._search_times: deque[float] = deque()   # 滚动 60s 内已发出的 search 时间戳
        self._next_call_at = 0.0                # 下一次允许请求的 monotonic 时刻（突发限速）
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(POLL_DEFAULT_S * 1000)
        self._timer.timeout.connect(self._tick)
        self._load_token()

    # ---------------------------------------------------------------- 生命周期
    def _interval_s(self) -> float:
        """当前检查间隔（秒），下限 5；设置页改完会走 rearm 重排定时器。"""
        try:
            return max(5.0, float(cfg.get("feishu.interval_s") or POLL_DEFAULT_S))
        except (TypeError, ValueError):
            return float(POLL_DEFAULT_S)

    def _take_search_slot(self, now: float) -> bool:
        """滚动 60 秒硬闸：本进程最多发 SEARCH_LIMIT_PER_MIN 次 search。

        翻页预算按间隔算已经够用，这层兜住「短间隔 + 消息特别多」的尖峰：
        配额用满就停止本轮翻页（记 truncated），绝不越过飞书限额。
        """
        while self._search_times and now - self._search_times[0] >= 60.0:
            self._search_times.popleft()
        if len(self._search_times) >= SEARCH_LIMIT_PER_MIN:
            return False
        self._search_times.append(now)
        return True

    def _pace(self):
        """所有请求之间至少留 API_MIN_GAP_S，避免一串翻页/取正文被网关当成突发。

        在后台线程里 sleep，不影响界面；单轮最多几十个请求，额外延迟可接受。
        """
        now = time.monotonic()
        wait = self._next_call_at - now
        if wait > 0:
            time.sleep(wait)
            now += wait
        self._next_call_at = now + API_MIN_GAP_S

    def start(self):
        self._running = True
        self._backoff_s = 0.0
        self._retry_at = 0.0
        if not cfg.get("feishu.enabled"):
            self._set_state(STATE_OFF, "未启用")
            return
        if not self._app_id() or not self._secret():
            self._set_state(STATE_NEED_AUTH, "还没填 App ID / App Secret")
            return
        if not self._token and not self._refresh:
            self._set_state(STATE_NEED_AUTH, "还没授权，去设置页点「去授权」")
            return
        self._timer.setInterval(int(self._interval_s() * 1000))
        self._since = time.time() - 30        # 首次只回看半分钟，不把历史全弹一遍
        self._timer.start()
        self._set_state(STATE_OK, "已连接")
        self._tick()

    def stop(self):
        self._running = False
        self._timer.stop()
        self._stop_server()
        c, self._client = self._client, None
        if c is not None:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass

    def _http(self) -> httpx.Client:
        """共享长连接客户端（G6 T2：原先四处每请求新建，SSL 证书每次重载 ~0.16s）。

        httpx.Client 跨线程共享请求是安全的（轮询 / 授权线程并发复用）；个别调用点
        用 per-request timeout 覆盖默认 20s。stop() 关闭，之后再调惰性重建。
        """
        if self._client is None:
            with self._http_lock:
                if self._client is None:
                    self._client = httpx.Client(timeout=20.0, follow_redirects=True)
        return self._client

    def rearm(self):
        """设置改过之后重新起定时器（间隔 / 开关 / 凭据都可能变了）。"""
        was = self._running
        self._timer.stop()
        self._running = False
        self._seen.clear()
        if was:
            self.start()

    # ---------------------------------------------------------------- 授权
    def _app_id(self) -> str:
        return str(cfg.get("feishu.app_id") or "").strip()

    def _secret(self) -> str:
        return str(cfg.get("feishu.app_secret") or "").strip()

    def _redirect(self) -> str:
        port = int(cfg.get("feishu.redirect_port") or 8917)
        return f"http://127.0.0.1:{port}/callback"

    def _load_token(self):
        try:
            d = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        if not isinstance(d, dict):
            return
        self._token = str(d.get("access_token") or "")
        self._refresh = str(d.get("refresh_token") or "")
        try:
            self._expires_at = float(d.get("expires_at") or 0)
        except (TypeError, ValueError):
            self._expires_at = 0.0

    def _save_token(self, d: dict):
        try:
            TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
            # .tmp 中转 + 原子换名，和 notify / clipboard 等落盘同一范式：断电不留半截文件
            tmp = TOKEN_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, TOKEN_FILE)
        except OSError as e:
            crash.warn(f"飞书令牌保存失败：{e}")

    def authorize(self):
        """打开浏览器走 OAuth。阻塞在后台线程里，结果通过 state_changed 回到界面。"""
        if self._authing:
            return
        if not self._app_id() or not self._secret():
            self._set_state(STATE_NEED_AUTH, "先填 App ID 和 App Secret")
            return
        self._authing = True
        self._set_state(STATE_NEED_AUTH, "正在等待浏览器授权 …")
        run_bg(self._do_authorize, on_done=self._on_authorized,
               on_error=lambda e: self._auth_failed(str(e)))

    def _do_authorize(self) -> dict:
        port = int(cfg.get("feishu.redirect_port") or 8917)
        state = secrets.token_urlsafe(12)
        srv = http.server.HTTPServer(("127.0.0.1", port), _Callback)
        srv.holder = {"code": "", "error": ""}     # type: ignore[attr-defined]
        srv.found = threading.Event()              # type: ignore[attr-defined]
        self._server = srv
        threading.Thread(target=srv.serve_forever, daemon=True, name="floatisle-feishu-auth").start()
        try:
            url = (
                f"{AUTH_PAGE}?client_id={urllib.parse.quote(self._app_id())}"
                f"&redirect_uri={urllib.parse.quote(self._redirect(), safe='')}"
                f"&scope={urllib.parse.quote(' '.join(self._scopes()), safe='')}"
                f"&state={state}"
            )
            webbrowser.open(url)
            if not srv.found.wait(300):            # type: ignore[attr-defined]
                raise TimeoutError("等了 5 分钟没收到授权回调，可能是浏览器没打开或回调地址没登记")
            holder = srv.holder                       # type: ignore[attr-defined]
            if holder.get("error"):
                raise RuntimeError(f"授权页返回错误：{holder['error']}")
            code = str(holder.get("code") or "")
            if not code:
                raise RuntimeError("授权页没有带回 code")
        finally:
            self._stop_server()

        c = self._http()
        r = c.post(TOKEN_URL, json={
            "grant_type": "authorization_code",
            "client_id": self._app_id(),
            "client_secret": self._secret(),
            "code": code,
            "redirect_uri": self._redirect(),
        })
        d = r.json()
        if not d.get("access_token"):
            raise RuntimeError(d.get("error_description") or d.get("msg") or str(d)[:300])
        return d

    def _stop_server(self):
        srv = self._server
        self._server = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:  # noqa: BLE001
                pass

    def _on_authorized(self, d: dict):
        self._authing = False
        self._adopt(d)
        self._set_state(STATE_OK, "授权完成，开始接收")
        self.rearm()

    def _auth_failed(self, text: str):
        self._authing = False
        crash.warn(f"飞书授权失败：{text}")
        self._set_state(STATE_NEED_AUTH, text[:120])

    def _adopt(self, d: dict):
        """把 token 响应收进内存并落盘。expires_in 是秒，这里换成绝对时间。"""
        with self._lock:
            self._token = str(d.get("access_token") or "")
            self._refresh = str(d.get("refresh_token") or self._refresh)
            try:
                ttl = float(d.get("expires_in") or 7200)
            except (TypeError, ValueError):
                ttl = 7200.0
            self._expires_at = time.time() + ttl - 60      # 提前一分钟换，别卡在边界
            payload = dict(d)
            payload["expires_at"] = self._expires_at
            self._save_token(payload)

    def _scopes(self) -> list:
        """授权页要的 scope 集合：基础消息 scope + 开了日历才追加日历 scope。"""
        scopes = list(SCENES)
        try:
            want_cal = bool((cfg.get("feishu.calendar") or {}).get("enabled"))
        except Exception:  # noqa: BLE001
            want_cal = False
        if want_cal:
            scopes += list(CALENDAR_SCENES)
        return scopes

    def has_token(self) -> bool:
        """手上有没有任何令牌（access 或 refresh）。日历条用它判断要不要等授权。"""
        return bool(self._token or self._refresh)

    def ensure_token(self) -> str:
        """返回可用的 access_token；快过期就先用 refresh_token 续。"""
        with self._lock:
            if self._token and time.time() < self._expires_at:
                return self._token
            rt = self._refresh
        if not rt:
            raise PermissionError("没有 refresh_token，需要重新授权")
        c = self._http()
        r = c.post(TOKEN_URL, json={
            "grant_type": "refresh_token",
            "client_id": self._app_id(),
            "client_secret": self._secret(),
            "refresh_token": rt,
        })
        d = r.json()
        if not d.get("access_token"):
            # refresh_token 是一次性的：这次失败往往意味着它已经被用过或过期
            raise PermissionError(d.get("error_description") or d.get("msg") or "续期失败")
        self._adopt(d)
        return self._token

    # ---------------------------------------------------------------- 轮询
    def _tick(self):
        if not self._running or self._busy:
            return
        if not cfg.get("feishu.enabled"):
            self._timer.stop()
            self._set_state(STATE_OFF, "未启用")
            return
        if time.monotonic() < self._retry_at:
            return                      # 限流退避中：定时器空转，别再发请求
        self._busy = True
        run_bg(self._poll, on_done=self._on_poll, on_error=self._on_poll_error)

    def _poll(self) -> dict:
        token = self.ensure_token()
        h = {"Authorization": f"Bearer {token}"}
        now = time.time()
        start = self._since or (now - 30)
        if now - start > WINDOW_MAX_S:
            # 机器休眠 / 用户关了很久：别把积压全倒出来，回看一段就够
            start = now - WINDOW_MAX_S
        found: list[dict] = []
        page_token = ""
        pages = 0
        truncated = False
        c = self._http()
        max_pages = _pages_for_interval(self._interval_s())
        while pages < max_pages:
            if not self._take_search_slot(time.monotonic()):
                truncated = True       # 分钟配额用满：本轮到此为止，下一轮再续
                break
            pages += 1
            params = {"page_size": 30}
            if page_token:
                params["page_token"] = page_token
            self._pace()
            r = c.post(
                f"{API}/im/v1/messages/search",
                params=params,
                headers={**h, "Content-Type": "application/json; charset=utf-8"},
                json={"query": "", "filter": {"time_range": {
                    "start_time": _iso(start), "end_time": _iso(now)}}},
                timeout=25.0,
            )
            d = r.json()
            if d.get("code") != 0:
                raise RuntimeError(f"search 失败 {d.get('code')}: {d.get('msg')}")
            data = d.get("data") or {}
            found.extend(data.get("items") or [])
            page_token = str(data.get("page_token") or "")
            if not data.get("has_more") or not page_token:
                break
        else:
            truncated = True       # while 正常走完 = 还有下一页没取

        # 新消息才去取正文：一次几百条全拉正文会把配额和延迟都吃掉
        fresh = [x for x in found if self._is_new(x)]
        bodies: dict[str, str] = {}
        for it in fresh[:40]:
            mid = str(((it.get("meta_data") or {}).get("message_id")) or "")
            if not mid:
                continue
            try:
                self._pace()
                rb = c.get(f"{API}/im/v1/messages/{urllib.parse.quote(mid, safe='')}",
                           headers=h, params={"user_id_type": "open_id"}, timeout=25.0)
                db = rb.json()
                if db.get("code") == 0:
                    body = (db.get("data") or {}).get("items") or []
                    if body:
                        b = body[0].get("body") or {}
                        bodies[mid] = _text_of(str(body[0].get("msg_type") or ""),
                                               str(b.get("content") or ""))
            except Exception:  # noqa: BLE001
                continue

        me = ""
        if not self._open_id:
            # open_id 不会变：拿到一次就缓存，别每轮都占一次请求配额
            try:
                self._pace()
                r = self._http().get(f"{API}/authen/v1/user_info", headers=h, timeout=10.0)
                d = r.json()
                if d.get("code") == 0:
                    me = str((d.get("data") or {}).get("open_id") or "")
            except Exception:  # noqa: BLE001
                pass

        return {"items": fresh, "bodies": bodies, "until": now, "me": me,
                "truncated": truncated}

    def _is_new(self, it: dict) -> bool:
        mid = str(((it.get("meta_data") or {}).get("message_id")) or "")
        if not mid:
            return False
        if mid in self._seen:
            return False
        self._seen[mid] = None
        while len(self._seen) > SEEN_MAX:
            self._seen.pop(next(iter(self._seen)))
        return True

    def _on_poll(self, res: dict):
        self._busy = False
        if not self._running:
            return
        # 成功一轮 = 限流已过去，退避复位
        self._backoff_s = 0.0
        self._retry_at = 0.0
        if res.get("me"):
            self._open_id = str(res["me"])
        if res.get("truncated"):
            self._warn("飞书：本轮达到翻页/分钟配额上限，下轮从未取到处续拉；间隔调大可少触发")
            # 水位停在原处：没翻完就把 _since 推到 now，没取到的那几页消息会落在
            # 窗口外永远丢掉。保持不动，下一轮同窗口续拉，message_id 去重兜住重复。
        else:
            self._since = float(res.get("until") or time.time()) - 5   # 留 5 秒重叠，靠 message_id 去重
        items = res.get("items") or []
        bodies = res.get("bodies") or {}
        skip_self = bool(cfg.get("feishu.skip_self", True))
        mute = {str(x).strip() for x in (cfg.get("feishu.mute_chats") or []) if str(x).strip()}

        got = 0
        for it in items:
            m = it.get("meta_data") or {}
            mid = str(m.get("message_id") or "")
            if not mid:
                continue
            sender_id = str(m.get("from_id") or "")
            if skip_self and self._open_id and sender_id == self._open_id:
                continue
            chat_name, line = _parse_display(str(it.get("display_info") or ""))
            chat_id = str(m.get("chat_id") or "")
            if chat_id in mute or chat_name in mute:
                continue
            sender = line.split(":", 1)[0].strip() if ":" in line else ""
            body = bodies.get(mid) or ""
            if not body:
                # 取不到正文时用 display_info 里的摘要顶上，至少让用户知道有事
                body = line.split(":", 1)[1].strip() if ":" in line else line
            elif body.startswith("[") and body.endswith("]") and ":" in line:
                # 卡片 / 图片这类取不到纯文本的，display_info 往往有更好的摘要
                # （「授权操作通知 授权应用：浮屿 …」比「[卡片消息]」有用得多）
                alt = line.split(":", 1)[1].strip()
                if alt and len(alt) > len(body):
                    body = alt
            try:
                self.ctx.notify._emit({
                    "kind": "feishu",
                    # name 是「分类名」，和 QQ / 微信 / 邮件 一致，消息页最左列画的就是它。
                    # 群名单独放 chat_name，别塞进 name —— 否则最左列会显示成某个群的名称。
                    "name": "飞书",
                    "source": "feishu",
                    "time": _ts(m.get("create_time")),
                    "sender": sender,
                    "body": body[:BODY_MAX],
                    "chat": chat_id,
                    "chat_name": chat_name,
                    "message_id": mid,
                    "p2p": bool(m.get("is_p2p_chat")),
                })
                got += 1
            except Exception as e:  # noqa: BLE001
                crash.warn(f"飞书消息投递失败：{e}")
        self._set_state(STATE_OK, f"已连接 · 本次 {got} 条" if got else "已连接")

    def _on_poll_error(self, e: Exception):
        self._busy = False
        if isinstance(e, PermissionError):
            self._token = ""
            self._set_state(STATE_NEED_AUTH, f"{e}，去设置页重新授权")
            return
        if _is_rate_limited(e):
            # 指数退避：180 → 360 → … 上限 1800 秒（30 分钟）；成功一轮即复位。
            # 退避期间 _tick 空转，不再打接口，也不会每轮弹一条错误气泡。
            prev = self._backoff_s
            self._backoff_s = (BACKOFF_START_S if prev <= 0
                               else min(prev * 2, BACKOFF_MAX_S))
            self._retry_at = time.monotonic() + self._backoff_s
            self._set_state(STATE_WAIT, f"飞书限流，{int(self._backoff_s)} 秒后重试")
            self._warn(f"飞书轮询被限流（9499）：退避 {int(self._backoff_s)} 秒")
            return
        self._backoff_s = 0.0
        self._retry_at = 0.0
        self._warn(f"飞书轮询失败：{e}")
        self._set_state(STATE_ERROR, str(e)[:120])
        # 出错了别把水位推走，下一轮从同一位置重试

    def _warn(self, text: str):
        """同类错误日志节流：60 秒最多一条，避免短间隔轮询把崩溃日志刷爆。"""
        now = time.monotonic()
        if now - self._last_warn_at < 60.0:
            return
        self._last_warn_at = now
        crash.warn(text)

    # ---------------------------------------------------------------- 状态
    def _set_state(self, state: str, note: str):
        if state == self.state and note == self.note:
            return          # 同一状态不重复发，界面气泡不会每轮重弹
        self.state = state
        self.note = note
        self.state_changed.emit(state, note)

    def status_text(self) -> str:
        return self.note or "未启用"

    def summary(self) -> str:
        """设置页用的一句人话。"""
        if not cfg.get("feishu.enabled"):
            return "未启用"
        if self.state in (STATE_ERROR, STATE_WAIT) and self.note:
            return self.note
        if not self._token:
            return "需要授权"
        return f"已连接 · 每 {int(self._interval_s())} 秒检查一次"
