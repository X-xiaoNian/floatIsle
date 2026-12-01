# -*- coding: utf-8 -*-
"""邮件提醒的去重与标题解析。

回归点：同标题的两封不同邮件（连续回复、跟帖）曾被当成同一封吞掉，
用户看到的就是「有新邮件但没通知」。
"""
from __future__ import annotations

import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets  # noqa: E402

from floatisle.core.config import cfg  # noqa: E402
from floatisle.services import notify as N  # noqa: E402

BODY_A = "回复：转发：QQ邮箱祝你生日快乐\r\n？   1577440991@qq.com    原始邮件    发件人：凉笙."
BODY_B = "回复：转发：QQ邮箱祝你生日快乐\r\n2   1577440991@qq.com    原始邮件    发件人：凉笙."
URL_A = "https://wx.mail.qq.com/login/login?auth_type=3&mailid=ZC0001_aaa&_wv=7"
URL_B = "https://wx.mail.qq.com/login/login?auth_type=3&mailid=ZC0001_bbb&_wv=7"


class MailSubjectTests(unittest.TestCase):
    def test_subject_is_first_line(self):
        self.assertEqual(N.mail_subject(BODY_A), "回复：转发：QQ邮箱祝你生日快乐")
        self.assertEqual(N.mail_subject("只有一个标题"), "只有一个标题")
        self.assertEqual(N.mail_subject(""), "")

    def test_preview_drops_subject_and_unread_mark(self):
        prev = N.mail_preview(BODY_A)
        self.assertFalse(prev.startswith("回复"))
        self.assertTrue(prev.startswith("1577440991@qq.com"), prev)
        # 第二行开头那个「2   」未读标记不该出现在摘要里
        self.assertTrue(N.mail_preview(BODY_B).startswith("1577440991@qq.com"), N.mail_preview(BODY_B))

    def test_mail_id_from_url(self):
        self.assertEqual(N.mail_id_of(URL_A), "ZC0001_aaa")
        self.assertEqual(N.mail_id_of("https://mail.qq.com/"), "")

    def test_mail_key(self):
        self.assertEqual(N.mail_key({"mailid": "abc"}), "m:abc")
        self.assertEqual(N.mail_key({"uid": 12, "account": "a@b", "uidvalidity": 7}), "u:a@b:7:12")
        self.assertEqual(N.mail_key({}), "")


class MailDedupeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, notify={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)
        self.svc = N.NotifyService()
        self.svc.history = []
        self.svc.counts = {}
        self.svc._save_store = lambda: None
        self.svc._load_store = lambda: None
        self.got = []
        self.svc.notified.connect(lambda d: self.got.append(dict(d)))

    def _imap(self, uid, subject="回复：测试"):
        self.svc._emit({"kind": "mail", "name": "邮件", "source": "imap", "time": time.time(),
                        "sender": '"凉笙." <2142564496@qq.com>', "subject": subject,
                        "body": subject, "uid": uid, "uidvalidity": 1,
                        "account": "1577440991@qq.com"})

    def _toast(self, url, body=BODY_A):
        self.svc._emit({"kind": "mail", "name": "邮件", "source": "qqmail", "time": time.time(),
                        "sender": "新邮件来自 1577440991 <1577440991@qq.com>",
                        "subject": N.mail_subject(body), "body": body, "url": url})

    def test_same_subject_different_uid_both_remind(self):
        self._imap(5433)
        self._imap(5434)
        self.assertEqual(len(self.svc.history), 2)
        self.assertEqual(len(self.got), 2)
        self.assertFalse(any(d.get("silent") for d in self.got))

    def test_toast_then_imap_merges_into_one(self):
        self._toast(URL_A)
        self._imap(5432, "回复：转发：QQ邮箱祝你生日快乐")
        self.assertEqual(len(self.svc.history), 1)
        row = self.svc.history[0]
        self.assertEqual(row.get("source"), "imap")
        self.assertEqual(row.get("uid"), 5432)
        self.assertEqual(row.get("mailid"), "ZC0001_aaa")
        self.assertEqual(row.get("url"), URL_A)
        self.assertTrue(self.got[-1].get("silent"))

    def test_different_mailid_both_remind(self):
        self._toast(URL_A)
        self._toast(URL_B)
        self.assertEqual(len(self.svc.history), 2)

    def test_same_mailid_twice_merges(self):
        self._toast(URL_A)
        self._toast(URL_A)
        self.assertEqual(len(self.svc.history), 1)

    def test_legacy_row_without_subject_is_normalized(self):
        legacy = {"kind": "mail", "name": "邮件", "source": "qqmail", "time": time.time(),
                  "sender": "新邮件来自 1577440991", "body": BODY_A, "url": URL_A}
        self.svc.history = [N.NotifyService._normalize_row(dict(legacy))]
        self.assertEqual(self.svc.history[0].get("subject"), "回复：转发：QQ邮箱祝你生日快乐")
        self.assertEqual(self.svc.history[0].get("mailid"), "ZC0001_aaa")

    def test_privacy_keeps_subject_drops_body(self):
        cfg.set("notify.privacy", True, save=False)
        self._toast(URL_A)
        row = self.svc.history[0]
        self.assertNotIn("body", row)
        self.assertNotIn("url", row)
        self.assertEqual(row.get("subject"), "回复：转发：QQ邮箱祝你生日快乐")


class MailIntervalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, mail={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def test_interval_floor_and_default(self):
        from floatisle.services.mailcheck import MailCheckService

        cfg.set("mail.interval_s", 5, save=False)
        self.assertEqual(MailCheckService.interval_s(), 30)
        cfg.set("mail.interval_s", 300, save=False)
        self.assertEqual(MailCheckService.interval_s(), 300)
        cfg.set("mail.interval_s", None, save=False)
        self.assertEqual(MailCheckService.interval_s(), 120)
        cfg.set("mail.interval_s", "abc", save=False)
        self.assertEqual(MailCheckService.interval_s(), 120)

    def test_rearm_restarts_timer_with_current_value(self):
        from floatisle.services.mailcheck import MailCheckService

        cfg.set("mail.interval_s", 45, save=False)
        svc = MailCheckService()
        svc.check = lambda: None
        svc.start()
        cfg.set("mail.interval_s", 90, save=False)
        svc.rearm()
        self.assertEqual(svc._timer.interval(), 90_000)


if __name__ == "__main__":
    unittest.main()
