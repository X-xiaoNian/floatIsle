# -*- coding: utf-8 -*-
"""天气：默认用 Open-Meteo（免费、无需 Key）；填了 weather.api_key 则改用 OpenWeatherMap。

信号 updated(dict):
  {ok, error, city, temp, feels_like, desc, icon('10d'), humidity, wind, sunrise, sunset(epoch),
   hourly: [{time, temp, icon, pop}] 接下来 8 个 3 小时步长,
   daily:  [{date('YYYY-MM-DD'), min, max, icon}] 接下来最多 5 天（按城市当地日期聚合）,
   time(epoch 获取时间)}

图标：
  fluent_icon(code)   -> Segoe Fluent Icons 字形。Fluent 字体里只有 3 个天气相关字形（已在本机字体中逐一
                         渲染核对，官方列表中没有雨/雪/雷等）：E706 Brightness(太阳) / E708 QuietHours(月亮) /
                         E753 Cloud(云)。所以只能区分 晴(日)/晴(夜)/其它=云。
  weather_glyph(code) -> (字符, 字体族) 更细的映射：雨、雪、雷、雾等用 "Segoe UI Symbol" 的单色天气符号
                         （U+2600 ☀、U+2601 ☁、U+1F324 🌤、U+1F327 🌧、U+1F326 🌦、U+1F329 🌩、U+2744 ❄、U+1F32B 🌫，
                         均在本机 Segoe UI Symbol 中以单色渲染核对过）；晴夜用 Fluent 的月亮 E708
                         （Segoe UI Symbol 无单色月亮，会回落到彩色 emoji）。
"""
from __future__ import annotations

import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import httpx
from PySide6 import QtCore

from floatisle.core import crash
from floatisle.core.bg import run_bg, ui
from floatisle.core.config import cfg

API = "https://api.openweathermap.org/data/2.5"
OM_API = "https://api.open-meteo.com/v1/forecast"
OM_GEO = "https://geocoding-api.open-meteo.com/v1/search"
NOMI = "https://nominatim.openstreetmap.org/search"
PHOTON = "https://photon.komoot.io/api/"          # 主源：无严格限流、带中文名
GEO_UA = "FloatIsle/1.2 (+weather geocoding)"      # Nominatim 拒绝无 UA 的请求

# Open-Meteo 的 geocoding 只按「同名点」返回，中文小地名歧义极大：查「昆山」的
# 第一条是福建尤溪的昆山村（海拔 329 m），比江苏昆山市低了整整 5.5 °C。所以城市名
# 先走 OSM Nominatim，用 place_rank 把行政中心排到前面，同名的村 / 山 / 河 / 火车站垫底。
_CITY_KINDS = ("city", "town", "municipality", "county", "state", "province",
               "administrative", "region")


def _geo_key(g: dict) -> tuple:
    """Nominatim 结果的排序键（升序）。越小越像用户想查的那座城。"""
    rank = int(g.get("place_rank") or 30)
    return (0 if _geo_kind(g) in _CITY_KINDS else 1, rank, -float(g.get("importance") or 0.0))


def _geo_kind(g: dict) -> str:
    return str(g.get("addresstype") or g.get("type") or "")


class RateLimited(Exception):
    """Nominatim 限流（HTTP 429 / 629）。缓存里没答案时必须让用户知道是「稍后再试」。"""



# 候选条目的类型后缀：让「昆山」「昆山（村）」「昆山（山峰）」在列表里一眼分得开。
# 名字本身已经带行政后缀（昆山市 / 朝阳区 / 昆山镇）时不再追加，避免「昆山市（市）」。
_ADMIN_TAIL = ("市", "区", "县", "镇", "乡", "村", "旗", "盟", "州")
_KIND_CN = {
    "city": "市", "town": "镇", "municipality": "直辖市", "county": "县",
    "state": "省级", "province": "省", "region": "地区", "district": "区",
    "suburb": "街道", "village": "村", "hamlet": "村", "neighbourhood": "小区",
    "peak": "山峰", "railway": "车站", "station": "车站", "river": "河流",
    "water": "水域", "island": "岛", "administrative": "行政区",
}


def _photon_kind(p: dict) -> str:
    """Photon 的 osm_key/osm_value -> 与 Nominatim addresstype 同名的类别。"""
    key = str(p.get("osm_key") or "")
    val = str(p.get("osm_value") or "")
    if key == "place":
        return {"city": "city", "town": "town", "region": "region", "state": "state",
                "county": "county", "village": "village", "hamlet": "hamlet",
                "suburb": "suburb", "locality": "neighbourhood",
                "municipality": "municipality", "district": "district"}.get(val, val or "place")
    if key == "natural" and val == "peak":
        return "peak"
    if key in ("railway", "building") and val in ("station", "train_station", "halt"):
        return "station"
    if key == "waterway":
        return "river"
    if key == "aeroway":
        return "aerodrome"
    return f"{key}:{val}" if key else ""


