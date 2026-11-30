# -*- coding: utf-8 -*-
"""语言表：界面上能选的语言，以及各家服务使用的语言代码。

一处定义，三处复用：文本翻译（translate.*）、实时字幕识别（live.asr.model）
和字幕翻译（实时字幕复用 translate.from / translate.to）。

youdao 是有道智云的语言代码（auto 表示自动检测），whisper 是 Whisper 的
语言代码（空串表示自动检测）。想加语言只要在 LANGS 里加一行。
"""
from __future__ import annotations

from dataclasses import dataclass

AUTO = "auto"


@dataclass(frozen=True)
class Lang:
    code: str          # 我们自己的代码
    name: str          # 界面上显示的名字
    youdao: str        # 有道智云 from / to
    whisper: str       # Whisper 语言代码


LANGS: tuple[Lang, ...] = (
    Lang(AUTO, "自动检测", "auto", ""),
    Lang("zh", "中文", "zh-CHS", "zh"),
    Lang("en", "英语", "en", "en"),
    Lang("ja", "日语", "ja", "ja"),
    Lang("ko", "韩语", "ko", "ko"),
    Lang("fr", "法语", "fr", "fr"),
    Lang("de", "德语", "de", "de"),
    Lang("es", "西班牙语", "es", "es"),
    Lang("ru", "俄语", "ru", "ru"),
    Lang("pt", "葡萄牙语", "pt", "pt"),
    Lang("it", "意大利语", "it", "it"),
    Lang("vi", "越南语", "vi", "vi"),
    Lang("th", "泰语", "th", "th"),
    Lang("ar", "阿拉伯语", "ar", "ar"),
    Lang("nl", "荷兰语", "nl", "nl"),
    Lang("pl", "波兰语", "pl", "pl"),
    Lang("tr", "土耳其语", "tr", "tr"),
    Lang("uk", "乌克兰语", "uk", "uk"),
    Lang("cs", "捷克语", "cs", "cs"),
    Lang("sv", "瑞典语", "sv", "sv"),
    Lang("da", "丹麦语", "da", "da"),
    Lang("fi", "芬兰语", "fi", "fi"),
    Lang("no", "挪威语", "no", "no"),
    Lang("el", "希腊语", "el", "el"),
    Lang("he", "希伯来语", "he", "he"),
    Lang("hi", "印地语", "hi", "hi"),
    Lang("id", "印尼语", "id", "id"),
    Lang("ms", "马来语", "ms", "ms"),
    Lang("tl", "菲律宾语", "tl", "tl"),
    Lang("fa", "波斯语", "fa", "fa"),
    Lang("ro", "罗马尼亚语", "ro", "ro"),
    Lang("hu", "匈牙利语", "hu", "hu"),
    Lang("bg", "保加利亚语", "bg", "bg"),
    Lang("sk", "斯洛伐克语", "sk", "sk"),
    Lang("hr", "克罗地亚语", "hr", "hr"),
    Lang("sr", "塞尔维亚语", "sr", "sr"),
    Lang("sl", "斯洛文尼亚语", "sl", "sl"),
    Lang("lt", "立陶宛语", "lt", "lt"),
    Lang("lv", "拉脱维亚语", "lv", "lv"),
    Lang("et", "爱沙尼亚语", "et", "et"),
    Lang("ca", "加泰罗尼亚语", "ca", "ca"),
    Lang("af", "南非荷兰语", "af", "af"),
    Lang("sw", "斯瓦希里语", "sw", "sw"),
    Lang("yue", "粤语", "yue", "zh"),
)

_BY_CODE = {lang.code: lang for lang in LANGS}

# 常见别名，配置里手写的值也能认
_ALIASES = {
    "zh-cn": "zh", "zh-hans": "zh", "zh-sg": "zh", "cn": "zh", "chinese": "zh",
    "zh-tw": "zh", "zh-hant": "zh", "cht": "zh",
    "jp": "ja", "japanese": "ja",
    "kr": "ko", "korean": "ko",
    "english": "en",
    "deutsch": "de", "german": "de",
    "francais": "fr", "français": "fr", "french": "fr",
    "espanol": "es", "español": "es", "spanish": "es",
    "russian": "ru", "portuguese": "pt", "italian": "it",
    "vietnamese": "vi", "thai": "th", "arabic": "ar", "cantonese": "yue",
}


def normalize(code: str | None, fallback: str = "ja") -> str:
    """把配置里的值收敛成 LANGS 里的代码；认不出来就用 fallback。"""
    value = str(code or "").strip().lower()
    if not value:
        return fallback
    value = _ALIASES.get(value, value)
    return value if value in _BY_CODE else fallback


def get(code: str | None, fallback: str = "auto") -> Lang:
    return _BY_CODE.get(normalize(code, fallback), _BY_CODE[fallback])


def name(code: str | None) -> str:
    value = str(code or "").strip().lower()
    if value in ("", AUTO):
        return "自动检测"
    lang = _BY_CODE.get(_ALIASES.get(value, value))
    return lang.name if lang else str(code)


def prompt_name(code: str | None) -> str:
    """写进提示词的语言名：自动检测要说清楚。"""
    return "自动识别的源语言" if normalize(code, AUTO) == AUTO else name(code)


def youdao(code: str | None) -> str:
    return get(code).youdao


def whisper(code: str | None) -> str:
    return get(code).whisper


def options(include_auto: bool = True) -> list[tuple[str, str]]:
    """[(显示名, 代码)]，给下拉框用。"""
    return [(lang.name, lang.code) for lang in LANGS if include_auto or lang.code != AUTO]


def codes() -> tuple[str, ...]:
    return tuple(lang.code for lang in LANGS)


def same(a: str | None, b: str | None) -> bool:
    return normalize(a, AUTO) == normalize(b, AUTO)
