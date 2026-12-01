# -*- coding: utf-8 -*-
"""不打开邮件客户端也能收到新邮件提醒：直接用 IMAP 查收件箱。

- 账户来源：config.json 的 mail.imap（**列表，可同时配多个账户**，QQ / 163 / Gmail 并存）；
  列表为空时才回退设置页旧版那套 mail.host/port/user/password 单账户字段；
  仍为空时首次运行会尝试从 Thunderbird 的 prefs.js 导入服务器与用户名（Thunderbird 不保存可读密码）；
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

from ..core import crash
from ..core.bg import run_bg, ui
from ..core.config import DATA_DIR, cfg
from .notify import MAIL_PROVIDERS, mail_host, provider_of as mail_provider_of, thunderbird_profile

SEEN_PATH = DATA_DIR / "mail_seen.json"
MAX_NEW = 20          # 一轮最多提醒几条，避免首次接入时刷屏

_ = (time, traceback)


def host_for(user: str, provider: str | None = None) -> str:
    """账户没写 host 时推一台服务器：这一行选的类型 > 账号域名 > 全局默认。

    行内类型是用户点出来的，优先级最高——选「163 邮箱」就该连 imap.163.com，
    哪怕账号写成 `x@qq.com`；没选（空串）才按域名猜；域名也认不出才退全局默认。
    """
    kind = str(provider or "").strip().lower()
    if kind in MAIL_PROVIDERS:
        return MAIL_PROVIDERS[kind]["host"]
    return mail_host(user)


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
    @staticmethod
    def interval_s() -> int:
        """当前生效的检查间隔（秒）。下限 30，配置缺失按 120。"""
        try:
            sec = int(cfg.get("mail.interval_s") or 120)
        except (TypeError, ValueError):
            sec = 120
        return max(30, sec)

    def start(self):
        if not cfg.get("mail.imap"):
            accts = thunderbird_accounts()
            if accts:
                cfg.set("mail.imap", accts)
        self._timer.start(self.interval_s() * 1000)
        QtCore.QTimer.singleShot(8000, self.check)

    def rearm(self):
        """设置页改了检查间隔后立刻生效：重设 QTimer 周期，并马上查一次。

        QTimer 的周期只在 start() 里算过一次，改配置不会自己重算；
        不调这个方法就得重启整个浮屿才能让新间隔生效。
        """
        self._timer.start(self.interval_s() * 1000)
        self.check()

    def stop(self):
        self._timer.stop()

    def _accounts(self) -> list[dict]:
        """当前要检查的账户：mail.imap 列表优先，列表为空时才回退单账户字段。

        列表里的每一项都会被补齐 host / port / provider：host 留空就按这一行选的类型
        （没选再看账号域名）推默认服务器，所以界面里只填账号和授权码也能用。
        """
        raw = cfg.get("mail.imap") or []
        if isinstance(raw, list) and raw:
            out = []
            for a in raw:
                if not isinstance(a, dict) or not a.get("enabled", True):
                    continue
                user = str(a.get("user") or "").strip()
                pwd = str(a.get("password") or "").strip()
                if not user or not pwd:
                    continue
                host = str(a.get("host") or "").strip() or self._host_for(user, a.get("provider"))
                if not host:
                    continue
                try:
                    port = int(a.get("port") or 993)
                except (TypeError, ValueError):
                    port = 993
                out.append({"host": host, "port": port, "user": user, "password": pwd,
                            "provider": str(a.get("provider") or "") or mail_provider_of(user),
                            "enabled": True, "from_tb": bool(a.get("from_tb"))})
            return out
        # 兼容旧配置：列表为空时才用设置页那套单账户字段
        host = str(cfg.get("mail.host") or "").strip()
        user = str(cfg.get("mail.user") or "").strip()
        pwd = str(cfg.get("mail.password") or "").strip()
        if not host:
            host = mail_host(user) if user else ""
        if host and user and pwd and cfg.get("mail.enabled", True):
            return [{"host": host, "port": int(cfg.get("mail.port") or 993),
                     "user": user, "password": pwd,
                     "provider": mail_provider_of(user), "enabled": True, "from_tb": False}]
        return []

    @staticmethod
    def _host_for(user: str, provider: str | None = None) -> str:
        """向后兼容的薄封装，推服务器规则只在模块级 `host_for()` 一处。"""
        return host_for(user, provider)

    def account_summary(self) -> str:
        """给设置页显示一行状态。"""
        rows = cfg.get("mail.imap") or []
        total = len([a for a in rows if isinstance(a, dict) and a.get("enabled", True)]) if isinstance(
            rows, list) else 0
        ready = self._accounts()
        if ready:
            text = "、".join(a["user"] for a in ready)
            if total > len(ready):
                text += f"（另有 {total - len(ready)} 个待填授权码）"
            return text
        if total:
            return f"{total} 个账户待填授权码"
        return "未配置"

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
                crash.warn(f"IMAP 检查失败 {a.get('host')}: {type(e).__name__}: {str(e)[:80]}")
                print(f"IMAP 检查失败 {a.get('host')}: {str(e)[:80]}")
                out.append((a, None))
        return out

    def _done(self, res):
        self._busy = False
        tb = thunderbird_running()
        changed = False
        for a, r in res:
            if r is None:
                continue
            user = a["user"]
            prev = int((self._seen.get(user) or {}).get("last_uid") or 0)
            self._seen[user] = {"uidvalidity": r["uidvalidity"], "last_uid": r["max_uid"]}
            changed = True
            if r["baseline"] or not r["items"]:
                # 有新 UID 却没取到邮件头：水位照样推进，但这一封从此不会再提醒。
                # 静默丢信最难查，留一行日志。
                if not r["baseline"] and r["max_uid"] > prev:
                    crash.warn(f"IMAP 有新邮件但没取到头部 {user}: "
                               f"uid {prev + 1}..{r['max_uid']} 已跳过")
                continue
            if tb and a.get("from_tb"):
                continue      # Thunderbird 自己会提醒，别重复
            items = r["items"]
            first = items[-1]
            crash.note(f"IMAP {user}: 新邮件 {len(items)} 封 "
                       f"uid={first.get('uid')} subject={first.get('subject', '')[:60]!r}")
            self.new_mail.emit({"user": user, "count": len(items),
                                "sender": first.get("sender", ""),
                                "subject": first.get("subject", ""),
                                "uid": first.get("uid"),
                                "uidvalidity": r["uidvalidity"],
                                "time": time.time()})
        if changed:
            self._save_seen()