def _photon_row(f: dict) -> dict:
    """把一条 Photon feature 摊平成与 Nominatim 结果同构的 dict。

    这样 _geo_key() / _candidate() 一套排序和标签逻辑两个源共用，不必各写一遍。
    """
    p = f.get("properties") or {}
    co = (f.get("geometry") or {}).get("coordinates") or []
    if len(co) < 2:
        return {}
    kind = _photon_kind(p)
    # display_name 由小到大拼接，和 Nominatim 一致；重复段（区/市同名）去掉
    segs = [p.get("name"), p.get("district"), p.get("city"), p.get("county"),
            p.get("state"), p.get("country")]
    parts = list(dict.fromkeys(str(s).strip() for s in segs if s))
    return {
        "lat": co[1], "lon": co[0],
        "name": str(p.get("name") or "").strip(),
        "addresstype": kind,
        "place_rank": 12 if kind in ("city", "municipality") else 16,
        # Photon 没有 importance：有边界的行政区（带 extent）更可信，排在点状 POI 前面
        "importance": 0.6 if p.get("extent") else 0.3,
        "display_name": ", ".join(parts),
        "address": {"country": str(p.get("country") or ""),
                    "country_code": str(p.get("countrycode") or "").lower()},
    }


def _region_of(parts: list[str], country: str) -> str:
    """从 display_name 的上级段里挑出「地级市 + 省」两项，用于区分同名地。

    Nominatim 的段顺序由小到大（朝阳区, 长春市, 绿园区, 吉林省, 中国），直接取末两段
    会拿到「绿园区, 吉林省」，丢掉了真正能区分同名区的长春市。这里按行政级别筛：
    省 / 自治区算省级，市 / 州 / 盟 / 地区算地级。都不匹配（如「臺灣」）就退回末两段。
    """
    up = list(dict.fromkeys(p for p in parts if p and p != country and not p.isdigit()))
    prov = ""
    city = ""
    for seg in reversed(up):
        if not prov and (seg.endswith("省") or seg.endswith("自治区")):
            prov = seg
        elif not city and seg.endswith(("市", "州", "盟", "地区")):
            city = seg
        if prov and city:
            break
    if city or prov:
        return ", ".join(x for x in (city, prov) if x)
    return ", ".join(up[-2:])


def _candidate(g: dict) -> dict:
    """把一条 Nominatim 结果整理成候选条目：名称 + 上级行政区，够用来区分同名地。"""
    addr = g.get("address") or {}
    parts = [p.strip() for p in str(g.get("display_name") or "").split(",")]
    country = str(addr.get("country") or "")
    name = str(g.get("name") or (parts[0] if parts else "")).strip()
    region = _region_of(parts[1:], country)
    kind = _geo_kind(g)
    suffix = "" if name.endswith(_ADMIN_TAIL) else _KIND_CN.get(kind, kind)
    return {
        "name": name or (parts[0] if parts else ""),
        "label": f"{name}（{suffix}）" if suffix else name,
        "region": region,
        "lat": round(float(g["lat"]), 4),
        "lon": round(float(g["lon"]), 4),
        "country": str(addr.get("country_code") or "").upper(),
        "kind": kind,
        "approx": kind not in _CITY_KINDS,
    }

# WMO 天气代码 -> (中文描述, OpenWeather 图标前缀)；图标前缀复用现有的字形映射
_WMO = {
    0: ("晴", "01"), 1: ("晴间多云", "02"), 2: ("多云", "03"), 3: ("阴", "04"),
    45: ("雾", "50"), 48: ("雾凇", "50"),
    51: ("小毛毛雨", "09"), 53: ("毛毛雨", "09"), 55: ("大毛毛雨", "09"), 56: ("冻毛毛雨", "09"), 57: ("冻毛毛雨", "09"),
    61: ("小雨", "10"), 63: ("中雨", "10"), 65: ("大雨", "10"), 66: ("冻雨", "13"), 67: ("冻雨", "13"),
    71: ("小雪", "13"), 73: ("中雪", "13"), 75: ("大雪", "13"), 77: ("雪粒", "13"),
    80: ("阵雨", "09"), 81: ("阵雨", "09"), 82: ("强阵雨", "09"), 85: ("阵雪", "13"), 86: ("强阵雪", "13"),
    95: ("雷暴", "11"), 96: ("雷暴伴冰雹", "11"), 99: ("雷暴伴冰雹", "11"),
}


def _wmo(code, day=True) -> tuple[str, str]:
    desc, base = _WMO.get(int(code or 0), ("", "03"))
    return desc, base + ("d" if day else "n")


