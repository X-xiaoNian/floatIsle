# -*- coding: utf-8 -*-
"""文本翻译：DeepSeek（OpenAI 兼容流式）或有道智云（NMT / 大模型流式）。

源语言 / 目标语言由 config.json 的 translate.from / translate.to 决定，
实时字幕也复用这一对设置。provider 由 translate.provider 决定：
  deepseek  读 translate.api_key / base_url / model
  youdao    读 translate.youdao.{app_key, app_secret, mode, llm_option}

信号
  delta(int, str)     (请求 id, 新增片段)
  finished(int, str)  (请求 id, 完整译文)
  failed(int, str)    (请求 id, 友好错误信息)
新请求会让上一个在途请求作废（流读取循环中协作检查，之后不再发出它的信号）。
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time

import httpx
from PySide6 import QtCore

from floatisle.core import langs
from floatisle.core.bg import launch, run_bg, ui
from floatisle.core.config import DATA_DIR, cfg, expand
from floatisle.services import youdao
from floatisle.services.usage import balance_text, record_usage

HISTORY_PATH = DATA_DIR / "translate_history.json"
HISTORY_MAX = 30
DEFAULT_BASE_URL = "https://api.deepseek.com"
TOTAL_DEADLINE_S = 60.0
PROVIDERS = ("deepseek", "youdao")


def pair() -> tuple[str, str]:
    """当前生效的语言对；源和目标是同一种语言时按自动检测处理。"""
    src = langs.normalize(cfg.get("translate.from"), "ja")
    dst = langs.normalize(cfg.get("translate.to"), "zh")
    if dst == langs.AUTO:
        dst = "zh"
    if src == dst:
        src = langs.AUTO
    return src, dst


def system_prompt(src: str = "ja", dst: str = "zh") -> str:
    """文本翻译的 system prompt：日语→中文保留原来的专门规则，其他语言走通用规则。"""
    s = langs.prompt_name(src)
    d = langs.name(dst)
    lines = [
        f"你是专业的翻译。把用户给出的{s}文本翻译成{d}。",
        "要求：",
        "1. 只输出译文，不加解释、原文、引号或任何前后缀。",
        f"2. 译文自然、简洁，符合{d}表达习惯；保留原文的语气、情绪、敬语层次、时态、否定和疑问。",
        f"3. 保留原文的段落与换行结构；专有名词、作品名、人名使用{d}通行译法，没有通行译法时音译或保留原文。",
        "4. 网络用语与俚语按语境意译，不要逐字硬译。",
        "5. 原文省略主语时不擅自补出；句子没说完时保留未完成的语气。",
    ]
    if langs.normalize(src, langs.AUTO) == "ja" and langs.normalize(dst, langs.AUTO) == "zh":
        lines.append("6. 网络用语参考：草→笑死，エモい→戳心，推し→本命，やばい 按褒贬译为「绝了/不妙」。")
        lines.append("7. 如果输入只是一个日语单词或短词组：第一行给出中文释义；第二行写「读音：假名」并附一句简短的补充释义（词性或用法）。")
        lines.append("8. 如果输入不是日语，也照样翻译成简体中文。")
    elif langs.normalize(dst, langs.AUTO) == "zh":
        lines.append("6. 如果输入只是一个单词或短词组：第一行给出中文释义；第二行附一句简短的词性或用法说明，不要编造读音。")
        lines.append(f"7. 如果输入语言与设定的源语言（{s}）不一致，也照样翻译成{d}。")
    else:
        lines.append(f"6. 如果输入只是一个单词或短词组：第一行给出{d}释义；第二行附一句简短的词性或用法说明，不要编造读音。")
        lines.append(f"7. 如果输入语言与设定的源语言（{s}）不一致，也照样翻译成{d}。")
    return "\n".join(lines)


SYSTEM_PROMPT = system_prompt("ja", "zh")


class _Cancelled(Exception):
    pass


def friendly_error(e: Exception) -> str:
    if isinstance(e, youdao.YoudaoError):
        return str(e)
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        hints = {400: "请求格式错误", 401: "API Key 无效", 402: "DeepSeek 余额不足", 403: "无权限",
                 404: "模型名不对", 422: "请求参数错误", 429: "请求过于频繁", 500: "服务端出错", 503: "服务繁忙"}
        return hints.get(code, f"HTTP {code}")
    if isinstance(e, httpx.TimeoutException):
        return "请求超时"
    if isinstance(e, httpx.ConnectError):
        return "无法连接翻译服务"
    if isinstance(e, TimeoutError):
        return "翻译超时"
    return str(e)[:160] or e.__class__.__name__


def provider() -> str:
    name = str(cfg.get("translate.provider") or "deepseek").strip().lower()
    return name if name in PROVIDERS else "deepseek"


def youdao_creds() -> youdao.Credentials:
    return youdao.Credentials(app_key=str(cfg.get("translate.youdao.app_key") or "").strip(),
                              app_secret=str(cfg.get("translate.youdao.app_secret") or "").strip())


class TranslateService(QtCore.QObject):
    delta = QtCore.Signal(int, str)
    finished = QtCore.Signal(int, str)
    failed = QtCore.Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        ui(lambda: None)  # 确保 bg 回调 invoker 在主线程创建
        self._client: httpx.Client | None = None
        self._client_lock = threading.Lock()
        self._seq = 0
        self._current = 0
        self._imported: dict | None = None
        self.history: list[dict] = self._load_history()

    def start(self):
        pass

    def stop(self):
        self._current = -1  # 作废在途请求
        with self._client_lock:
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001
                    pass
                self._client = None

    # ---------- settings ----------
    def _settings(self) -> tuple[str, str, str]:
        key = str(cfg.get("translate.api_key") or "").strip()
        base = str(cfg.get("translate.base_url") or "").strip()
        model = str(cfg.get("translate.model") or "").strip()
        if not key:
            imp = self._import_settings()
            key = imp.get("api_key", "")
            base = imp.get("base_url") or base
            model = imp.get("model") or model
        return key, (base or DEFAULT_BASE_URL).rstrip("/"), model or "deepseek-flash"

    def _import_settings(self) -> dict:
        """从 译声 的 config.json 读取 translate.*（仅内存，不写回我们的配置）。"""
        if self._imported is not None:
            return self._imported
        out: dict = {}
        path = expand(cfg.get("translate.import_from") or "")
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    t = (json.load(f) or {}).get("translate") or {}
                out = {"api_key": str(t.get("api_key") or "").strip(),
                       "base_url": str(t.get("base_url") or "").strip(),
                       "model": str(t.get("model") or "").strip()}
            except Exception:  # noqa: BLE001
                out = {}
        if out.get("api_key"):
            self._imported = out  # 找到 key 才缓存；没找到时下次再读（用户可能稍后配置）
        return out

    def has_key(self) -> bool:
        if provider() == "youdao":
            return youdao_creds().ok()
        return bool(self._settings()[0])

    def balance(self) -> str:
        if provider() == "youdao":
            return youdao.balance_text(youdao_creds())
        key, base, _ = self._settings()
        return balance_text(key, base)

    def _http(self) -> httpx.Client:
        with self._client_lock:
            if self._client is None or self._client.is_closed:
                self._client = httpx.Client(
                    timeout=httpx.Timeout(30.0, connect=8.0, read=20.0), follow_redirects=True,
                    limits=httpx.Limits(max_connections=4, max_keepalive_connections=4, keepalive_expiry=120))
            return self._client

    # ---------- translate ----------
    def translate(self, text: str) -> int:
        self._seq += 1
        rid = self._seq
        self._current = rid
        text = (text or "").strip()
        if not text:
            QtCore.QTimer.singleShot(0, lambda: self.failed.emit(rid, "没有要翻译的文字"))
            return rid
        run_bg(self._work, rid, text)
        return rid

    def cancel(self):
        self._current = 0

    def _alive(self, rid: int) -> bool:
        return self._current == rid

    def _work(self, rid: int, text: str):
        if not self._alive(rid):
            return  # 还没开始就已被更新的请求取代
        try:
            if provider() == "youdao":
                out = self._work_youdao(rid, text)
            else:
                out = self._work_deepseek(rid, text)
        except _Cancelled:
            return
        except Exception as e:  # noqa: BLE001
            if self._alive(rid):
                self.failed.emit(rid, friendly_error(e))
            return
        if out is None or not self._alive(rid):
            return
        self.finished.emit(rid, out)
        ui(lambda: self._add_history(text, out))

    def _work_youdao(self, rid: int, text: str) -> str | None:
        creds = youdao_creds()
        if not creds.ok():
            raise RuntimeError("未设置有道 app_key / app_secret（config.json → translate.youdao）")
        mode = str(cfg.get("translate.youdao.mode") or "nmt").strip().lower()
        deadline = time.monotonic() + TOTAL_DEADLINE_S
        src, dst = pair()
        from_code, to_code = langs.youdao(src), langs.youdao(dst)

        def checkpoint():
            if not self._alive(rid):
                raise _Cancelled()
            if time.monotonic() > deadline:
                raise TimeoutError()

        if mode == "llm":
            out = youdao.llm(text, creds, prompt=youdao.prompt_for(src, dst),
                             from_=from_code, to=to_code,
                             option=int(cfg.get("translate.youdao.llm_option") or 0),
                             on_delta=lambda piece: self.delta.emit(rid, piece),
                             checkpoint=checkpoint, client=self._http())
        else:
            # NMT 不支持流式：请求期间界面停在「翻译中…」，拿到结果一次给全
            out = youdao.nmt(text, creds, from_=from_code, to=to_code, client=self._http())
            checkpoint()
        if not out:
            raise RuntimeError("有道未返回译文")
        return out

    def _work_deepseek(self, rid: int, text: str) -> str | None:
        usage = None
        base = DEFAULT_BASE_URL
        try:
            key, base, model = self._settings()
            if not key:
                raise RuntimeError("未设置 DeepSeek API Key（config.json → translate.api_key）")
            src, dst = pair()
            payload = {
                "model": model,
                "messages": [{"role": "system", "content": system_prompt(src, dst)},
                             {"role": "user", "content": text}],
                "temperature": 1.0,
                "thinking": {"type": "disabled"},
                "max_tokens": max(256, min(4000, len(text) * 3 + 200)),
                "stream": True,
            }
            if base in (DEFAULT_BASE_URL, DEFAULT_BASE_URL + "/v1"):
                payload["stream_options"] = {"include_usage": True}
            deadline = time.monotonic() + TOTAL_DEADLINE_S
            parts: list[str] = []
            with self._http().stream("POST", base + "/chat/completions", json=payload,
                                     headers={"Authorization": f"Bearer {key}"}) as r:
                if r.status_code >= 400:
                    r.read()
                    r.raise_for_status()
                for line in r.iter_lines():
                    if not self._alive(rid):
                        raise _Cancelled()
                    if time.monotonic() > deadline:
                        raise TimeoutError()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        continue
                    if obj.get("usage"):
                        usage = obj["usage"]
                    choices = obj.get("choices") or []
                    piece = str((choices[0].get("delta") or {}).get("content") or "") if choices else ""
                    if piece:
                        parts.append(piece)
                        self.delta.emit(rid, piece)
            out = "".join(parts).strip()
            if not out:
                raise RuntimeError("DeepSeek 未返回译文")
            return out
        finally:
            if usage:
                record_usage(base, usage)

    # ---------- history ----------
    def _load_history(self) -> list[dict]:
        try:
            h = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
            return [x for x in h if isinstance(x, dict)][:HISTORY_MAX]
        except Exception:  # noqa: BLE001
            return []

    def _add_history(self, src: str, dst: str):
        self.history = [h for h in self.history if h.get("src") != src]
        self.history.insert(0, {"src": src[:2000], "dst": dst[:4000], "time": time.time()})
        del self.history[HISTORY_MAX:]
        try:
            tmp = HISTORY_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.history, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, HISTORY_PATH)
        except Exception:  # noqa: BLE001
            pass

    def clear_history(self):
        self.history = []
        try:
            HISTORY_PATH.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    # ---------- live subtitle app ----------
    def launch_live(self) -> bool:
        """启动 译声（实时字幕）并显示主窗口。

        译声默认启动到托盘（没有可见窗口），必须带 --show；已在运行时它的单实例逻辑会把窗口带到前台。
        """
        folder = expand(cfg.get("translate.live_app") or "")
        if not folder or not os.path.isdir(folder):
            return False
        pyw = os.path.join(folder, ".venv", "Scripts", "pythonw.exe")
        if os.path.exists(pyw):
            try:
                subprocess.Popen([pyw, "-X", "utf8", "-m", "jpsub.main", "--show"], cwd=folder,
                                 creationflags=0x00000008 | 0x00000200)
                return True
            except OSError:
                pass
        for name in os.listdir(folder):
            if name.lower().endswith(".exe") and os.path.isfile(os.path.join(folder, name)):
                return launch(os.path.join(folder, name), ["--show"])
        return False
