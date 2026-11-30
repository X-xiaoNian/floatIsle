# -*- coding: utf-8 -*-
"""不打开邮件客户端也能收到新邮件提醒：直接用 IMAP 查收件箱。

- 账户来源：config.json 的 mail.imap（列表），或设置页填的 mail.host/port/user/password 单账户；
  列表为空时首次运行会尝试从 Thunderbird 的 prefs.js 导入服务器与用户名（Thunderbird 不保存可读密码）；
- 每个账户需要填授权码 / 应用专用密码（password）后才会检查；
- 只取新邮件的发件人与标题（BODY.PEEK，不会把邮件标成已读），不取正文；
- 已读到的 UID 记在 data/mail_seen.json（含 UIDVALIDITY），重启不会重复提醒；
- Thunderbird 正在运行且账户来自 Thunderbird 时不发提醒（交给它自己弹），避免重复。
"""
from __future__ import annotations

import email
import email.header
import imaplib
import json
import os
import re
import time
import traceback

import psutil
from PySide6 import QtCore

from ..core.bg import run_bg, ui
from ..core.config import DATA_DIR, cfg
from .notify import thunderbird_profile

SEEN_PATH = DATA_DIR / "mail_seen.json"
MAX_NEW = 20          # 一轮最多提醒几条，避免首次接入时刷屏

_ = (time, traceback)


def thunderbird_accounts() -> list[dict]:
    prof = thunderbird_profile()
    if not prof:
        return []
    try:
        text = (prof / "prefs.js").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    servers: dict[str, dict] = {}
    for m in re.finditer(r'user_pref\("mail\.server\.(server\d+)\.(hostname|port|type|userName)",\s*"?([^")]*)"?\);', text):
        servers.setdefault(m.group(1), {})[m.group(2)] = m.group(3)
    out = []
    for s in servers.values():
        if s.get("type") == "imap" and s.get("hostname") and s.get("userName"):
            out.append({"host": s["hostname"], "port": int(s.get("port") or 993), "user": s["userName"],
                        "password": "", "enabled": True, "from_tb": True})
    return out


def thunderbird_running() -> bool:
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() == "thunderbird.exe":
            return True
    return False


def _decode(raw) -> str:
    """RFC 2047 编码的头部（=?UTF-8?B?…?=）解成可读文本。"""
    try:
        parts = email.header.decode_header(raw or "")
        out = []
        for text, enc in parts:
            if isinstance(text, bytes):
                out.append(text.decode(enc or "utf-8", "replace"))
            else:
                out.append(text)
        return re.sub(r"\s+", " ", "".join(out)).strip()
    except Exception:  # noqa: BLE001
        return ""


_BLOCK_TAGS = re.compile(r"</?(?:p|div|br|tr|li|h[1-6]|table|blockquote)\b[^>]*>", re.I)
_ANY_TAG = re.compile(r"<[^>]+>")
_STYLE_JUNK = re.compile(r"<(?:style|script|head)\b.*?</(?:style|script|head)>", re.I | re.S)