def parse_open_meteo(j: dict) -> dict:
    """Open-Meteo /v1/forecast（timeformat=unixtime）-> 与 parse() 相同结构。"""
    cur = j.get("current") or {}
    daily = j.get("daily") or {}
    hourly = j.get("hourly") or {}
    tz_off = int(j.get("utc_offset_seconds") or 0)
    desc, icon = _wmo(cur.get("weather_code"), bool(cur.get("is_day", 1)))
    d0 = lambda k: (daily.get(k) or [None])[0]  # noqa: E731
    out = {
        "ok": True, "error": "", "city": "",
        "temp": cur.get("temperature_2m"), "feels_like": cur.get("apparent_temperature"),
        "desc": desc, "icon": icon, "humidity": cur.get("relative_humidity_2m"),
        "wind": cur.get("wind_speed_10m"), "wind_deg": cur.get("wind_direction_10m"),
        "sunrise": d0("sunrise"), "sunset": d0("sunset"),
        "pressure": cur.get("pressure_msl"), "visibility": cur.get("visibility"),
        "clouds": cur.get("cloud_cover"),
        "temp_min": d0("temperature_2m_min"), "temp_max": d0("temperature_2m_max"),
        "tz_offset": tz_off, "hourly": [], "daily": [], "time": time.time(),
    }
    now = time.time()
    times = hourly.get("time") or []
    start = next((i for i, t in enumerate(times) if t >= now - 1800), 0)
    for i in range(start + 1, min(len(times), start + 1 + 24), 3):        # 从下一个整点起，3 小时一格
        hd, hicon = _wmo((hourly.get("weather_code") or [0])[i], bool((hourly.get("is_day") or [1] * len(times))[i]))
        pop = (hourly.get("precipitation_probability") or [0] * len(times))[i] or 0
        out["hourly"].append({"time": times[i], "temp": (hourly.get("temperature_2m") or [None])[i],
                              "icon": hicon, "pop": float(pop) / 100.0})
    tz = timezone(timedelta(seconds=tz_off))
    for i, t in enumerate((daily.get("time") or [])[:5]):
        _, dicon = _wmo((daily.get("weather_code") or [0])[i], True)
        out["daily"].append({"date": datetime.fromtimestamp(int(t), tz).strftime("%Y-%m-%d"),
                             "min": (daily.get("temperature_2m_min") or [None])[i],
                             "max": (daily.get("temperature_2m_max") or [None])[i], "icon": dicon})
    return out
NO_KEY_MSG = "未设置 OpenWeather API Key（config.json → weather.api_key）"

FLUENT_FONT = "Segoe Fluent Icons"
SYMBOL_FONT = "Segoe UI Symbol"
G_SUN = "\uE706"     # Brightness
G_MOON = "\uE708"    # QuietHours（月牙）
G_CLOUD = "\uE753"   # Cloud


def fluent_icon(owm_code: str) -> str:
    """OWM 图标代码（如 '10d'）-> Segoe Fluent Icons 字形（只有 日/月/云 三种）。"""
    c = str(owm_code or "")
    if c.startswith("01"):
        return G_MOON if c.endswith("n") else G_SUN
    return G_CLOUD


_SYMBOL = {
    "01d": ("\u2600", SYMBOL_FONT),        # ☀
    "01n": (G_MOON, FLUENT_FONT),
    "02d": ("\U0001F324", SYMBOL_FONT),    # 🌤 少云
    "02n": ("\u2601", SYMBOL_FONT),
    "03": ("\u2601", SYMBOL_FONT),         # ☁
    "04": ("\u2601", SYMBOL_FONT),
    "09": ("\U0001F327", SYMBOL_FONT),     # 🌧 阵雨
    "10d": ("\U0001F326", SYMBOL_FONT),    # 🌦 晴间雨
    "10n": ("\U0001F327", SYMBOL_FONT),
    "11": ("\U0001F329", SYMBOL_FONT),     # 🌩 雷
    "13": ("\u2744", SYMBOL_FONT),         # ❄
    "50": ("\U0001F32B", SYMBOL_FONT),     # 🌫 雾/霾
}


def weather_glyph(owm_code: str) -> tuple[str, str]:
    """OWM 图标代码 -> (字符, 字体族)。"""
    c = str(owm_code or "")
    return _SYMBOL.get(c) or _SYMBOL.get(c[:2]) or (G_CLOUD, FLUENT_FONT)


def _icon_rank(icon: str) -> int:
    """聚合一天的图标时，优先显示"更坏"的天气。"""
    order = {"11": 7, "13": 6, "09": 5, "10": 5, "50": 3, "04": 2, "03": 2, "02": 1, "01": 0}
    return order.get(str(icon)[:2], 0)


