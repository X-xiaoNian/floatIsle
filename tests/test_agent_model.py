# -*- coding: utf-8 -*-
"""Agent 数据模型：token 格式化、四则求和、状态常量。纯函数，不起 Qt。"""
import unittest

from floatisle.services.agent.model import (STATUSES, STATUS_LABELS, STATUS_ACTIVE,
                                            STATUS_UNKNOWN, AgentSession, AgentUsage,
                                            fmt_tokens, provider_label, total_of)


class FmtTokensTests(unittest.TestCase):
    def test_none_is_dash(self):
        self.assertEqual(fmt_tokens(None), "—")

    def test_zero_is_zero(self):
        # 0 与「未知」必须分开：把 0 显示成破折号会让用户以为读不到账
        self.assertEqual(fmt_tokens(0), "0")

    def test_one(self):
        self.assertEqual(fmt_tokens(1), "1")

    def test_below_ten_thousand_is_plain(self):
        self.assertEqual(fmt_tokens(9999), "9999")

    def test_ten_thousand_boundary(self):
        self.assertEqual(fmt_tokens(10_000), "10.0K")

    def test_million_boundary(self):
        self.assertEqual(fmt_tokens(1_000_000), "1.0M")

    def test_measured_max(self):
        self.assertEqual(fmt_tokens(349_981_659), "350.0M")


class TotalOfTests(unittest.TestCase):
    def test_all_present(self):
        self.assertEqual(total_of(1, 2, 3, 4), 10)

    def test_all_zero_is_valid(self):
        self.assertEqual(total_of(0, 0, 0, 0), 0)

    def test_one_missing(self):
        self.assertIsNone(total_of(1, 2, None, 4))

    def test_all_missing(self):
        self.assertIsNone(total_of(None, None, None, None))


class StatusTests(unittest.TestCase):
    def test_labels_cover_all_statuses(self):
        self.assertEqual(set(STATUS_LABELS), set(STATUSES))
        self.assertEqual(len(STATUSES), 5)

    def test_known_provider_labels(self):
        self.assertEqual(provider_label("claude"), "Claude")
        self.assertEqual(provider_label("dsh"), "DSH")

    def test_unknown_provider_falls_back(self):
        self.assertEqual(provider_label("unknown-x"), "unknown-x")


class DefaultsTests(unittest.TestCase):
    def test_session_status_defaults_to_unknown(self):
        session = AgentSession(id="claude:x", provider_id="claude")
        self.assertEqual(session.status, STATUS_UNKNOWN)

    def test_session_usage_defaults_to_none(self):
        self.assertIsNone(AgentSession(id="dsh:x", provider_id="dsh").usage)

    def test_usage_total_not_prefilled(self):
        self.assertIsNone(AgentUsage().total_tokens)

    def test_usage_source_is_kept(self):
        self.assertEqual(AgentUsage(source="native").source, "native")
