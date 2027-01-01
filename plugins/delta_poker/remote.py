# -*- coding: utf-8 -*-
"""三角洲行动在线数据拉取（纯 Python，无 Qt 依赖）：每日密码门 + 特勤处制造台收益。

设计原则：
- 零新增第三方依赖：HTTP 走标准库 `urllib.request`（先直连绕过残留死代理，失败再回退系统代理），
  AES-256-GCM 优先用 `cryptography` / `pycryptodome`，缺失时自动走 Windows 原生 `bcrypt.dll`。
- 多源降级：
  - 每日密码：itapi.top JSON（含密码门位置）→ 好游快爆原页 HTML 正则 → dfapi1.eleven.icu
  - 制造台收益：moligod.com 完整快照（4 台全配方 + 1/2/3 级耗时折算）→ dfapi1.eleven.icu 简版 Top 1
- 所有解析函数都是纯函数，便于单元测试覆盖而无需发真实网络请求。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import gzip
import hashlib
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 每日密码数据源（按优先级）
PWD_URL_ITAPI = "https://itapi.top/api/mm"
PWD_URL_HYKB = "https://www.onebiji.com/hykb_tools/sjz/mrmm/index.php?immgj=1"
DFAPI_OV_URLS = (
    "https://dfapi1.eleven.icu/getOVData",
    "https://dfapi.eleven.icu/getOVData",
)

# 制造台快照数据源（moligod.com，参考 MIT 协议开源实现）
CRAFT_SNAPSHOT_URL = "https://moligod.com/api/market/special-ops-snapshot"
_SNAPSHOT_AAD = b"special-ops-snapshot-v1"
_SNAPSHOT_VERSION = 1
_GCM_NONCE_LEN = 12
_GCM_TAG_LEN = 16

# 每日密码固定地图展示顺序
PASSWORD_MAPS: tuple[tuple[str, str], ...] = (
    ("db", "零号大坝"),
    ("cgxg", "长弓溪谷"),
    ("bks", "巴克什"),
    ("htjd", "航天基地"),
    ("cxjy", "潮汐监狱"),
    ("az3", "AZ3核电站"),
)
_MAP_NAME_ORDER = {name: i for i, (_, name) in enumerate(PASSWORD_MAPS)}
_MAP_ALIAS: dict[str, str] = {
    "db": "零号大坝",
    "cgxg": "长弓溪谷",
    "bks": "巴克什",
    "htjd": "航天基地",
    "cxjy": "潮汐监狱",
    "az3": "AZ3核电站",
    "AZ3": "AZ3核电站",
    "AZ3核电站": "AZ3核电站",
}

# 特勤处 4 个制造台顺序
WORKSHOP_PLACES: tuple[tuple[str, str], ...] = (
    ("tech", "技术中心"),
    ("workbench", "工作台"),
    ("pharmacy", "制药台"),
    ("armory", "防具台"),
)
WORKSHOP_LABELS: dict[str, str] = dict(WORKSHOP_PLACES)

# 改枪码在线数据源（sjz.one 公开目录）
GUNSMITH_URL_SJZ = "https://www.sjz.one/api/catalog"

# 改枪码展示分类（统一口径，便于顶栏胶囊筛选）
GUNSMITH_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    ("步枪", "步枪"),
    ("冲锋枪", "冲锋枪"),
    ("精准射手步枪", "射手"),
    ("狙击步枪", "狙击"),
    ("霰弹枪", "霰弹"),
    ("其他", "其他"),
)
_KNOWN_GUN_CATS = frozenset(("步枪", "冲锋枪", "精准射手步枪", "狙击步枪", "霰弹枪"))


# ------------------------------------------------------------------ HTTP 工具

def _open_url(url: str, headers: dict[str, str] | None = None, timeout: float = 12.0) -> tuple[bytes, dict[str, str]]:
    """先直连再回退系统代理，返回 (body_bytes, lower_case_headers)。"""
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    openers = (
        urllib.request.build_opener(urllib.request.ProxyHandler({})),
        urllib.request.build_opener(),
    )
    last_err: Exception | None = None
    for opener in openers:
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
                resp_hdrs = {k.lower(): v for k, v in resp.headers.items()}
                return raw, resp_hdrs
        except urllib.error.HTTPError as e:
            last_err = RuntimeError(f"HTTP {e.code} {e.reason}")
            break
        except Exception as e:  # noqa: BLE001
            last_err = e
            continue
    raise RuntimeError(f"请求失败 ({url}): {last_err}") from last_err


# ------------------------------------------------------------------ 每日密码

def _canonical_map_name(raw_name: str) -> str:
    s = (raw_name or "").strip()
    if s in _MAP_ALIAS:
        return _MAP_ALIAS[s]
    for _, canonical in PASSWORD_MAPS:
        if canonical in s or s in canonical:
            return canonical
    return s


def parse_passwords_itapi(obj: Any) -> dict[str, Any]:
    """解析 itapi.top/api/mm JSON。"""
    if not isinstance(obj, dict) or not isinstance(obj.get("data"), list):
        raise ValueError("itapi 响应缺少 data 列表")
    items: list[dict[str, str]] = []
    for row in obj["data"]:
        if not isinstance(row, dict):
            continue
        name = _canonical_map_name(str(row.get("name") or ""))
        pwd = str(row.get("password") or "").strip()
        if not name or not pwd:
            continue
        items.append({
            "name": name,
            "password": pwd,
            "location": str(row.get("location") or "").strip(),
        })
    if not items:
        raise ValueError("itapi 未包含有效密码")
    items.sort(key=lambda x: _MAP_NAME_ORDER.get(x["name"], 99))
    return {
        "update_date": str(obj.get("update_date") or ""),
        "fetched_at": int(time.time()),
        "source": "itapi",
        "items": items,
    }


_HYKB_DATE_RE = re.compile(r"(\d{1,2}月\d{1,2}日)\s*每日密码")
_HYKB_ITEM_RE = re.compile(
    r"(AZ3核电站|零号大坝|长弓溪谷|巴克什|航天基地|潮汐监狱)\s*[：:]\s*(\d{4})"
)


def parse_passwords_hykb_html(html_text: str) -> dict[str, Any]:
    """从好游快爆每日密码静态 HTML 提取地图与 4 位密码。"""
    text = re.sub(r"<[^>]+>", " ", html_text or "")
    seen: dict[str, str] = {}
    for m in _HYKB_ITEM_RE.finditer(text):
        name = _canonical_map_name(m.group(1))
        if name not in seen:
            seen[name] = m.group(2)
    if not seen:
        raise ValueError("好游快爆页面未匹配到密码")
    dm = _HYKB_DATE_RE.search(text)
    items = [
        {"name": name, "password": pwd, "location": ""}
        for name, pwd in seen.items()
    ]
    items.sort(key=lambda x: _MAP_NAME_ORDER.get(x["name"], 99))
    return {
        "update_date": dm.group(1) if dm else "",
        "fetched_at": int(time.time()),
        "source": "hykb",
        "items": items,
    }


def parse_passwords_dfapi(obj: Any) -> dict[str, Any]:
    """从 dfapi getOVData 的 bdData 字段提取密码。"""
    bd = (obj.get("data") or {}).get("bdData") if isinstance(obj, dict) else None
    if not isinstance(bd, dict):
        raise ValueError("dfapi 响应缺少 bdData")
    items: list[dict[str, str]] = []
    for code, name in PASSWORD_MAPS:
        entry = bd.get(code)
        if not isinstance(entry, dict):
            continue
        pwd = str(entry.get("password") or "").strip()
        if pwd:
            items.append({"name": name, "password": pwd, "location": ""})
    if not items:
        raise ValueError("dfapi 未包含有效密码")
    return {
        "update_date": "",
        "fetched_at": int(time.time()),
        "source": "dfapi",
        "items": items,
    }


def fetch_daily_passwords(timeout: float = 10.0) -> dict[str, Any]:
    """按优先级依次尝试拉取今日地图密码，返回统一结构。"""
    errors: list[str] = []

    try:
        raw, _ = _open_url(PWD_URL_ITAPI, headers={"Accept": "application/json"}, timeout=timeout)
        return parse_passwords_itapi(json.loads(raw.decode("utf-8")))
    except Exception as e:  # noqa: BLE001
        errors.append(f"itapi: {e}")

    try:
        raw, _ = _open_url(PWD_URL_HYKB, timeout=timeout)
        return parse_passwords_hykb_html(raw.decode("utf-8", errors="ignore"))
    except Exception as e:  # noqa: BLE001
        errors.append(f"hykb: {e}")

    for url in DFAPI_OV_URLS:
        try:
            raw, _ = _open_url(url, headers={"Accept": "application/json"}, timeout=timeout)
            return parse_passwords_dfapi(json.loads(raw.decode("utf-8")))
        except Exception as e:  # noqa: BLE001
            errors.append(f"dfapi: {e}")

    raise RuntimeError("；".join(errors[-2:]) or "无法获取每日密码")


# ------------------------------------------------------------------ 制造台收益

class _BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.ULONG),
        ("dwInfoVersion", wintypes.ULONG),
        ("pbNonce", ctypes.c_void_p),
        ("cbNonce", wintypes.ULONG),
        ("pbAuthData", ctypes.c_void_p),
        ("cbAuthData", wintypes.ULONG),
        ("pbTag", ctypes.c_void_p),
        ("cbTag", wintypes.ULONG),
        ("pbMacContext", ctypes.c_void_p),
        ("cbMacContext", wintypes.ULONG),
        ("cbAAD", wintypes.ULONG),
        ("cbData", ctypes.c_ulonglong),
        ("dwFlags", wintypes.ULONG),
    ]


def _decrypt_aes_gcm_win(key: bytes, iv: bytes, ct_and_tag: bytes, aad: bytes) -> bytes:
    if len(ct_and_tag) < _GCM_TAG_LEN:
        raise ValueError("AES-GCM 密文长度不足")
    bcrypt = ctypes.WinDLL("bcrypt.dll")
    ntstatus = ctypes.c_long
    handle_ptr = ctypes.POINTER(wintypes.HANDLE)

    bcrypt.BCryptOpenAlgorithmProvider.argtypes = [handle_ptr, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.ULONG]
    bcrypt.BCryptOpenAlgorithmProvider.restype = ntstatus
    bcrypt.BCryptSetProperty.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG]
    bcrypt.BCryptSetProperty.restype = ntstatus
    bcrypt.BCryptGenerateSymmetricKey.argtypes = [
        wintypes.HANDLE, handle_ptr, ctypes.c_void_p, wintypes.ULONG,
        ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG,
    ]
    bcrypt.BCryptGenerateSymmetricKey.restype = ntstatus
    bcrypt.BCryptDecrypt.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG), wintypes.ULONG,
    ]
    bcrypt.BCryptDecrypt.restype = ntstatus
    bcrypt.BCryptDestroyKey.argtypes = [wintypes.HANDLE]
    bcrypt.BCryptCloseAlgorithmProvider.argtypes = [wintypes.HANDLE, wintypes.ULONG]

    h_alg = wintypes.HANDLE()
    h_key = wintypes.HANDLE()
    try:
        st = bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(h_alg), "AES", None, 0)
        if st != 0:
            raise OSError(f"BCryptOpenAlgorithmProvider failed: 0x{st & 0xFFFFFFFF:08X}")
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        st = bcrypt.BCryptSetProperty(h_alg, "ChainingMode", mode, ctypes.sizeof(mode), 0)
        if st != 0:
            raise OSError(f"BCryptSetProperty failed: 0x{st & 0xFFFFFFFF:08X}")
        key_buf = ctypes.create_string_buffer(key, len(key))
        st = bcrypt.BCryptGenerateSymmetricKey(h_alg, ctypes.byref(h_key), None, 0, key_buf, len(key), 0)
        if st != 0:
            raise OSError(f"BCryptGenerateSymmetricKey failed: 0x{st & 0xFFFFFFFF:08X}")

        ct = ct_and_tag[:-_GCM_TAG_LEN]
        tag = ct_and_tag[-_GCM_TAG_LEN:]
        iv_buf = ctypes.create_string_buffer(iv, len(iv))
        aad_buf = ctypes.create_string_buffer(aad, len(aad))
        tag_buf = ctypes.create_string_buffer(tag, len(tag))
        ct_buf = ctypes.create_string_buffer(ct, len(ct))
        out_buf = ctypes.create_string_buffer(max(len(ct), 1))

        info = _BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO()
        info.cbSize = ctypes.sizeof(info)
        info.dwInfoVersion = 1
        info.pbNonce = ctypes.addressof(iv_buf)
        info.cbNonce = len(iv)
        info.pbAuthData = ctypes.addressof(aad_buf)
        info.cbAuthData = len(aad)
        info.pbTag = ctypes.addressof(tag_buf)
        info.cbTag = len(tag)

        out_len = wintypes.ULONG(0)
        st = bcrypt.BCryptDecrypt(
            h_key, ct_buf, len(ct), ctypes.byref(info),
            None, 0, out_buf, len(ct), ctypes.byref(out_len), 0,
        )
        if st != 0:
            raise OSError(f"BCryptDecrypt failed: 0x{st & 0xFFFFFFFF:08X}")
        return out_buf.raw[: out_len.value]
    finally:
        if h_key:
            bcrypt.BCryptDestroyKey(h_key)
        if h_alg:
            bcrypt.BCryptCloseAlgorithmProvider(h_alg, 0)


def decrypt_aes_gcm(key: bytes, iv: bytes, ct_and_tag: bytes, aad: bytes) -> bytes:
    """使用可用后端解密 AES-256-GCM。"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # type: ignore
        return AESGCM(key).decrypt(iv, ct_and_tag, aad)
    except ImportError:
        pass
    for mod_name in ("Crypto.Cipher.AES", "Cryptodome.Cipher.AES"):
        try:
            aes_mod = __import__(mod_name, fromlist=["new", "MODE_GCM"])
            cipher = aes_mod.new(key, aes_mod.MODE_GCM, nonce=iv)
            cipher.update(aad)
            return cipher.decrypt_and_verify(ct_and_tag[:-_GCM_TAG_LEN], ct_and_tag[-_GCM_TAG_LEN:])
        except ImportError:
            continue
    if sys.platform == "win32":
        return _decrypt_aes_gcm_win(key, iv, ct_and_tag, aad)
    raise RuntimeError("当前环境缺少 AES-GCM 解密支持")


