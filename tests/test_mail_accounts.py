# -*- coding: utf-8 -*-
"""多邮箱账户：迁移把旧单账户字段搬进 mail.imap，_accounts() 逐账户独立生效。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from floatisle.core import config as config_mod
from floatisle.core.config import Config, cfg
from floatisle.services import mailcheck as mailcheck_mod
from floatisle.services.mailcheck import MailCheckService


class MailMigrateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="floatisle-mail-"))
        self.path = self.tmp / "config.json"
        for o in (patch.object(config_mod, "CONFIG_PATH", self.path),
                  patch.object(config_mod, "DEFAULTS", config_mod.DEFAULTS)):
            o.start()
            self.addCleanup(o.stop)

    def _write(self, data: dict):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_keeps_single_fields_after_move(self):
        """搬进列表时不能擦掉单账户字段：授权码是不可再生的，丢了找不回。"""
        self._write({
            "_version": 1,
            "mail": {"enabled": True, "provider": "163", "host": "", "port": 993,
                     "user": "me@163.com", "password": "code", "imap": []},
        })
        svc = Config()
        rows = svc.get("mail.imap")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["user"], "me@163.com")
        self.assertEqual(rows[0]["password"], "code")
        self.assertEqual(rows[0]["provider"], "163")
        self.assertEqual(rows[0]["port"], 993)
        self.assertEqual(svc.get("mail.user"), "me@163.com")
        self.assertEqual(svc.get("mail.password"), "code")

    def test_legacy_appended_to_existing_list(self):
        self._write({
            "_version": 1,
            "mail": {"imap": [{"user": "a@qq.com", "password": "p", "host": "", "port": 993}],
                     "user": "b@qq.com", "password": "q"},
        })
        svc = Config()
        self.assertEqual([a["user"] for a in svc.get("mail.imap")], ["a@qq.com", "b@qq.com"])

    def test_no_duplicate_when_already_listed(self):
        self._write({
            "_version": 1,
            "mail": {"imap": [{"user": "a@qq.com", "password": "p"}],
                     "user": "a@qq.com", "password": "p"},
        })
        svc = Config()
        self.assertEqual(len(svc.get("mail.imap")), 1)
        self.assertEqual(svc.get("mail.user"), "a@qq.com")


class MailAccountsTests(unittest.TestCase):
    def setUp(self):
        self.svc = MailCheckService()
        self.svc._timer.stop()
        self.addCleanup(self.svc._timer.stop)
        for o in (patch.dict(cfg.data, mail={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def _set(self, **mail):
        cfg.data["mail"] = {
            "interval_s": 120, "imap": [], "provider": "qq", "enabled": True,
            "host": "", "port": 993, "user": "", "password": "", "webmail": "",
        }
        cfg.data["mail"].update(mail)

    def test_runs_every_account_at_once(self):
        self._set(imap=[
            {"user": "a@qq.com", "password": "p1", "host": "", "port": 993},
            {"user": "b@163.com", "password": "p2", "host": "", "port": 993},
        ])
        accts = self.svc._accounts()
        self.assertEqual([a["user"] for a in accts], ["a@qq.com", "b@163.com"])
        self.assertEqual([a["host"] for a in accts], ["imap.qq.com", "imap.163.com"])
        self.assertEqual([a["provider"] for a in accts], ["qq", "163"])

    def test_skips_unfilled_and_disabled(self):
        self._set(imap=[
            {"user": "a@qq.com", "password": "p1", "enabled": True},
            {"user": "b@163.com", "password": "", "enabled": True},
            {"user": "c@gmail.com", "password": "p3", "enabled": False},
        ])
        self.assertEqual([a["user"] for a in self.svc._accounts()], ["a@qq.com"])
        self.assertEqual(self.svc.account_summary(), "a@qq.com（另有 1 个待填授权码）")

    def test_list_never_falls_back_to_single(self):
        self._set(imap=[{"user": "c@gmail.com", "password": ""}],
                  user="legacy@qq.com", password="code", host="imap.qq.com")
        self.assertEqual(self.svc._accounts(), [])
        self.assertEqual(self.svc.account_summary(), "1 个账户待填授权码")

    def test_empty_list_uses_single(self):
        self._set(imap=[], user="legacy@qq.com", password="code")
        self.assertEqual([a["user"] for a in self.svc._accounts()], ["legacy@qq.com"])
        self.assertEqual(self.svc.account_summary(), "legacy@qq.com")

    def test_custom_host_kept(self):
        self._set(imap=[{"user": "me@corp.com", "password": "p", "host": "imap.corp.com",
                         "port": 1143, "provider": "qq"}])
        a = self.svc._accounts()[0]
        self.assertEqual((a["host"], a["port"]), ("imap.corp.com", 1143))

    def test_broken_port_falls_back(self):
        self._set(imap=[{"user": "a@qq.com", "password": "p", "port": "abc"}])
        self.assertEqual(self.svc._accounts()[0]["port"], 993)

    def test_row_provider_beats_domain(self):
        """行内选的类型优先级最高：选 163 就连 imap.163.com，哪怕账号是 @qq.com。"""
        self._set(imap=[{"user": "x@qq.com", "password": "p", "provider": "163"}])
        self.assertEqual(self.svc._accounts()[0]["host"], "imap.163.com")

    def test_row_provider_used_for_unknown_domain(self):
        self._set(imap=[{"user": "me@corp.local", "password": "p", "provider": "gmail"}])
        self.assertEqual(self.svc._accounts()[0]["host"], "imap.gmail.com")

    def test_domain_used_when_row_provider_empty(self):
        self._set(imap=[{"user": "me@163.com", "password": "p", "provider": ""}])
        self.assertEqual(self.svc._accounts()[0]["host"], "imap.163.com")

    def test_no_account_summary(self):
        self._set(imap=[])
        self.assertEqual(self.svc.account_summary(), "未配置")


class MailCheckRunTests(unittest.TestCase):
    """一轮检查里多账户互不干扰：各记各的水位，一个失败不影响别人。"""

    def setUp(self):
        self.svc = MailCheckService()
        self.svc._timer.stop()
        self.addCleanup(self.svc._timer.stop)
        self.tmp = Path(tempfile.mkdtemp(prefix="floatisle-seen-"))
        for o in (patch.dict(cfg.data, mail={}), patch.object(cfg, "save"),
                  patch.object(mailcheck_mod, "SEEN_PATH", self.tmp / "mail_seen.json")):
            o.start()
            self.addCleanup(o.stop)
        self.svc._seen = {}
        cfg.data["mail"] = {
            "interval_s": 30, "imap": [
                {"user": "a@qq.com", "password": "p1", "provider": "qq"},
                {"user": "b@163.com", "password": "p2", "provider": "163"},
            ], "provider": "qq", "enabled": True, "host": "", "port": 993,
            "user": "", "password": "", "webmail": "",
        }

    def test_each_account_keeps_own_watermark(self):
        got = []
        self.svc.new_mail.connect(lambda d: got.append(d))
        accts = self.svc._accounts()
        self.svc._done([
            (accts[0], {"uidvalidity": 11, "max_uid": 42, "baseline": False,
                        "items": [{"uid": 42, "sender": "A", "subject": "QQ 新邮件"}]}),
            (accts[1], {"uidvalidity": 22, "max_uid": 9, "baseline": True, "items": []}),
        ])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["user"], "a@qq.com")
        self.assertEqual(self.svc._seen["a@qq.com"], {"uidvalidity": 11, "last_uid": 42})
        # 首次接入只记水位：不能把整个收件箱当新邮件刷一遍
        self.assertEqual(self.svc._seen["b@163.com"], {"uidvalidity": 22, "last_uid": 9})

    def test_failed_account_keeps_old_watermark(self):
        accts = self.svc._accounts()
        self.svc._seen["b@163.com"] = {"uidvalidity": 22, "last_uid": 5}

        def boom(a):
            raise RuntimeError("模拟认证失败")

        self.svc._fetch_new = boom   # 不许联网：一个账户炸掉，另一个不受牵连
        with patch.object(mailcheck_mod.crash, "warn") as warn, patch("builtins.print"):
            res = self.svc._check_all(accts)
        self.assertEqual(len(res), 2)
        self.assertTrue(all(r is None for _, r in res))
        self.assertTrue(any("imap.163.com" in str(c.args) for c in warn.call_args_list))
        self.assertEqual(self.svc._seen["b@163.com"]["last_uid"], 5)

    def test_new_watermark_only_from_success(self):
        """成功的账户推进水位，失败的保持原样，等下一轮重试。"""
        accts = self.svc._accounts()
        self.svc._seen["a@qq.com"] = {"uidvalidity": 11, "last_uid": 40}
        self.svc._seen["b@163.com"] = {"uidvalidity": 22, "last_uid": 5}

        def fetch(a):
            if a["user"] == "a@qq.com":
                return {"uidvalidity": 11, "max_uid": 42, "baseline": False,
                        "items": [{"uid": 42, "sender": "A", "subject": "新"}]}
            raise RuntimeError("不通")

        self.svc._fetch_new = fetch
        with patch.object(mailcheck_mod.crash, "warn"), patch("builtins.print"):
            self.svc._done(self.svc._check_all(accts))
        self.assertEqual(self.svc._seen["a@qq.com"]["last_uid"], 42)
        self.assertEqual(self.svc._seen["b@163.com"]["last_uid"], 5)