def _html_to_text(s: str) -> str:
    """粗粒度 HTML → 文本：够看就行，不追求还原排版。"""
    s = _STYLE_JUNK.sub(" ", s or "")
    s = _BLOCK_TAGS.sub("\n", s)
    s = _ANY_TAG.sub("", s)
    s = (s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
          .replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'"))
    s = re.sub(r"[ \t\u00a0]+", " ", s)
    s = re.sub(r"\n\s*\n\s*\n+", "\n\n", s)
    return s.strip()


def _plain_text(msg) -> str:
    """从 Message 里取最适合阅读的一段文本：优先 text/plain，退而 text/html。"""
    plain = ""
    html = ""
    try:
        for part in msg.walk():
            ctype = part.get_content_type()
            if part.get_content_maintype() == "multipart":
                continue
            if part.get("Content-Disposition", "").startswith("attachment"):
                continue
            if ctype not in ("text/plain", "text/html"):
                continue
            raw = part.get_payload(decode=True) or b""
            charset = part.get_content_charset() or "utf-8"
            try:
                text = raw.decode(charset, "replace")
            except LookupError:
                text = raw.decode("utf-8", "replace")
            if ctype == "text/plain" and not plain:
                plain = text
            elif ctype == "text/html" and not html:
                html = text
    except Exception:  # noqa: BLE001
        pass
    if not plain and not html:
        # 单段邮件没走 walk 分支，直接取 payload
        try:
            raw = msg.get_payload(decode=True) or b""
            text = raw.decode(msg.get_content_charset() or "utf-8", "replace")
            plain = text if msg.get_content_type() != "text/html" else ""
            html = text if msg.get_content_type() == "text/html" else ""
        except Exception:  # noqa: BLE001
            pass
    body = plain.strip() or _html_to_text(html)
    return re.sub(r"\n{3,}", "\n\n", body).strip()


class MailCheckService(QtCore.QObject):
    new_mail = QtCore.Signal(dict)        # {user, count, sender, subject, time}

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)
        self._seen: dict[str, dict] = {}
        self._busy = False
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.check)
        self._load_seen()

    # ---------- 已读水位 ----------
    def _load_seen(self):
        try:
            d = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                self._seen = {k: v for k, v in d.items() if isinstance(v, dict)}
        except Exception:  # noqa: BLE001
            pass

    def _save_seen(self):
        try:
            tmp = SEEN_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._seen, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, SEEN_PATH)
        except Exception:  # noqa: BLE001
            pass

    # ---------- 生命周期 ----------
    def start(self):
        if not cfg.get("mail.imap"):
            accts = thunderbird_accounts()
            if accts:
                cfg.set("mail.imap", accts)
        sec = max(30, int(cfg.get("mail.interval_s") or 120))
        self._timer.start(sec * 1000)
        QtCore.QTimer.singleShot(8000, self.check)

    def stop(self):
        self._timer.stop()

    def _accounts(self) -> list[dict]:
        out = [a for a in (cfg.get("mail.imap") or [])
               if isinstance(a, dict) and a.get("enabled", True) and a.get("password")]
        if not out:
            # 设置页填的单账户（没有走 Thunderbird 导入时的常用路径）
            host = str(cfg.get("mail.host") or "").strip()
            user = str(cfg.get("mail.user") or "").strip()
            pwd = str(cfg.get("mail.password") or "").strip()
            if host and user and pwd and cfg.get("mail.enabled", True):
                out.append({"host": host, "port": int(cfg.get("mail.port") or 993),
                            "user": user, "password": pwd, "enabled": True})
        return out

    def account_summary(self) -> str:
        """给设置页显示一行状态。"""
        if not self._accounts():
            return "未配置"
        return "、".join(a["user"] for a in self._accounts())

    def check(self):
        accts = self._accounts()
        if self._busy or not accts:
            return
        self._busy = True
        run_bg(self._check_all, accts, on_done=self._done, on_error=lambda e: setattr(self, "_busy", False))

    # ---------- IMAP ----------
    @staticmethod
    def _connect(a: dict):
        m = imaplib.IMAP4_SSL(a["host"], int(a.get("port") or 993), timeout=20)
        m.login(a["user"], a["password"])
        # 部分服务商（163）要求先发送客户端 ID
        try:
            imaplib.Commands.setdefault("ID", ("AUTH", "SELECTED", "NONAUTH"))
            m._simple_command("ID", '("name" "floatisle" "version" "1.0")')
        except Exception:  # noqa: BLE001
            pass
        return m

    def _fetch_new(self, a: dict) -> dict:
        """返回 {uidvalidity, max_uid, items:[{uid, sender, subject}], baseline}。

        baseline=True 表示这是该账户第一次成功连接：只记水位，不报新邮件。
        """
        m = self._connect(a)
        try:
            # readonly 保证不会把邮件标成已读
            typ, box = m.select("INBOX", readonly=True)
            if typ != "OK":
                raise RuntimeError(f"select INBOX 失败: {box!r}")
            uidv = None
            for piece in box or []:
                mm = re.search(rb"UIDVALIDITY\s+(\d+)", piece if isinstance(piece, bytes) else b"")
                if mm:
                    uidv = int(mm.group(1))
                    break
            if uidv is None:
                try:
                    typ2, d2 = m.response("UIDVALIDITY")
                    if typ2 == "UIDVALIDITY" and d2 and d2[0]:
                        uidv = int(d2[0])
                except Exception:  # noqa: BLE001
                    pass

            prev = self._seen.get(a["user"]) or {}
            last = int(prev.get("last_uid") or 0)
            if uidv is not None and prev.get("uidvalidity") not in (None, uidv):
                last = 0          # 邮箱重建过，UID 全部失效，重新建水位

            typ, data = m.uid("search", None, f"UID {last + 1}:*" if last else "UNSEEN")
            if typ != "OK":
                return {"uidvalidity": uidv, "max_uid": last, "items": [], "baseline": last == 0}
            uids = sorted(int(x) for x in (data[0] or b"").split() if x.isdigit())
            uids = [u for u in uids if u > last]

            if not uids:
                return {"uidvalidity": uidv, "max_uid": last, "items": [], "baseline": last == 0}

            baseline = last == 0
            take = uids[-MAX_NEW:] if baseline else uids[:MAX_NEW]
            items = []
            if not baseline:
                seq = ",".join(str(u) for u in take)
                typ, raw = m.uid("fetch", seq,
                                 "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                if typ == "OK":
                    for chunk in raw or []:
                        if not isinstance(chunk, tuple) or len(chunk) < 2:
                            continue
                        head = chunk[0] or b""
                        mm = re.search(rb"UID\s+(\d+)", head)
                        uid = int(mm.group(1)) if mm else None
                        msg = email.message_from_bytes(chunk[1] or b"")
                        items.append({"uid": uid,
                                      "sender": _decode(msg.get("From"))[:60],
                                      "subject": _decode(msg.get("Subject"))[:120]})
            return {"uidvalidity": uidv, "max_uid": max(uids), "items": items, "baseline": baseline}
        finally:
            try:
                m.logout()
            except Exception:  # noqa: BLE001
                pass

    def _check_all(self, accts: list[dict]) -> list[tuple[dict, dict | None]]:
        out = []
        for a in accts:
            try:
                out.append((a, self._fetch_new(a)))
            except Exception as e:  # noqa: BLE001
                print(f"IMAP 检查失败 {a.get('host')}: {str(e)[:80]}")
                out.append((a, None))
        return out

    # ---------- 按需取正文（消息页点开某一条时用） ----------
    def _body_of(self, user: str, uid: int, uidvalidity: int | None = None) -> dict:
        """只读拉一封邮件的正文，返回 {sender, subject, body, date}。

        用 BODY.PEEK[]，不会把邮件标成已读。只取 text/plain（没有就看 text/html 去标签）。
        """
        accts = [a for a in self._accounts() if a.get("user") == user]
        if not accts:
            return {"error": "账户不在配置里"}
        a = accts[0]
        m = self._connect(a)
        try:
            m.select("INBOX", readonly=True)
            typ, raw = m.uid("fetch", str(uid), "(BODY.PEEK[])")
            if typ != "OK":
                return {"error": f"fetch 失败 {typ}"}
            blob = b""
            for chunk in raw or []:
                if isinstance(chunk, tuple) and len(chunk) > 1:
                    blob = chunk[1] or b""
                    break
            if not blob:
                return {"error": "邮件为空或已被删除"}
            msg = email.message_from_bytes(blob)
            return {"sender": _decode(msg.get("From"))[:120],
                    "subject": _decode(msg.get("Subject"))[:200],
                    "date": (msg.get("Date") or "")[:80],
                    "body": _plain_text(msg)[:4000]}
        finally:
            try:
                m.logout()
            except Exception:  # noqa: BLE001
                pass

    def fetch_body(self, user: str, uid: int, uidvalidity=None, on_done=None, on_error=None):
        """异步版：后台线程拉正文，回到主线程。"""
        def work():
            return self._body_of(user, int(uid), uidvalidity)

        def done(r):
            if on_done is not None:
                on_done(r)

        def bad(e):
            if on_error is not None:
                on_error(str(e)[:120])

        run_bg(work, on_done=done, on_error=bad)

    def _done(self, res):
        self._busy = False
        tb = thunderbird_running()
        changed = False
        for a, r in res:
            if r is None:
                continue
            user = a["user"]
            self._seen[user] = {"uidvalidity": r["uidvalidity"], "last_uid": r["max_uid"]}
            changed = True
            if r["baseline"] or not r["items"]:
                continue
            if tb and a.get("from_tb"):
                continue      # Thunderbird 自己会提醒，别重复
            items = r["items"]
            first = items[-1]
            self.new_mail.emit({"user": user, "count": len(items),
                                "sender": first.get("sender", ""),
                                "subject": first.get("subject", ""),
                                "uid": first.get("uid"),
                                "uidvalidity": r["uidvalidity"],
                                "time": time.time()})
        if changed:
            self._save_seen()