def decode_snapshot_payload(raw_bytes: bytes, wire_key: str) -> dict[str, Any]:
    """解包 moligod.com 的特勤处制造快照。"""
    if len(raw_bytes) <= 1 + _GCM_NONCE_LEN + _GCM_TAG_LEN or raw_bytes[0] != _SNAPSHOT_VERSION:
        raise ValueError("不支持的快照格式")
    iv = raw_bytes[1 : 1 + _GCM_NONCE_LEN]
    ct_and_tag = raw_bytes[1 + _GCM_NONCE_LEN :]
    aes_key = hashlib.sha256(wire_key.encode("utf-8")).digest()
    compressed = decrypt_aes_gcm(aes_key, iv, ct_and_tag, _SNAPSHOT_AAD)
    return json.loads(gzip.decompress(compressed).decode("utf-8"))


def format_duration(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
        return "--"
    total = round(seconds)
    hours, rem = divmod(total, 3600)
    minutes = rem // 60
    if hours > 0 and minutes > 0:
        return f"{hours}h{minutes}m"
    if hours > 0:
        return f"{hours}h"
    return f"{max(1, minutes)}m"


def format_coins(val: Any) -> str:
    """把哈夫币金额格式化成紧凑易读串（如 4.2万 / 8,500）。"""
    if not isinstance(val, (int, float)) or not math.isfinite(val):
        return "--"
    sign = "+" if val > 0 else ("-" if val < 0 else "")
    a = abs(float(val))
    if a >= 10000:
        return f"{sign}{a / 10000:.1f}万"
    return f"{sign}{round(a):,}"


def _compact_recipes(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """把快照里的配方压缩成缓存友好的轻结构（保留等级耗时与材料摘要）。"""
    out: list[dict[str, Any]] = []
    for raw in payload.get("recipes") or []:
        if not isinstance(raw, dict):
            continue
        place = str(raw.get("place") or "")
        if place not in WORKSHOP_LABELS:
            continue
        if int(raw.get("missing_price_count") or 0) > 0:
            continue
        name = str(raw.get("output_display_name") or raw.get("output_name") or "").strip()
        if not name:
            continue
        profit = raw.get("estimated_profit")
        if not isinstance(profit, (int, float)) or not math.isfinite(profit):
            continue
        cost = raw.get("estimated_material_cost")
        cost_val = float(cost) if isinstance(cost, (int, float)) and math.isfinite(cost) else 0.0
        req_lv = max(1, int(raw.get("required_level") or 1))
        dbl: dict[str, int] = {}
        for k, v in (raw.get("durations_by_level") or {}).items():
            if str(k).isdigit() and isinstance(v, dict) and (v.get("duration_seconds") or 0) > 0:
                dbl[str(k)] = int(v["duration_seconds"])
        ph = raw.get("period_hours")
        base_sec = round(float(ph) * 3600) if isinstance(ph, (int, float)) and math.isfinite(ph) and ph > 0 else 0
        mats: list[str] = []
        for m in (raw.get("materials") or [])[:6]:
            if not isinstance(m, dict):
                continue
            mn = str(m.get("display_name") or m.get("name") or "").strip()
            mc = m.get("count") or m.get("quantity") or 1
            if mn:
                mats.append(f"{mn}×{mc}")
        out.append({
            "place": place,
            "name": name,
            "profit": round(float(profit)),
            "cost": round(cost_val),
            "req_lv": req_lv,
            "base_sec": base_sec,
            "dbl": dbl,
            "mats": mats,
        })
    return out


def parse_workshop_dfapi(obj: Any) -> dict[str, Any]:
    """降级解析 dfapi getOVData 的 spData（每台仅 1 条最佳推荐）。"""
    sp = (obj.get("data") or {}).get("spData") if isinstance(obj, dict) else None
    if not isinstance(sp, dict):
        raise ValueError("dfapi 响应缺少 spData")
    recipes: list[dict[str, Any]] = []
    for place, _ in WORKSHOP_PLACES:
        info = sp.get(place)
        if not isinstance(info, dict):
            continue
        name = str(info.get("itemName") or "").strip()
        if not name:
            continue
        profit = round(float(info.get("profit") or 0))
        recipes.append({
            "place": place,
            "name": name,
            "profit": profit,
            "cost": 0,
            "req_lv": 1,
            "base_sec": 0,
            "dbl": {},
            "mats": [],
        })
    if not recipes:
        raise ValueError("dfapi 未包含有效制造数据")
    return {
        "fetched_at": int(time.time()),
        "source": "dfapi",
        "recipes": recipes,
    }


def rank_workshop(
    data: dict[str, Any],
    *,
    level: int = 3,
    sort_by: str = "profit_per_hour",
    top_n: int = 3,
) -> dict[str, list[dict[str, Any]]]:
    """按制造台等级与排序口径，返回 4 个制造台各自的 Top N 产物。"""
    lv = max(1, min(3, int(level)))
    grouped: dict[str, list[dict[str, Any]]] = {p: [] for p, _ in WORKSHOP_PLACES}

    for r in data.get("recipes") or []:
        place = r.get("place")
        if place not in grouped:
            continue
        req_lv = int(r.get("req_lv") or 1)
        if req_lv > lv:
            continue
        dbl = r.get("dbl") or {}
        sec = int(dbl.get(str(lv)) or r.get("base_sec") or 0)
        profit = float(r.get("profit") or 0)
        pph = (profit / (sec / 3600.0)) if sec > 0 else None
        grouped[place].append({
            "place": place,
            "name": str(r.get("name") or ""),
            "profit": round(profit),
            "profit_per_hour": round(pph) if pph is not None else None,
            "cost": round(float(r.get("cost") or 0)),
            "req_lv": req_lv,
            "duration_text": format_duration(sec),
            "mats": list(r.get("mats") or ()),
        })

    def _key(item: dict[str, Any]) -> tuple[int, float]:
        if sort_by == "profit":
            return (0, -float(item["profit"]))
        val = item["profit_per_hour"]
        if val is not None:
            return (0, -float(val))
        return (1, -float(item["profit"]))

    for place in grouped:
        grouped[place].sort(key=_key)
        if top_n > 0:
            grouped[place] = grouped[place][:top_n]
    return grouped


def fetch_workshop_profits(timeout: float = 15.0) -> dict[str, Any]:
    """拉取特勤处 4 台实时制造收益（主源 moligod 快照，备源 dfapi）。"""
    errors: list[str] = []
    try:
        raw, hdrs = _open_url(
            CRAFT_SNAPSHOT_URL,
            headers={
                "Accept": "application/octet-stream, */*",
                "Referer": "https://moligod.com/crafting",
            },
            timeout=timeout,
        )
        wire_key = hdrs.get("x-special-ops-key") or ""
        if not wire_key:
            raise RuntimeError("响应缺少 x-special-ops-key")
        payload = decode_snapshot_payload(raw, wire_key)
        recipes = _compact_recipes(payload)
        if not recipes:
            raise RuntimeError("快照未解析出有效配方")
        return {
            "fetched_at": int(time.time()),
            "source": "moligod",
            "recipes": recipes,
        }
    except Exception as e:  # noqa: BLE001
        errors.append(f"moligod: {e}")

    for url in DFAPI_OV_URLS:
        try:
            raw, _ = _open_url(url, headers={"Accept": "application/json"}, timeout=timeout)
            return parse_workshop_dfapi(json.loads(raw.decode("utf-8")))
        except Exception as e:  # noqa: BLE001
            errors.append(f"dfapi: {e}")

    raise RuntimeError("；".join(errors[-2:]) or "无法获取制造台收益")


# ------------------------------------------------------------------ 改枪码库

_GUN_CODE_RE = re.compile(
    r"(?P<weapon>[\u4e00-\u9fa5A-Za-z0-9._+/]+?)"
    r"-(?P<mode>烽火地带|全面战场)"
    r"-(?P<token>[A-Za-z0-9]{10,48})"
)


def infer_gun_category(weapon_name: str, raw_category: str = "") -> str:
    """根据接口分类或武器名称归并到统一展示分类。"""
    cat = (raw_category or "").strip()
    if cat in _KNOWN_GUN_CATS:
        return cat
    w = (weapon_name or "").strip()
    if "冲锋枪" in w or "紧凑突击步枪" in w:
        return "冲锋枪"
    if "射手步枪" in w:
        return "精准射手步枪"
    if "狙击" in w:
        return "狙击步枪"
    if "霰弹" in w:
        return "霰弹枪"
    if "步枪" in w:
        return "步枪"
    return "其他"


def parse_gun_codes_from_text(text: str) -> list[dict[str, Any]]:
    """从任意粘贴文本中智能提取一条或多条三角洲改枪码。

    支持：
    - 裸改枪码：`M7战斗步枪-烽火地带-6M0U20C03HHJQHM5DHM1M`
    - 带备注/标题的多行清单：`满改M7：M7战斗步枪-烽火地带-6M0U...`
    """
    if not text:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in text.splitlines():
        raw_line = line.strip()
        if not raw_line:
            continue
        matches = list(_GUN_CODE_RE.finditer(raw_line))
        if not matches:
            continue
        for idx, m in enumerate(matches):
            weapon = m.group("weapon").strip()
            mode = m.group("mode").strip()
            token = m.group("token").strip()
            code = f"{weapon}-{mode}-{token}"
            if code in seen:
                continue
            seen.add(code)

            # 若整行只有一条改枪码，把同行的其余文字提取为方案标题/备注
            title = ""
            if len(matches) == 1:
                prefix = raw_line[: m.start()].strip(" ：:|-—[]【】()（）\t")
                suffix = raw_line[m.end() :].strip(" ：:|-—[]【】()（）\t")
                hint = prefix or suffix
                if hint and hint != weapon:
                    title = hint[:24]
            if not title:
                title = f"{weapon} 方案" if idx == 0 else f"{weapon} 方案 #{idx + 1}"

            out.append({
                "weapon": weapon,
                "category": infer_gun_category(weapon),
                "title": title,
                "summary": mode,
                "guide": "",
                "code": code,
                "scene": mode,
                "pinned": False,
                "added_at": int(time.time()),
            })
    return out


def parse_gunsmith_sjz(obj: Any) -> dict[str, Any]:
    """解析 sjz.one /api/catalog JSON。"""
    data = obj.get("data") if isinstance(obj, dict) else None
    raw_items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(raw_items, list):
        raise ValueError("sjz.one 响应缺少 data.items")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in raw_items:
        if not isinstance(row, dict):
            continue
        code = str(row.get("buildCode") or "").strip()
        weapon = str(row.get("weaponName") or "").strip()
        if not code or not weapon or code in seen:
            continue
        seen.add(code)
        items.append({
            "id": str(row.get("id") or code),
            "weapon": weapon,
            "category": infer_gun_category(weapon, str(row.get("category") or "")),
            "title": str(row.get("title") or weapon).strip(),
            "summary": str(row.get("summary") or "").strip(),
            "guide": str(row.get("usageGuide") or "").strip(),
            "code": code,
            "scene": str(row.get("recommendedScene") or "").strip(),
            "copies": int(row.get("copyCount") or 0),
        })
    if not items:
        raise ValueError("sjz.one 未包含有效改枪方案")
    return {
        "fetched_at": int(time.time()),
        "source": "sjz.one",
        "total": int(data.get("total") or len(items)),
        "pages": int(data.get("pages") or 1),
        "items": items,
    }


def fetch_gunsmith_catalog(timeout: float = 12.0) -> dict[str, Any]:
    """拉取在线热门改枪码目录（sjz.one，自动补拉多页）。"""
    raw, _ = _open_url(
        f"{GUNSMITH_URL_SJZ}?page=1&limit=100",
        headers={"Accept": "application/json"},
        timeout=timeout,
    )
    first = parse_gunsmith_sjz(json.loads(raw.decode("utf-8")))
    items = list(first["items"])
    seen = {it["code"] for it in items}
    pages = min(5, max(1, int(first.get("pages") or 1)))
    for pg in range(2, pages + 1):
        try:
            r2, _ = _open_url(
                f"{GUNSMITH_URL_SJZ}?page={pg}&limit=100",
                headers={"Accept": "application/json"},
                timeout=timeout,
            )
            part = parse_gunsmith_sjz(json.loads(r2.decode("utf-8")))
            for it in part["items"]:
                if it["code"] not in seen:
                    seen.add(it["code"])
                    items.append(it)
        except Exception:  # noqa: BLE001
            break
    first["items"] = items
    first["total"] = len(items)
    return first
