# -*- coding: utf-8 -*-
"""天气定位：Nominatim 择优排序、兜底链、relocate 写回坐标。"""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets  # noqa: E402

from floatisle.core.config import cfg  # noqa: E402
from floatisle.services.weather import (  # noqa: E402
    WeatherService, _candidate, _geo_key, _photon_row, _region_of,
)
from floatisle.ui.theme import css_color, theme  # noqa: E402


class _Resp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")
        return None

    def json(self):
        return self._payload


class _Client:
    """按 URL 返回预设 JSON，并记下每次请求。

    Photon 是主源、Nominatim 是备用源：photon 默认空 -> 自动落到 nominatim，
    这样原有的「Nominatim 择优」用例不用改语义。
    """

    def __init__(self, nominatim=None, open_meteo=None, nomi_exc=None, nomi_status=200,
                 photon=None, photon_status=200):
        self.nominatim = nominatim
        self.open_meteo = open_meteo
        self.nomi_exc = nomi_exc
        self.nomi_status = nomi_status
        self.photon = photon
        self.photon_status = photon_status
        self.calls = []

    def get(self, url, params=None, headers=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        if "photon" in url:
            if self.photon_status >= 400:
                return _Resp({}, self.photon_status)
            return _Resp({"type": "FeatureCollection", "features": self.photon or []})
        if "nominatim" in url:
            if self.nomi_exc:
                raise self.nomi_exc
            return _Resp(self.nominatim or [], self.nomi_status)
        return _Resp(self.open_meteo or {"results": []})

    def nomi_calls(self):
        """只要 Nominatim 那几次请求（Photon 在主源上会先打一次）。"""
        return [(url, p, h) for url, p, h in self.calls if "nominatim" in url]

    def photon_calls(self):
        return [(url, p, h) for url, p, h in self.calls if "photon" in url]


def _feat(name, lat, lon, **props):
    """造一条 Photon feature（结构与真实响应一致）。"""
    p = {"name": name, "osm_key": "place", "osm_value": "city", "type": "city",
         "country": "中国", "countrycode": "CN"}
    p.update(props)
    return {"type": "Feature", "properties": p,
            "geometry": {"type": "Point", "coordinates": [lon, lat]}}


# Nominatim 真实返回的裁剪版：江苏昆山市(rank 12) 排第一，但顺序故意打乱，
# 中间还塞了「昆山村 / 昆山(山)」这些老版本踩过坑的点。
_NOMI_KUNSHAN = [
    {"lat": "25.73747", "lon": "117.93979", "place_rank": 19, "type": "village",
     "addresstype": "village", "importance": 0.1467, "display_name": "昆山, 尤溪县",
     "address": {"country_code": "cn"}},
    {"lat": "31.3869323", "lon": "120.9764683", "place_rank": 12, "type": "administrative",
     "addresstype": "city", "importance": 0.5265, "display_name": "昆山市, 苏州市, 江苏省, 中国",
     "address": {"country_code": "cn"}},
    {"lat": "31.1723458", "lon": "118.9197600", "place_rank": 18, "type": "peak",
     "addresstype": "peak", "importance": 0.1601, "display_name": "昆山, 宣城市",
     "address": {"country_code": "cn"}},
]


class GeocodeKeyTests(unittest.TestCase):
    def test_city_beats_village_and_peak(self):
        rows = sorted(_NOMI_KUNSHAN, key=_geo_key)
        self.assertEqual(rows[0]["addresstype"], "city")
        self.assertAlmostEqual(float(rows[0]["lat"]), 31.3869323)

    def test_rank_breaks_ties_within_same_kind(self):
        rows = [
            {"place_rank": 16, "type": "administrative", "addresstype": "town", "importance": 0.9},
            {"place_rank": 12, "type": "administrative", "addresstype": "city", "importance": 0.1},
        ]
        self.assertEqual(sorted(rows, key=_geo_key)[0]["place_rank"], 12)

    def test_importance_breaks_same_rank(self):
        rows = [
            {"place_rank": 12, "type": "administrative", "addresstype": "city", "importance": 0.1},
            {"place_rank": 12, "type": "administrative", "addresstype": "city", "importance": 0.7},
        ]
        self.assertAlmostEqual(sorted(rows, key=_geo_key)[0]["importance"], 0.7)


class GeocodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, weather={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def _svc(self, client):
        svc = WeatherService()
        svc._client = client
        self.addCleanup(svc.deleteLater)
        return svc

    def test_picks_city_not_village(self):
        svc = self._svc(_Client(nominatim=_NOMI_KUNSHAN))
        g = svc._geocode("昆山")
        self.assertAlmostEqual(g["lat"], 31.3869, places=3)
        self.assertAlmostEqual(g["lon"], 120.9765, places=3)
        self.assertEqual(g["country"], "CN")
        self.assertFalse(g.get("approx"))

    def test_sends_user_agent_and_chinese_language(self):
        client = _Client(nominatim=_NOMI_KUNSHAN)
        self._svc(client)._geocode("昆山")
        url, params, headers = client.nomi_calls()[0]
        self.assertIn("nominatim", url)
        self.assertEqual(params["accept-language"], "zh-CN")
        self.assertTrue(headers.get("User-Agent"))

    def test_strips_shi_suffix_when_plain_name_misses(self):
        client = _Client(nominatim=[])
        self._svc(client)._geocode("昆山市")
        queries = [p.get("q") for _url, p, _h in client.nomi_calls()]
        self.assertEqual(queries, ["昆山市", "昆山"])

    def test_falls_back_to_open_meteo_when_nominatim_empty(self):
        client = _Client(nominatim=[], open_meteo={"results": [
            {"latitude": 31.37762, "longitude": 120.95431, "name": "Kunshan",
             "country_code": "CN", "feature_code": "PPLA3", "population": 2092496, "id": 2},
            {"latitude": 25.73747, "longitude": 117.93979, "name": "昆山",
             "country_code": "CN", "feature_code": "PPL", "id": 1},
        ]})
        g = self._svc(client)._geocode("昆山")
        self.assertAlmostEqual(g["lat"], 31.37762, places=4)

    def test_falls_back_when_nominatim_raises(self):
        client = _Client(nomi_exc=OSError("boom"), open_meteo={"results": [
            {"latitude": 31.23127, "longitude": 121.47001, "name": "上海",
             "country_code": "CN", "feature_code": "PPLA", "population": 24874500, "id": 3},
        ]})
        g = self._svc(client)._geocode("上海")
        self.assertAlmostEqual(g["lat"], 31.23127, places=4)

    def test_only_landmark_marks_approx(self):
        svc = self._svc(_Client(nominatim=[
            {"lat": "31.1723458", "lon": "118.9197600", "place_rank": 18, "type": "peak",
             "addresstype": "peak", "importance": 0.16, "display_name": "昆山",
             "address": {"country_code": "cn"}},
        ]))
        self.assertTrue(svc._geocode("昆山").get("approx"))

    def test_empty_query_returns_none(self):
        client = _Client(nominatim=_NOMI_KUNSHAN)
        self.assertIsNone(self._svc(client)._geocode("   "))
        self.assertEqual(client.calls, [])

    def test_relocate_rewrites_stored_coordinates(self):
        cfg.set("weather.cities", [{"name": "昆山", "lat": 25.7375, "lon": 117.9398,
                                    "country": "CN"}], save=False)
        svc = self._svc(_Client(nominatim=_NOMI_KUNSHAN))
        got = []
        svc.city_added.connect(lambda ok, t: got.append((ok, t)))
        svc.relocate(0)
        for _ in range(200):
            self.app.processEvents()
            if got:
                break
            self.app.thread().msleep(20)
        self.assertTrue(got, "relocate 没有回调")
        ok, text = got[0]
        self.assertTrue(ok, text)
        self.assertIn("6.41", text)          # 报了坐标移动距离
        city = cfg.get("weather.cities")[0]
        self.assertAlmostEqual(city["lat"], 31.3869, places=3)
        self.assertAlmostEqual(city["lon"], 120.9765, places=3)

    def test_relocate_unknown_city_reports_failure(self):
        cfg.set("weather.cities", [{"name": "昆山", "lat": 25.7375, "lon": 117.9398}], save=False)
        svc = self._svc(_Client(nominatim=[], open_meteo={"results": []}))
        got = []
        svc.city_added.connect(lambda ok, t: got.append((ok, t)))
        svc.relocate(0)
        for _ in range(200):
            self.app.processEvents()
            if got:
                break
            self.app.thread().msleep(20)
        self.assertTrue(got)
        self.assertFalse(got[0][0])
        self.assertEqual(cfg.get("weather.cities")[0]["lat"], 25.7375)


class CandidateTests(unittest.TestCase):
    """候选条目的标签与上级行政区：要让人一眼分出「昆山市」和「昆山（村）」。"""

    def _g(self, **kw):
        base = {"lat": "31.3869323", "lon": "120.9764683", "place_rank": 12,
                "addresstype": "city", "name": "昆山市", "importance": 0.5,
                "display_name": "昆山市, 苏州市, 江苏省, 中国",
                "address": {"country_code": "cn", "country": "中国"}}
        base.update(kw)
        return base

    def test_label_skips_redundant_suffix(self):
        # 名字本身带「市」时不再追加类型，避免「昆山市（市）」
        self.assertEqual(_candidate(self._g())["label"], "昆山市")

    def test_label_appends_kind_for_bare_name(self):
        c = _candidate(self._g(name="昆山", addresstype="peak", place_rank=18,
                               display_name="昆山, 宣城市, 安徽省, 中国"))
        self.assertEqual(c["label"], "昆山（山峰）")
        self.assertTrue(c["approx"])

    def test_admin_name_is_not_approx(self):
        self.assertFalse(_candidate(self._g())["approx"])

    def test_region_keeps_city_and_province(self):
        self.assertEqual(_candidate(self._g())["region"], "苏州市, 江苏省")

    def test_region_keeps_prefecture_when_district_comes_later(self):
        # 「朝阳区, 长春市, 绿园区, 吉林省」：末两段会丢掉长春市
        c = _candidate(self._g(name="朝阳区", addresstype="district", place_rank=10,
                               display_name="朝阳区, 长春市, 绿园区, 吉林省, 中国"))
        self.assertEqual(c["region"], "长春市, 吉林省")

    def test_region_dedupes_repeated_segments(self):
        parts = ["朝阳镇", "孟津区", "洛阳市", "孟津区", "河南省", "中国"]
        self.assertEqual(_region_of(parts[1:], "中国"), "洛阳市, 河南省")

    def test_region_falls_back_to_tail_without_admin_suffix(self):
        # 臺灣的段不带「省/市」后缀，退回末两段（country 段被过滤掉）
        parts = ["崑山", "瑪家村", "瑪家鄉", "屏東縣", "臺灣"]
        self.assertEqual(_region_of(parts[1:], "臺灣"), "瑪家鄉, 屏東縣")

    def test_candidates_sorted_and_deduped(self):
        client = _Client(nominatim=_NOMI_KUNSHAN + [
            # 同一个点在 Nominatim 里可能出现两次，只留一条
            dict(_NOMI_KUNSHAN[1]),
        ])
        svc = GeocodeTests._svc(self, client)
        rows, err = svc._candidates("昆山")
        self.assertEqual(err, "")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["name"], "昆山市")
        self.assertAlmostEqual(rows[0]["lat"], 31.3869, places=3)
        self.assertTrue(rows[-1]["approx"])

    def test_candidates_request_uses_ten_and_chinese(self):
        client = _Client(nominatim=_NOMI_KUNSHAN)
        GeocodeTests._svc(self, client)._candidates("昆山")
        url, params, headers = client.nomi_calls()[0]
        self.assertIn("nominatim", url)
        self.assertEqual(params["limit"], 10)
        self.assertEqual(params["accept-language"], "zh-CN")
        self.assertTrue(headers.get("User-Agent"))

    def test_candidates_empty_returns_empty_list(self):
        client = _Client(nominatim=[], open_meteo={"results": []})
        rows, err = GeocodeTests._svc(self, client)._candidates("没这地方")
        self.assertEqual(rows, [])
        self.assertEqual(err, "")

    def test_candidates_fall_back_to_open_meteo_single_row(self):
        client = _Client(nominatim=[], open_meteo={"results": [
            {"latitude": 31.37762, "longitude": 120.95431, "name": "Kunshan",
             "country_code": "CN", "feature_code": "PPLA3", "population": 2092496, "id": 2},
        ]})
        rows, err = GeocodeTests._svc(self, client)._candidates("昆山")
        self.assertEqual(err, "")
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["lat"], 31.37762, places=4)
        self.assertEqual(rows[0]["region"], "")

    def test_rate_limited_reports_error_without_wrong_fallback(self):
        # 629 = Nominatim 限流。此时**不能**兜底成 Open-Meteo 的单条结果，
        # 否则「信阳」会静默变成山东的同名村，用户看到的就是错的温度。
        client = _Client(nominatim=[], open_meteo={"results": [
            {"latitude": 35.6327, "longitude": 119.6929, "name": "信阳",
             "country_code": "CN", "feature_code": "PPL", "id": 9},
        ]}, nomi_status=629)
        rows, err = GeocodeTests._svc(self, client)._candidates("信阳")
        self.assertEqual(err, "限流")
        self.assertEqual(rows, [])

    def test_successful_result_is_cached(self):
        client = _Client(nominatim=_NOMI_KUNSHAN)
        svc = GeocodeTests._svc(self, client)
        svc._candidates("昆山")
        n = len(client.calls)
        rows, err = svc._candidates("昆山")
        self.assertEqual(len(client.calls), n)      # 第二次不再打网络
        self.assertEqual(rows[0]["name"], "昆山市")