def parse(cur: dict, fc: dict | None) -> dict:
    """把 /weather 与 /forecast 的 JSON 解析成 updated 信号的载荷。"""
    w = (cur.get("weather") or [{}])[0]
    main = cur.get("main") or {}
    sys_ = cur.get("sys") or {}
    out = {
        "ok": True, "error": "",
        "city": cur.get("name") or "",
        "temp": main.get("temp"),
        "feels_like": main.get("feels_like"),
        "desc": w.get("description") or w.get("main") or "",
        "icon": w.get("icon") or "",
        "humidity": main.get("humidity"),
        "wind": (cur.get("wind") or {}).get("speed"),
        "sunrise": sys_.get("sunrise"),
        "sunset": sys_.get("sunset"),
        "pressure": main.get("pressure"),
        "visibility": cur.get("visibility"),
        "clouds": (cur.get("clouds") or {}).get("all"),
        "wind_deg": (cur.get("wind") or {}).get("deg"),
        "temp_min": main.get("temp_min"),
        "temp_max": main.get("temp_max"),
        "tz_offset": int(cur.get("timezone") or 0),
        "hourly": [], "daily": [],
        "time": time.time(),
    }
    if not fc:
        return out
    tz_off = int((fc.get("city") or {}).get("timezone", cur.get("timezone", 0)) or 0)
    tz = timezone(timedelta(seconds=tz_off))
    items = fc.get("list") or []
    for it in items[:8]:
        out["hourly"].append({
            "time": it.get("dt"),
            "temp": (it.get("main") or {}).get("temp"),
            "icon": ((it.get("weather") or [{}])[0]).get("icon", ""),
            "pop": float(it.get("pop") or 0.0),
        })
    days: dict[str, dict] = defaultdict(lambda: {"min": None, "max": None, "icons": []})
    order: list[str] = []
    for it in items:
        dt = it.get("dt")
        if dt is None:
            continue
        local = datetime.fromtimestamp(int(dt), tz)
        key = local.strftime("%Y-%m-%d")
        if key not in days:
            order.append(key)
        d = days[key]
        m = it.get("main") or {}
        lo, hi = m.get("temp_min", m.get("temp")), m.get("temp_max", m.get("temp"))
        if lo is not None:
            d["min"] = lo if d["min"] is None else min(d["min"], lo)
        if hi is not None:
            d["max"] = hi if d["max"] is None else max(d["max"], hi)
        icon = ((it.get("weather") or [{}])[0]).get("icon", "")
        if icon and 6 <= local.hour <= 21:  # 白天时段决定当天图标
            d["icons"].append(icon)
        elif icon and not d["icons"]:
            d["icons"].append(icon)
    # 当前天气里的 temp_min / temp_max 只是「此刻城市内各观测点的差异」，不是全天最低最高；
    # 预报里今天又只剩还没过去的时段。两者合起来作为今天的最低 / 最高，左侧和右侧「今天」用同一组数。
    today = datetime.now(tz).strftime("%Y-%m-%d")
    if today in days:
        d = days[today]
        for v in (out["temp"], out["temp_min"], out["temp_max"]):
            if v is not None:
                d["min"] = v if d["min"] is None else min(d["min"], v)
                d["max"] = v if d["max"] is None else max(d["max"], v)
        out["temp_min"], out["temp_max"] = d["min"], d["max"]
    for key in order[:5]:
        d = days[key]
        icons = d["icons"]
        icon = ""
        if icons:
            cnt = Counter(i[:2] for i in icons)
            # 最常见的；若有降水/雷暴出现 2 次以上，则显示更坏的那种
            common = cnt.most_common(1)[0][0]
            worst = max(cnt, key=lambda k: (_icon_rank(k), cnt[k]))
            pick = worst if _icon_rank(worst) >= 5 and cnt[worst] >= 2 else common
            icon = pick + "d"
        out["daily"].append({"date": key, "min": d["min"], "max": d["max"], "icon": icon})
    # 当前天气补充当地时区偏移（UI 显示日出日落可用）
    out["tz_offset"] = tz_off
    return out


