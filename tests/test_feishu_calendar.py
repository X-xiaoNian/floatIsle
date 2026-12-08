# -*- coding: utf-8 -*-
"""飞书日历条（services/feishu_calendar.py）的解析、选场与提醒测试。

网络不经手：事件解析 `_parse_event`、选场 `pick_next`、主日历 id 提取 `_primary_id` 直接测；
`FeishuCalendar` 测 reload 的开关行为、`_on_fetch` 的选场发布与会前提醒的一次性
（时钟经 `now_fn` 注入）。响应样例是 2026-12-07 探针实录的真实形态：calendar_id 直接
在 data 上、events 时间窗是 Unix 秒、事件时间是 {timestamp, timezone}（与公开文档的
{datetime} 写法不一致，以实测为准）；全天事件 {date} 形态未见真实样本，按文档保留跳过。
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from floatisle.core.config import cfg
from floatisle.services.feishu import STATE_NEED_AUTH, STATE_OFF
from floatisle.services.feishu_calendar import FeishuCalendar, _parse_event, _primary_id, pick_next

# 真实响应样例（2026-12-07 探针实测录样，"加一条测试日程" 13:00-13:30 北京时间）：
# start_time/end_time 是 {timestamp: "Unix 秒字符串", timezone}，不是文档写的 {datetime}
EV_OK = {
    "event_id": "504350a2-0cf7-416f-ad95-9affd0493881_0",
    "status": "confirmed", "summary": "加一条测试日程",
    "start_time": {"timestamp": "1796634000", "timezone": "Asia/Shanghai"},
    "end_time": {"timestamp": "1796635800", "timezone": "Asia/Shanghai"},
}
NOW = 1797150000.0     # 某个固定「现在」（2026-12-09 前后，具体只用于相对比较）


class ParseTests(unittest.TestCase):

    def test_ok_event(self):
        e = _parse_event(dict(EV_OK))
        self.assertEqual(e["id"], "504350a2-0cf7-416f-ad95-9affd0493881_0")
        self.assertEqual(e["title"], "加一条测试日程")
        self.assertEqual(e["start"], 1796634000.0)   # 2026-12-07 13:00 +08:00
        self.assertEqual(e["end"], 1796635800.0)

    def test_all_day_skipped(self):
        ev = dict(EV_OK, start_time={"date": "2026-12-09"},
                  end_time={"date": "2026-12-10"})
        self.assertIsNone(_parse_event(ev))

    def test_cancelled_and_deleted_skipped(self):
        self.assertIsNone(_parse_event(dict(EV_OK, status="cancelled")))
        self.assertIsNone(_parse_event(dict(EV_OK, is_deleted=True)))

    def test_bad_shape_dropped(self):
        self.assertIsNone(_parse_event(dict(EV_OK, start_time={"timestamp": "不是数字"})))
        self.assertIsNone(_parse_event(dict(EV_OK, start_time={"timestamp": "0"})))
        self.assertIsNone(_parse_event(dict(EV_OK, end_time=None)))
        self.assertIsNone(_parse_event("不是字典"))
        self.assertIsNone(_parse_event(dict(EV_OK, end_time={"timestamp": "1796633000",
                                                             "timezone": "Asia/Shanghai"})))  # end <= start

    def test_int_timestamp_also_accepted(self):
        ev = dict(EV_OK, start_time={"timestamp": 1796634000, "timezone": "Asia/Shanghai"})
        e = _parse_event(ev)
        self.assertEqual(e["start"], 1796634000.0)

    def test_timezone_is_ignored_timestamp_is_absolute(self):
        # timestamp 已是绝对时刻，timezone 里的怪值不参与换算
        ev = dict(EV_OK, start_time={"timestamp": "1796634000", "timezone": "Mars/Olympus"})
        e = _parse_event(ev)
        self.assertEqual(e["start"], 1796634000.0)


class PickTests(unittest.TestCase):

    def test_picks_earliest_unfinished(self):
        evs = [
            {"id": "past", "title": "已结束", "start": NOW - 3600, "end": NOW - 60},
            {"id": "b", "title": "晚场", "start": NOW + 7200, "end": NOW + 9000},
            {"id": "a", "title": "下一场", "start": NOW + 600, "end": NOW + 1800},
            {"id": "running", "title": "进行中", "start": NOW - 300, "end": NOW + 300},
        ]
        self.assertEqual(pick_next(evs, NOW)["id"], "running")   # 已开始未结束的最早

    def test_none_when_all_ended(self):
        evs = [{"id": "x", "title": "x", "start": NOW - 100, "end": NOW - 1}]
        self.assertIsNone(pick_next(evs, NOW))


class PrimaryIdTests(unittest.TestCase):
    """/calendars/primary 的真实形态（2026-12-07 探针实测）：calendar_id 直接在 data 上。"""

    REAL = {
        "calendar_id": "feishu.cn_xxx@group.calendar.feishu.cn",
        "type": "primary", "role": "owner", "color": -11034625,
    }

    def test_real_shape(self):
        self.assertEqual(_primary_id(self.REAL), "feishu.cn_xxx@group.calendar.feishu.cn")

    def test_missing_or_bad(self):
        self.assertEqual(_primary_id({}), "")
        self.assertEqual(_primary_id(None), "")
        self.assertEqual(_primary_id("不是字典"), "")
        self.assertEqual(_primary_id({"calendar_id": None}), "")


class CalendarServiceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, feishu={"enabled": True,
                                               "calendar": {"enabled": True,
                                                            "ahead_min": 5,
                                                            "interval_s": 300}}),
                  patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def _svc(self, clock):
        feishu = type("F", (), {"has_token": staticmethod(lambda: True),
                                "ensure_token": staticmethod(lambda: "t")})()
        return FeishuCalendar(feishu, now_fn=lambda: clock[0])

    def test_disabled_goes_off_and_empties(self):
        cfg.data["feishu"]["calendar"]["enabled"] = False
        clock = [NOW]
        svc = self._svc(clock)
        seen = []
        svc.updated.connect(seen.append)
        svc.start()
        self.assertEqual(svc.state, STATE_OFF)
        self.assertEqual(seen, [{}])
        self.assertFalse(svc._timer.isActive())

    def test_no_token_is_need_auth(self):
        feishu = type("F", (), {"has_token": staticmethod(lambda: False)})()
        svc = FeishuCalendar(feishu, now_fn=lambda: NOW)
        svc.start()
        self.assertEqual(svc.state, STATE_NEED_AUTH)

    def test_shared_http_client_reused_and_closed_on_stop(self):
        """G6 T2：_http() 复用同一客户端（不再每请求新建重载证书），stop() 关闭。"""
        clock = [NOW]
        svc = self._svc(clock)
        c1 = svc._http()
        c2 = svc._http()
        self.assertIs(c1, c2)
        svc.stop()
        self.assertIsNone(svc._client)
        self.assertIsNot(svc._http(), c1)              # stop 后惰性重建新实例

    def test_fetch_publishes_next_and_off_wins_on_stop(self):
        clock = [NOW]
        svc = self._svc(clock)
        svc._running = True              # 绕开 start()：定时器与真实网络都不进这轮测试
        seen = []
        svc.updated.connect(seen.append)
        svc._on_fetch({"events": [
            {"id": "b", "title": "晚", "start": NOW + 7200, "end": NOW + 9000},
            {"id": "a", "title": "早", "start": NOW + 600, "end": NOW + 1800},
            {"id": "x", "title": "已结束", "start": NOW - 100, "end": NOW - 1},
        ], "until": NOW})
        self.assertEqual(svc.next_event["id"], "a")
        self.assertEqual(seen[-1]["id"], "a")
        svc.stop()
        self.assertIsNone(svc.next_event)

    def test_remind_fires_once_per_event_in_window(self):
        clock = [NOW + 600 - 120]        # 会议开始前 2 分钟（ahead=5 分钟窗口内）
        svc = self._svc(clock)
        fired = []
        svc.remind.connect(fired.append)
        svc._publish({"id": "a", "title": "早", "start": NOW + 600, "end": NOW + 1800})
        svc._check_remind()
        svc._check_remind()              # 同一事件只提醒一次
        self.assertEqual(len(fired), 1)
        # 换成窗口外：不提醒
        clock[0] = NOW + 600 - 3600      # 1 小时后才开始
        svc._publish({"id": "b", "title": "晚", "start": NOW + 7200, "end": NOW + 9000})
        svc._check_remind()
        self.assertEqual(len(fired), 1)
        # ahead_min=0：只显示不提醒
        cfg.data["feishu"]["calendar"]["ahead_min"] = 0
        svc._publish({"id": "a", "title": "早", "start": clock[0] + 10, "end": clock[0] + 60})
        svc._check_remind()
        self.assertEqual(len(fired), 1)


if __name__ == "__main__":
    unittest.main()