class PhotonTests(unittest.TestCase):
    """Photon 是主源：不受 Nominatim 那种 1 req/s 的硬限流，返回里直接带中文名。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, weather={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def test_photon_row_is_flattened_like_nominatim(self):
        f = _feat("昆山市", 31.3869323, 120.9764683, district="昆山市",
                  city="苏州市", state="江苏省")
        row = _photon_row(f)
        self.assertEqual(row["name"], "昆山市")
        self.assertEqual(row["addresstype"], "city")
        self.assertEqual(row["address"]["country_code"], "cn")
        self.assertEqual(row["display_name"], "昆山市, 苏州市, 江苏省, 中国")

    def test_peaks_and_stations_are_not_cities(self):
        peak = _photon_row(_feat("昆山", 31.1723458, 118.91976,
                                 osm_key="natural", osm_value="peak", type="other"))
        st = _photon_row(_feat("信阳", 32.130793, 114.0773267,
                               osm_key="railway", osm_value="station", type="house"))
        self.assertEqual(peak["addresstype"], "peak")
        self.assertEqual(st["addresstype"], "station")
        self.assertEqual(_geo_key(peak)[0], 1)       # 非城市类别垫底
        self.assertEqual(_geo_key(st)[0], 1)

    def test_photon_prefers_admin_area_with_extent(self):
        # 同为 place/city 时，带边界的行政区比点状 POI 更可信
        a = _photon_row(_feat("信阳市", 32.1462, 114.0852, extent=[0, 1, 2, 3]))
        b = _photon_row(_feat("信阳市", 32.0, 114.0))
        self.assertLess(_geo_key(a), _geo_key(b))

    def test_photon_is_queried_first_with_place_filter(self):
        client = _Client(nominatim=_NOMI_KUNSHAN,
                         photon=[_feat("昆山市", 31.3869323, 120.9764683, city="苏州市",
                                       state="江苏省")])
        rows, err = GeocodeTests._svc(self, client)._candidates("昆山")
        self.assertEqual(err, "")
        url, params, headers = client.photon_calls()[0]
        self.assertIn("photon", url)
        self.assertEqual(params["osm_tag"], "place")   # 挡掉车站 / 商场 / 机场
        self.assertEqual(params["limit"], 10)
        self.assertTrue(headers.get("User-Agent"))
        self.assertEqual(rows[0]["lat"], 31.3869)
        self.assertEqual(client.nomi_calls(), [])      # 主源命中就不打备用源

    def test_falls_back_to_nominatim_when_photon_overloaded(self):
        # Photon 过载时给 503
        client = _Client(nominatim=_NOMI_KUNSHAN, photon_status=503)
        rows, err = GeocodeTests._svc(self, client)._candidates("昆山")
        self.assertEqual(err, "")
        self.assertEqual(rows[0]["name"], "昆山市")
        self.assertTrue(client.nomi_calls())

    def test_photon_xinyang_keeps_henan_city(self):
        # 真实响应裁剪版：河南信阳市（place/city）必须排在山东同名村前面
        client = _Client(photon=[
            _feat("信阳", 32.130793, 114.0773267, osm_key="railway",
                  osm_value="station", type="house", city="信阳市", state="河南省"),
            _feat("信阳市", 32.1462, 114.0852, city=None, state="河南省",
                  extent=[114.0, 32.2, 114.4, 32.0]),
            _feat("信阳", 35.6338, 119.6902, osm_value="village", type="district",
                  city="青岛市", state="山东省"),
        ])
        rows, err = GeocodeTests._svc(self, client)._candidates("信阳")
        self.assertEqual(err, "")
        self.assertEqual(rows[0]["name"], "信阳市")
        self.assertAlmostEqual(rows[0]["lat"], 32.1462, places=3)


class SearchCandidatesTests(unittest.TestCase):
    """search_candidates 是异步的，回调经信号回主线程；用序号丢弃过期结果。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, weather={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def _wait(self, ticks=200):
        for _ in range(ticks):
            self.app.processEvents()
            self.app.thread().msleep(20)

    def test_emits_rows_for_latest_query(self):
        svc = GeocodeTests._svc(self, _Client(nominatim=_NOMI_KUNSHAN))
        got = []
        svc.candidates.connect(lambda seq, q, rows: got.append((seq, q, rows)))
        svc.search_candidates("昆山")
        self._wait()
        self.assertTrue(got, "没有回调")
        seq, q, rows = got[-1]
        self.assertEqual(q, "昆山")
        self.assertEqual(rows[0]["name"], "昆山市")

    def test_stale_result_is_dropped(self):
        svc = GeocodeTests._svc(self, _Client(nominatim=_NOMI_KUNSHAN))
        got = []
        svc.candidates.connect(lambda seq, q, rows: got.append(seq))
        svc.search_candidates("昆山")      # seq 1
        svc.search_candidates("上海")      # seq 2，seq 1 的结果应当被丢弃
        self._wait()
        self.assertIn(2, got)
        self.assertNotIn(1, got)

    def test_empty_query_emits_empty_without_request(self):
        client = _Client(nominatim=_NOMI_KUNSHAN)
        svc = GeocodeTests._svc(self, client)
        got = []
        svc.candidates.connect(lambda seq, q, rows: got.append((q, rows)))
        svc.search_candidates("  ")
        self.assertEqual(got, [("", [])])          # query 先 strip 再回传
        self.assertEqual(client.calls, [])


class AddPlaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, weather={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def _svc(self):
        svc = GeocodeTests._svc(self, _Client(nominatim=[]))
        svc.refresh = lambda: None          # 别真去发网络请求
        return svc

    def test_appends_exact_coordinates(self):
        svc = self._svc()
        got = []
        svc.city_added.connect(lambda ok, t: got.append((ok, t)))
        svc.add_place("昆山市", 31.3869, 120.9765, "CN")
        self.assertTrue(got[0][0], got)
        self.assertEqual(got[0][1], "已添加 昆山市")
        city = cfg.get("weather.cities")[-1]
        self.assertAlmostEqual(city["lat"], 31.3869)
        self.assertEqual(city["country"], "CN")

    def test_same_place_is_rejected(self):
        cfg.set("weather.cities", [{"name": "昆山", "lat": 31.3869, "lon": 120.9765}], save=False)
        svc = self._svc()
        got = []
        svc.city_added.connect(lambda ok, t: got.append((ok, t)))
        svc.add_place("昆山市", 31.38695, 120.97655, "CN")   # 差 0.00005°，同一座城
        self.assertFalse(got[0][0])
        self.assertIn("已经在列表里", got[0][1])
        self.assertEqual(len(cfg.get("weather.cities")), 1)

    def test_different_place_with_same_name_is_allowed(self):
        cfg.set("weather.cities", [{"name": "昆山", "lat": 31.3869, "lon": 120.9765}], save=False)
        svc = self._svc()
        got = []
        svc.city_added.connect(lambda ok, t: got.append(ok))
        svc.add_place("昆山", 32.5, 118.0, "CN")
        self.assertTrue(got[0])
        self.assertEqual(len(cfg.get("weather.cities")), 2)


class WeatherPageCandidateTests(unittest.TestCase):
    """回归：输入城市名后候选面板必须真的出现，不能永远停在「正在查找」。

    曾经的 bug：页面拿 service 回调里的 seq 和自己的计数器比，两套序号
    永远不会相等，结果全被丢弃 —— 界面就一直挂着「正在查找」。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        for o in (patch.dict(cfg.data, weather={}), patch.object(cfg, "save")):
            o.start()
            self.addCleanup(o.stop)

    def _page(self, client):
        from types import SimpleNamespace

        from floatisle.ui.pages.info import WeatherPage

        svc = WeatherService()
        svc._client = client
        svc.refresh = lambda: None
        page = WeatherPage(SimpleNamespace(weather=svc, island=None, actions=None))
        self.addCleanup(page.deleteLater)
        self.addCleanup(svc.deleteLater)
        page.show()
        self.app.processEvents()
        page._start_add()
        self.app.processEvents()
        return page

    def _pump(self, ok, ticks=300):
        for _ in range(ticks):
            self.app.processEvents()
            self.app.thread().msleep(20)
            if ok():
                return True
        return False

    def test_candidates_reach_the_panel(self):
        page = self._page(_Client(photon=[
            _feat("信阳市", 32.1462, 114.0852, city=None, state="河南省"),
        ]))
        page.add_edit.setText("信阳")
        got = self._pump(lambda: page._cand.isVisible() and bool(page._cand.items))
        self.assertTrue(got, f"候选没出现，msg={page.msg.text()!r}")
        self.assertEqual(page._cand.items[0]["name"], "信阳市")
        self.assertEqual(page.msg.text(), "")      # 「正在查找」已清掉
        self.assertEqual(page._cand_q, "")         # 没有再挂着待回结果

    def test_stale_query_is_dropped(self):
        page = self._page(_Client(photon=[_feat("昆山市", 31.3869, 120.9765)]))
        page.add_edit.setText("昆山")
        # 结果还没回来就换词：旧结果不能覆盖新的查询状态
        page._cand_q = "别的词"
        page.ctx.weather.candidates.emit(999, "昆山", [{"name": "昆山市"}], "")
        self.assertFalse(page._cand.isVisible() and page._cand.items)
        self.assertEqual(page._cand_q, "别的词")

    def test_timeout_clears_pending_state(self):
        page = self._page(_Client(photon=[]))
        page._cand_q = "信阳"
        page.msg.setText("正在查找 信阳…")
        page._cand_timeout()
        self.assertEqual(page._cand_q, "")
        self.assertEqual(page.msg.text(), "")
        self.assertTrue(page._cand.isVisible())     # 面板换成提示，不是空白
        self.assertIn("没有响应", page._cand.hint)


class CandidatePanelColorTests(unittest.TestCase):
    """候选面板的底色必须按主题算出来，绝不能退化成不透明纯黑。

    曾经的 bug：`QtGui.QColor(theme.menu_qss()[0])` —— 色板里存的是 CSS 写法
    `rgba(248,248,250,245)`，而 QColor 不认 rgba()，解析失败静默返回
    `(0,0,0,255)`。浅色主题下文字本身是 `#14161c`，面板就成了黑底黑字。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self._was = theme.mode
        self.addCleanup(theme.set_mode, self._was)

    def test_rgba_string_is_parsed(self):
        c = css_color("rgba(248,248,250,245)")
        self.assertTrue(c.isValid())
        self.assertEqual(c.getRgb(), (248, 248, 250, 245))

    def test_rgb_and_hex_and_named(self):
        self.assertEqual(css_color("rgb(1,2,3)").getRgb(), (1, 2, 3, 255))
        self.assertEqual(css_color("#14161c").getRgb(), (20, 22, 28, 255))
        self.assertEqual(css_color("white").getRgb(), (255, 255, 255, 255))

    def test_bad_string_falls_back_instead_of_black(self):
        c = css_color("bogus", "#1c1c20")
        self.assertEqual(c.getRgb(), (28, 28, 32, 255))

    def test_panel_background_follows_theme(self):
        from floatisle.ui.pages.info import CandidateList

        items = [{"name": "苏州市", "label": "苏州市", "region": "江苏省"}]
        for mode in ("light", "dark", "rouge", "sky"):
            with self.subTest(mode=mode):
                theme.set_mode(mode)
                panel = CandidateList()
                self.addCleanup(panel.deleteLater)
                panel.set_items(items)
                img = panel.grab().toImage()
                px = img.pixelColor(panel.width() - 6, 6)   # 右侧留白，避开文字与 hover
                self.assertGreater(px.alpha(), 200, f"{mode}: 面板必须是不透的实心卡片")
                css = theme.menu_qss()[0]
                self.assertTrue(css.startswith("rgba("), f"{mode}: 色板格式变了？{css}")
                # 实测像素必须贴着色板给的颜色（允许 2 级抗锯齿误差）。
                # 这条同时挡两类错：退化成纯黑兜底（见 CAND-01），以及根本没画上底色。
                want = css_color(css)
                for got, exp, name in ((px.red(), want.red(), "r"),
                                       (px.green(), want.green(), "g"),
                                       (px.blue(), want.blue(), "b")):
                    self.assertLessEqual(abs(got - exp), 2,
                                         f"{mode}: {name} 实测 {px.getRgb()} vs 色板 {css}")
                if not theme.dark:
                    self.assertGreater(px.lightness(), 150, f"{mode}: {px.getRgb()}")


if __name__ == "__main__":
    unittest.main()
