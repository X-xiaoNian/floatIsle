# -*- coding: utf-8 -*-
"""有道智云翻译：文本翻译（NMT，按字符计费）与大模型翻译（SSE 流式，按 token 计费）。

两种接口共用 v3 签名：
    sign = sha256(appKey + input + salt + curtime + appSecret)
待译文本超过 20 字符时，input 取「前 10 字符 + 文本长度 + 后 10 字符」。

- NMT：https://openapi.youdao.com/api          表单 POST，一次性返回 JSON
- 大模型：https://openapi.youdao.com/proxy/http/llm-trans  表单 POST，返回 text/event-stream

文档：
- 文本翻译  https://ai.youdao.com/DOCSIRMA/html/trans/api/wbfy/index.html
- 大模型翻译 https://ai.youdao.com/DOCSIRMA/html/trans/api/dmxfy/index.html
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass

import httpx

from floatisle.core import langs

NMT_URL = "https://openapi.youdao.com/api"
LLM_URL = "https://openapi.youdao.com/proxy/http/llm-trans"
NMT_CHUNK = 4500          # 单次查询上限 5000 字符，留点余量


def prompt_for(src: str = "ja", dst: str = "zh") -> str:
    """按语言对拼一段短提示（有道上限 1200 字符）。"""
    s = langs.prompt_name(src)
    d = langs.name(dst)
    text = (
        f"你是专业的翻译。把用户给出的{s}文本翻译成{d}。"
        f"只输出{d}译文，不加解释、原文、引号或前后缀。"
        f"译文自然简洁，符合{d}表达习惯；保留原文的语气、情绪、敬语层次、时态、否定和疑问；"
        f"保留段落与换行；专有名词、作品名使用{d}通行译法，没有则音译或保留原文。"
        "网络用语与俚语按语境意译，不要逐字硬译。"
        f"原文省略主语时不擅自补出，句子没说完时保留未完成的语气。输入不是{s}也照样译成{d}。"
    )
    if langs.normalize(src, langs.AUTO) == "ja" and langs.normalize(dst, langs.AUTO) == "zh":
        text += "参考：草→笑死，エモい→戳心，推し→本命，やばい 按褒贬译为「绝了/不妙」。"
    return text


YD_PROMPT = prompt_for("ja", "zh")

# 冷门错误码只给中文短句，能看懂就行
_MESSAGES = {
    "101": "缺少必填参数",
    "102": "不支持的语言类型",
    "103": "文本过长",
    "104": "不支持的 API 类型",
    "105": "不支持的签名类型",
    "106": "不支持的响应类型",
    "108": "应用 ID 无效（检查 app_key）",
    "110": "应用没有开通这项服务",
    "111": "开发者账号无效",
    "112": "请求的服务不存在",
    "113": "待翻译内容为空",
    "202": "签名校验失败（检查 app_key / app_secret）",
    "203": "访问 IP 不在可访问列表",
    "205": "应用平台类型不一致（要建「API」类型的应用）",
    "206": "时间戳无效",
    "207": "重放请求",
    "301": "辞典查询失败",
    "302": "翻译查询失败",
    "303": "服务端异常",
    "304": "翻译失败",
    "308": "rejectFallback 参数错误",
    "309": "domain 参数错误",
    "310": "未开通领域翻译服务",
    "401": "账户欠费，请充值",
    "411": "访问频率受限",
    "412": "长请求过于频繁",
    "902000": "大模型翻译调用失败",
}


class YoudaoError(RuntimeError):
    def __init__(self, code: str, message: str = ""):
        self.code = str(code)
        self.detail = str(message or "")
        super().__init__(friendly_error(self.code, self.detail))


def friendly_error(code: str, message: str = "") -> str:
    code = str(code)
    text = _MESSAGES.get(code)
    if text:
        return f"有道：{text}（{code}）"
    return f"有道：{message or '未知错误'}（{code}）"


@dataclass(frozen=True)
class Credentials:
    app_key: str
    app_secret: str

    def ok(self) -> bool:
        return bool(self.app_key and self.app_secret)


def _truncate(text: str) -> str:
    n = len(text)
    if n <= 20:
        return text
    return text[:10] + str(n) + text[-10:]


def sign(app_key: str, app_secret: str, text: str, salt: str, curtime: str) -> str:
    raw = app_key + _truncate(text) + salt + curtime + app_secret
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _auth(creds: Credentials, text: str) -> dict:
    """签名用的三个字段：每条请求的 salt 必须唯一，否则会被判成重放请求（207）。"""
    salt = str(uuid.uuid4())
    curtime = str(int(time.time()))
    return {"salt": salt, "curtime": curtime, "signType": "v3",
            "sign": sign(creds.app_key, creds.app_secret, text, salt, curtime)}


def split_chunks(text: str, limit: int = NMT_CHUNK) -> list[str]:
    """按段落 / 句子切到 limit 以内；切不动就硬切，保证不丢字。"""
    text = text or ""
    if len(text) <= limit:
        return [text] if text else []
    out: list[str] = []
    rest = text
    while len(rest) > limit:
        window = rest[:limit]
        cut = max(window.rfind("\n"), window.rfind("。"), window.rfind("！"),
                  window.rfind("？"), window.rfind(". "))
        if cut < limit // 2:                      # 没找到像样的断点
            cut = limit - 1
        out.append(rest[:cut + 1])
        rest = rest[cut + 1:]
    if rest:
        out.append(rest)
    return out


def _client(client: httpx.Client | None) -> httpx.Client:
    if client is not None:
        return client
    return httpx.Client(timeout=httpx.Timeout(20.0, connect=8.0))


def nmt(text: str, creds: Credentials, from_: str = "auto", to: str = "zh-CHS",
        client: httpx.Client | None = None) -> str:
    """文本翻译（NMT）。长文本自动分块，逐块请求后拼接。"""
    if not creds.ok():
        raise YoudaoError("", "未填写 app_key / app_secret")
    chunks = split_chunks(text)
    if not chunks:
        return ""
    own = client is None
    c = _client(client)
    try:
        parts: list[str] = []
        for chunk in chunks:
            data = {"q": chunk, "from": from_, "to": to, "appKey": creds.app_key, **_auth(creds, chunk)}
            r = c.post(NMT_URL, data=data)
            if r.status_code >= 400:
                r.raise_for_status()
            obj = r.json()
            code = str(obj.get("errorCode", ""))
            if code != "0":
                raise YoudaoError(code, obj.get("error") or "")
            got = obj.get("translation") or []
            if not got:
                raise YoudaoError(code, "接口未返回译文")
            parts.append(str(got[0]))
        return "".join(parts).strip()
    finally:
        if own:
            c.close()


_BALANCE_CACHE: dict[tuple[str, str], tuple[float, str]] = {}
_BALANCE_TTL = 600.0      # 凭据探测要真发一次请求（按字符计费），别每次刷用量页都打一次


def balance_text(creds: Credentials, client: httpx.Client | None = None) -> str:
    """有道没有公开的余额查询接口：用一次极短的调用验证凭据，余额请到控制台看。"""
    if not creds.ok():
        return "请先在 config.json 的 translate.youdao 填写 app_key 与 app_secret"
    cache_key = (creds.app_key, creds.app_secret[-4:])
    hit = _BALANCE_CACHE.get(cache_key)
    if hit and time.monotonic() - hit[0] < _BALANCE_TTL:
        return hit[1]
    try:
        nmt("好", creds, from_="zh-CHS", to="en", client=client)
    except YoudaoError as e:
        text = f"有道密钥不可用：{e}"
    except httpx.HTTPError as e:
        return f"无法连接有道：{type(e).__name__}"      # 网络问题不缓存，下次还会重试
    else:
        text = "有道：凭据可用（按字符计费，余额见 ai.youdao.com 控制台）"
    _BALANCE_CACHE[cache_key] = (time.monotonic(), text)
    return text


def llm(text: str, creds: Credentials, prompt: str = "", from_: str = "auto", to: str = "zh-CHS",
        option: int = 0, on_delta=None, checkpoint=None, client: httpx.Client | None = None) -> str:
    """大模型翻译（流式）。option=0 用 pro(14B)，3 用 lite(1.5B)。

    on_delta(piece) 逐片回调；checkpoint() 抛异常即中止（用于协作取消）。
    """
    if not creds.ok():
        raise YoudaoError("", "未填写 app_key / app_secret")
    text = (text or "").strip()
    if not text:
        return ""
    data = {"i": text, "from": from_, "to": to, "appKey": creds.app_key,
            "handleOption": str(option), "streamType": "increment", **_auth(creds, text)}
    if prompt:
        data["prompt"] = prompt[:1200]

    own = client is None
    c = _client(client)
    parts: list[str] = []
    try:
        with c.stream("POST", LLM_URL, data=data,
                      headers={"Accept": "text/event-stream"}) as r:
            if r.status_code >= 400:
                r.read()
                r.raise_for_status()
            for line in r.iter_lines():
                if checkpoint:
                    checkpoint()
                line = (line or "").strip()
                if not line or line == "data: [DONE]":
                    continue
                if line.startswith("data:"):
                    line = line[5:].strip()
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not obj.get("successful", True):
                    raise YoudaoError(str(obj.get("code") or ""), str(obj.get("message") or ""))
                piece = obj.get("data") or {}
                if isinstance(piece, dict):
                    inc = piece.get("transIncre") or ""
                    full = piece.get("transFull")
                    if full:
                        parts = [str(full)]
                        continue
                    if inc:
                        parts.append(str(inc))
                        if on_delta:
                            on_delta(str(inc))
    finally:
        if own:
            c.close()
    return "".join(parts).strip()