class WeatherService(QtCore.QObject):
    """多城市天气。cities_updated(list) 每个城市一份 parse() 结果（含 name / index）；
    updated(dict) 只发第一个城市（灵动岛收起态显示它）。"""
    updated = QtCore.Signal(dict)
    cities_updated = QtCore.Signal(list)
    city_added = QtCore.Signal(bool, str)      # 成功?, 提示
    candidates = QtCore.Signal(int, str, list, str)  # 请求序号, 查询词, 候选列表, 失败原因

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)
        self._client = httpx.Client(timeout=httpx.Timeout(12.0, connect=6.0), follow_redirects=True)
        self._busy = False
        self._again = False
        self._seq = 0                      # 候选查询的序号，用来丢弃过期结果
        self._geo_lock = threading.Lock()  # Nominatim 要求 ≤1 req/s，所有查地点的请求串行
        self._geo_prev = 0.0               # 上一次查地点的时刻（time.monotonic）
        self._geo_cache: dict[str, tuple[list[dict], str]] = {}   # 查询词 -> (候选, 错误)
        self._om_cache: dict[str, dict] = {}                      # 查询词 -> Open-Meteo 兜底结果
        self.last: dict = {}
        self.cities_data: list[dict] = []
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.refresh)

    # ---------- 城市列表 ----------
    def cities(self) -> list[dict]:
        cs = cfg.get("weather.cities")
        if isinstance(cs, list) and cs:
            return [dict(c) for c in cs if isinstance(c, dict)]
        lat, lon = cfg.get("weather.lat"), cfg.get("weather.lon")
        c = {"name": cfg.get("weather.city") or "Shanghai"}
        if lat not in (None, "") and lon not in (None, ""):
            c.update(lat=lat, lon=lon)
        return [c]

    def _save(self, cs: list[dict]):
        cfg.set("weather.cities", cs)

    def remove_city(self, i: int):
        cs = self.cities()
        if 0 <= i < len(cs) and len(cs) > 1:
            cs.pop(i)
            self._save(cs)
            if 0 <= i < len(self.cities_data):
                self.cities_data.pop(i)
            self._publish()

    def make_default(self, i: int):
        cs = self.cities()
        if 0 < i < len(cs):
            cs.insert(0, cs.pop(i))
            self._save(cs)
            if i < len(self.cities_data):
                self.cities_data.insert(0, self.cities_data.pop(i))
            self._publish()

    def relocate(self, i: int):
        """重新定位第 i 个城市：按它存的 name 再查一次地理编码，覆盖 lat/lon。

        老版本的 Open-Meteo geocoding 会把「昆山」解析到福建尤溪的昆山村
        （25.74, 117.94，海拔 329 m），温度比江苏昆山市高一大截。这里让用户
        右键就能就地修正，不必删掉城市重加。
        """
        cs = self.cities()
        if not (0 <= i < len(cs)):
            return
        name = str(cs[i].get("name") or "").strip()
        if not name:
            self.city_added.emit(False, "这座城市没有名字，无法重新定位")
            return
        old = (cs[i].get("lat"), cs[i].get("lon"))

        def work():
            return self._geocode(name)

        def done(g):
            if not g:
                self.city_added.emit(False, f"找不到城市：{name}（可试试英文名）")
                return
            cs2 = self.cities()
            if not (0 <= i < len(cs2)):
                return
            cs2[i]["lat"] = round(g["lat"], 4)
            cs2[i]["lon"] = round(g["lon"], 4)
            cs2[i]["country"] = g.get("country", "") or cs2[i].get("country", "")
            self._save(cs2)
            label = (g.get("label") or "").strip()
            hint = f"（{label}）" if label and label != name else ""
            moved = ""
            if old[0] is not None and old[1] is not None:
                d = (((float(old[0]) - g["lat"]) ** 2 + (float(old[1]) - g["lon"]) ** 2) ** 0.5)
                if d >= 0.05:
                    moved = f"，坐标移动 {d:.2f}°"
            self.city_added.emit(True, f"已重新定位 {name}{hint}{moved}")
            self.refresh()

        def fail(e):
            self.city_added.emit(False, "定位失败：" + self._friendly(e))

        run_bg(work, on_done=done, on_error=fail)

    def search_candidates(self, query: str):
        """按关键词查候选地点，结果经 candidates 信号回来（后台线程 + 主线程投递）。

        只查不写：用户从列表里点中哪一条，才由 add_place() 落库。这样「昆山」出来
        的昆山市 / 昆山镇 / 昆山村 / 昆山(山峰) 能由用户自己认，不再靠代码猜。
        """
        query = (query or "").strip()
        self._seq += 1
        seq = self._seq
        if not query:
            self.candidates.emit(seq, query, [], "")
            return

        def work():
            return self._candidates(query)

        def done(res):
            if seq == self._seq:            # 期间又查了新词，丢弃这次结果
                rows, err = res
                self.candidates.emit(seq, query, rows, err)

        def fail(e):
            crash.warn(f"候选查询失败 {query}: {type(e).__name__}: {str(e)[:80]}")
            if seq == self._seq:
                self.candidates.emit(seq, query, [], "网络")

        run_bg(work, on_done=done, on_error=fail)

    def _photon_get(self, query: str) -> list[dict]:
        """Photon（komoot 的 OSM 地理编码）：无严格限流，返回结构里直接带中文名。

        `osm_tag=place` 只留行政地名，把火车站 / 商场 / 机场这些同名 POI 挡掉——
        这正是「信阳」被解析到山东同名村、「昆山」被解析到车站的原因。
        """
        r = self._client.get(PHOTON, params={
            "q": query, "limit": 10, "osm_tag": "place",
        }, headers={"User-Agent": GEO_UA})
        if r.status_code in (429, 503):          # Photon 过载时给 503
            raise RateLimited(f"HTTP {r.status_code}")
        r.raise_for_status()
        feats = (r.json() or {}).get("features") or []
        rows = [_photon_row(f) for f in feats if isinstance(f, dict)]
        return [g for g in rows if g.get("lat") is not None and g.get("lon") is not None]

    def _nomi_get(self, query: str) -> list[dict]:
        """查一次 Nominatim。串行 + ≥1.1 s 间隔（官方政策：绝对上限 1 req/s）。

        并发几个请求、或用户连续敲字，都会立刻吃 429/629；串行化以后单次最多慢 1.1 s，
        换来的是不再被限流。
        """
        with self._geo_lock:
            wait = 1.1 - (time.monotonic() - self._geo_prev)
            if wait > 0:
                time.sleep(wait)
            try:
                r = self._client.get(NOMI, params={
                    "q": query, "format": "jsonv2", "limit": 10,
                    "accept-language": "zh-CN", "addressdetails": 1,
                }, headers={"User-Agent": GEO_UA})
            finally:
                self._geo_prev = time.monotonic()
        if r.status_code in (429, 629):
            raise RateLimited(f"HTTP {r.status_code}")
        r.raise_for_status()
        try:
            js = r.json()
        except ValueError as e:                 # 限流时返回的是 HTML 错误页
            raise RateLimited(f"非 JSON 响应（HTTP {r.status_code}）") from e
        return [g for g in (js or []) if isinstance(g, dict) and g.get("lat") and g.get("lon")]

    def _geo_get(self, query: str) -> list[dict]:
        """查地点：先 Photon（不限流），空或被拒再走 Nominatim（限流严格）。

        Photon 过载（503）只是它自己不可用，不算全局限流，照常降级到 Nominatim。
        只有 Nominatim 也限流时，才让 RateLimited 冒到上层去提示用户。
        """
        try:
            rows = self._photon_get(query)
            if rows:
                return rows
        except Exception as e:  # noqa: BLE001
            crash.warn(f"Photon 查询失败 {query}: {type(e).__name__}: {str(e)[:80]}")
        return self._nomi_get(query)

    def _cached(self, query: str, fetch) -> tuple[list[dict], str]:
        """查一次并缓存 (候选, 错误)。同词重查不再打网络，限流期间也能回放上次的结果。"""
        hit = self._geo_cache.get(query)
        if hit is not None:
            return hit
        try:
            rows, err = fetch(), ""
        except RateLimited as e:
            crash.warn(f"地名声查到被限流，{query} 稍后再试：{e}")
            rows, err = [], "限流"
        except Exception as e:  # noqa: BLE001
            crash.warn(f"地图查询失败 {query}: {type(e).__name__}: {str(e)[:80]}")
            rows, err = [], "网络"
        if rows and not err:                    # 成功的才缓存，失败的下次还要再试
            if len(self._geo_cache) > 200:
                self._geo_cache.clear()
            self._geo_cache[query] = (rows, "")
        return rows, err

    def _candidates(self, query: str) -> tuple[list[dict], str]:
        """Nominatim 查一串候选（同一地名下的市 / 镇 / 村 / 山），按像城市的程度排序。

        返回 (候选, 错误)。错误非空时界面要提示原因——尤其是「限流」，
        这时候兜底出来的单条结果很可能是错的（「信阳」会给出山东的同名村）。
        """
        rows, err = self._cached(query, lambda: self._geo_get(query))
        out = []
        seen = set()
        for g in sorted(rows, key=_geo_key):
            c = _candidate(g)
            k = (c["name"], c["lat"], c["lon"])
            if k in seen:
                continue
            seen.add(k)
            out.append(c)
        if out:
            return out, err
        # Nominatim 真没结果（中文索引偶有缺口）才退回 Open-Meteo，只给一条。
        # 被限流时不要兜底 —— 那一条十有八九是错的同名小地名。
        if err:
            return [], err
        g = self._cached_open_meteo(query)
        if not g:
            return [], ""
        return [{"name": g.get("label") or query, "label": g.get("label") or query,
                 "region": "", "lat": round(g["lat"], 4), "lon": round(g["lon"], 4),
                 "country": g.get("country", ""), "kind": "", "approx": False}], ""

    def add_place(self, name: str, lat: float, lon: float, country: str = ""):
        """把用户在候选列表里选中的地点加进城市表。"""
        name = (name or "").strip()
        if not name:
            self.city_added.emit(False, "地点没有名字")
            return
        cs = self.cities()
        if any(abs(float(c.get("lat") or 0) - lat) < 0.01
               and abs(float(c.get("lon") or 0) - lon) < 0.01 for c in cs):
            self.city_added.emit(False, f"{name} 已经在列表里了")
            return
        cs.append({"name": name, "lat": round(float(lat), 4), "lon": round(float(lon), 4),
                   "country": country or ""})
        self._save(cs)
        self.city_added.emit(True, f"已添加 {name}")
        self.refresh()

    def add_city(self, query: str):
        query = (query or "").strip()
        key = str(cfg.get("weather.api_key") or "").strip()
        if not query:
            self.city_added.emit(False, "请输入城市名")
            return

        def geo():
            if not key:
                return self._geocode(query)
            r = self._client.get("https://api.openweathermap.org/geo/1.0/direct",
                                 params={"q": query, "limit": 1, "appid": key})
            r.raise_for_status()
            js = r.json()
            return js[0] if js else None

        def done(g):
            if not g:
                self.city_added.emit(False, f"找不到城市：{query}（可试试英文名）")
                return
            cs = self.cities()
            cs.append({"name": query, "lat": round(g["lat"], 4), "lon": round(g["lon"], 4),
                       "country": g.get("country", "")})
            self._save(cs)
            label = (g.get("label") or "").strip()
            where = f"（{label}）" if label and label != query else f"（{g.get('country', '')}）"
            if g.get("approx"):
                self.city_added.emit(True, f"已添加 {query}{where} —— 只匹配到小地名，"
                                           f"如果温度不对请换个写法（如「昆山 江苏」）")
            else:
                self.city_added.emit(True, f"已添加 {query}{where}")
            self.refresh()

        def fail(e):
            self.city_added.emit(False, "查询失败：" + self._friendly(e))

        run_bg(geo, on_done=done, on_error=fail)

    # ---------- 刷新 ----------
    def start(self):
        try:
            mins = max(5.0, float(cfg.get("weather.interval_min") or 15))
        except (TypeError, ValueError):
            mins = 15.0
        self._timer.start(int(mins * 60_000))
        self.refresh()

    def stop(self):
        self._timer.stop()

    def refresh(self):
        if self._busy:
            self._again = True
            return
        key = str(cfg.get("weather.api_key") or "").strip()      # 空 = 用 Open-Meteo
        self._busy = True
        run_bg(self._fetch_all, key, self.cities(), on_done=self._done, on_error=self._fail)

    def _params(self, key: str, c: dict) -> dict:
        p = {"appid": key, "units": cfg.get("weather.units") or "metric", "lang": cfg.get("weather.lang") or "zh_cn"}
        if c.get("lat") not in (None, "") and c.get("lon") not in (None, ""):
            p["lat"], p["lon"] = c["lat"], c["lon"]
        else:
            p["q"] = c.get("q") or c.get("name")
        return p

    def _geocode_nominatim(self, name: str) -> dict | None:
        """查最像「城市」的那条。失败 / 没结果返回 None。"""
        rows = self._geo_get(name)
        if not rows:
            return None
        g = min(rows, key=_geo_key)
        return {"lat": float(g["lat"]), "lon": float(g["lon"]),
                "country": str((g.get("address") or {}).get("country_code") or "").upper(),
                "label": (g.get("display_name") or "").split(",")[0],
                "approx": _geo_kind(g) not in _CITY_KINDS}

    def _geocode(self, name: str) -> dict | None:
        """城市名 -> {lat, lon, country, label}。先 Nominatim（按 place_rank 择优），
        拿不到再退回 Open-Meteo 的 geocoding。"""
        name = (name or "").strip()
        if not name:
            return None
        bare = name[:-1] if name.endswith(("市", "县", "区")) else name
        for q in dict.fromkeys([name, bare]):        # 去重且保序
            try:
                g = self._geocode_nominatim(q)
            except Exception as e:  # noqa: BLE001
                crash.warn(f"定位失败 {q}: {type(e).__name__}: {str(e)[:80]}")
                g = None
            if g:
                return g
        return self._geocode_open_meteo(name)

    def _geocode_open_meteo(self, name: str) -> dict | None:
        """Open-Meteo 地理编码（兜底）：同名点里优先行政中心 / 人口多的。"""
        r = self._client.get(OM_GEO, params={"name": name, "count": 10, "language": "zh", "format": "json"})
        r.raise_for_status()
        res = [g for g in (r.json().get("results") or []) if isinstance(g, dict)]

        def key(g: dict) -> tuple:
            fc = str(g.get("feature_code") or "")
            return (0 if fc.startswith("PPLA") or fc.startswith("PPLC") else 1,
                    -(int(g.get("population") or 0)),
                    int(g.get("id") or 0))

        if res:
            g = min(res, key=key)
            return {"lat": g["latitude"], "lon": g["longitude"],
                    "country": g.get("country_code", ""), "label": g.get("name", "")}
        # 中文查不到（Open-Meteo 的中文索引很稀，例如「常熟」直接 0 条）：让用户再试英文名
        return None

    def _cached_open_meteo(self, name: str) -> dict | None:
        """Open-Meteo 兜底查询也走缓存，避免同一词在候选与重新定位两处各打一次网络。"""
        hit = self._om_cache.get(name)
        if hit is not None:
            return hit or None
        try:
            g = self._geocode_open_meteo(name)
        except Exception as e:  # noqa: BLE001
            crash.warn(f"兜底地名查询失败 {name}: {type(e).__name__}: {str(e)[:80]}")
            return None
        if len(self._om_cache) > 200:
            self._om_cache.clear()
        self._om_cache[name] = g or {}
        return g

    def _fetch_open_meteo(self, c: dict) -> dict:
        lat, lon = c.get("lat"), c.get("lon")
        if lat in (None, "") or lon in (None, ""):
            g = self._geocode(c.get("q") or c.get("name") or "Shanghai")
            if not g:
                raise ValueError(f"找不到城市：{c.get('name')}")
            lat, lon = g["lat"], g["lon"]
        r = self._client.get(OM_API, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "timeformat": "unixtime",
            "wind_speed_unit": "ms", "forecast_days": 6,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,weather_code,"
                       "cloud_cover,pressure_msl,wind_speed_10m,wind_direction_10m,visibility",
            "hourly": "temperature_2m,weather_code,precipitation_probability,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset",
        })
        r.raise_for_status()
        d = parse_open_meteo(r.json())
        d["name"] = d["city"] = c.get("name") or ""
        return d

    def _fetch_one(self, key: str, c: dict) -> dict:
        if not key:
            return self._fetch_open_meteo(c)
        p = self._params(key, c)
        r = self._client.get(API + "/weather", params=p)
        r.raise_for_status()
        cur = r.json()
        try:
            r2 = self._client.get(API + "/forecast", params=p)
            r2.raise_for_status()
            fc = r2.json()
        except Exception:  # noqa: BLE001
            fc = None
        d = parse(cur, fc)
        d["name"] = c.get("name") or d.get("city")
        return d

    def _fetch_all(self, key: str, cities: list[dict]) -> list[dict]:
        out = []
        for i, c in enumerate(cities):
            try:
                d = self._fetch_one(key, c)
            except Exception as e:  # noqa: BLE001
                d = {"ok": False, "error": self._friendly(e), "name": c.get("name", "?")}
            d["index"] = i
            out.append(d)
        return out

    def _done(self, data: list[dict]):
        self._busy = False
        old = {d.get("name"): d for d in self.cities_data if d.get("ok")}
        merged = []
        for d in data:
            if not d.get("ok") and d.get("name") in old:      # 失败的城市保留上次数据
                keep = dict(old[d["name"]])
                keep.update(error=d.get("error"), index=d.get("index"))
                merged.append(keep)
            else:
                merged.append(d)
        self.cities_data = merged
        self._publish()
        if self._again:
            self._again = False
            self.refresh()

    def _publish(self):
        for i, d in enumerate(self.cities_data):
            d["index"] = i
        self.cities_updated.emit(list(self.cities_data))
        if self.cities_data:
            self._emit_first(self.cities_data[0])

    def _fail(self, e: Exception):
        self._busy = False
        d = dict(self.last) if self.last.get("ok") else {}
        d.update({"ok": False, "error": self._friendly(e)})
        self._emit_first(d)

    @staticmethod
    def _friendly(e: Exception) -> str:
        if isinstance(e, httpx.HTTPStatusError):
            code = e.response.status_code
            return {401: "OpenWeather API Key 无效（新 Key 需等待最多 2 小时生效）",
                    404: "找不到该城市", 429: "请求过于频繁"}.get(code, f"天气服务错误 HTTP {code}")
        if isinstance(e, httpx.TimeoutException):
            return "天气请求超时"
        if isinstance(e, httpx.TransportError):
            return "无法连接天气服务"
        if isinstance(e, ValueError) and str(e):
            return str(e)
        return f"天气解析失败：{str(e)[:60]}"

    def _emit_first(self, d: dict):
        if d.get("ok"):
            self.last = d
        self.updated.emit(d)
