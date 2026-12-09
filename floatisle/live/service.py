# -*- coding: utf-8 -*-
"""实时字幕服务：包装移植来的 Pipeline，供翻译页和灵动岛收起态使用。"""
from __future__ import annotations

import json
import os

from PySide6 import QtCore

from ..core import crash
from ..core.config import cfg, expand


class _LiveConfig:
    """给 Pipeline / Translator 用的配置适配器：读 floatisle config.json 的 live.* 节，
    翻译 Key 与 floatisle 翻译页共用（translate.*，含 provider 与 youdao 凭据）。"""

    _SHARED = ("translate.provider", "translate.base_url", "translate.model",
               "translate.from", "translate.to",
               "translate.youdao.app_key", "translate.youdao.app_secret",
               "translate.youdao.mode", "translate.youdao.llm_option")

    def get(self, path: str, default=None):
        if path == "translate.api_key":
            return _api_key()
        if path in self._SHARED:
            v = cfg.get(path)
            if v not in (None, ""):
                return v
            return default
        v = cfg.get("live." + path)
        return default if v is None else v

    def set(self, path, value, save=True):
        cfg.set("live." + path, value, save)


def _api_key() -> str:
    key = str(cfg.get("translate.api_key") or "").strip()
    if key:
        return key
    src = expand(cfg.get("translate.import_from") or "")
    if src and os.path.exists(src):
        try:
            return str(json.load(open(src, encoding="utf-8")).get("translate", {}).get("api_key") or "")
        except Exception:  # noqa: BLE001
            return ""
    return ""


class LiveService(QtCore.QObject):
    status = QtCore.Signal(str)
    error = QtCore.Signal(str)
    partial = QtCore.Signal(str)                 # 正在说的源语言（流式草稿）
    segment = QtCore.Signal(str, str)            # (sid, 源语言整句)
    live_zh = QtCore.Signal(str, str)            # (sid, 实时译文)
    final_zh = QtCore.Signal(str, str)           # (sid, 最终译文)
    level = QtCore.Signal(float)
    running_changed = QtCore.Signal(bool)
    downloading_changed = QtCore.Signal(bool)    # 正在下载识别模型
    models_changed = QtCore.Signal(bool)         # 模型文件是否已就绪

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pipe = None
        self.running = False
        self._dl = None
        # numpy / sherpa-onnx 导入要 0.5s 以上：启动后在后台预先导入，点「开始聆听」时不卡界面
        from ..core.bg import run_bg
        run_bg(lambda: __import__("floatisle.live.pipeline"))

    def models_present(self) -> bool:
        from .models import selected
        from .paths import MODELS
        return selected().present() and (MODELS / "silero_vad.onnx").is_file()

    def available(self, model_id: str | None = None) -> tuple[bool, str]:
        from .models import resolve, selected, supports
        from .paths import MODELS
        from floatisle.core import langs

        model = resolve(model_id) if model_id else selected()
        src = langs.normalize(cfg.get("translate.from"), "ja")
        # 语言不匹配先说：这种情况下就算下完模型也开不起来，别让用户白下几百 MB
        if not supports(model, src):
            return False, (f"{model.name}不支持{langs.name(src)}；"
                           "请在设置里改源语言，或换一个支持它的模型（全语言选 Whisper）")
        if not model.present():
            return False, f"缺少「{model.name}」识别模型（约 {model.size_mb}MB），请先点「下载模型」"
        if not (MODELS / "silero_vad.onnx").is_file():
            return False, "缺少 VAD 模型，请先点「下载模型」"
        return True, ""

    @property
    def downloading(self) -> bool:
        return bool(self._dl and self._dl.running)

    def toggle(self):
        if self.running:
            self.stop()
        elif not self.downloading:
            self.start_listen()

    def download(self):
        """下载当前模型；下载完不自动开始，由用户再点「开始聆听」。"""
        if self.running or self.downloading:
            return
        from .download import ModelDownloader
        if self._dl is None:
            self._dl = ModelDownloader(self)
            self._dl.progress.connect(lambda f, text: self.status.emit(text))
            self._dl.finished.connect(self._downloaded)
        self.status.emit("正在连接下载服务器…")
        self._dl.start()
        self.downloading_changed.emit(True)

    def cancel_download(self):
        if self._dl is not None:
            self._dl.cancel()

    def start_listen(self):
        if self.running or self.downloading:
            return
        ok, msg = self.available()
        if not ok:
            self.error.emit(msg)
            return
        try:
            # 重依赖（numpy / sherpa-onnx）用到时才导入。装漏了模块级 import 会炸在这里，
            # 而这是「开始聆听」按钮直连的槽——抛出去就是一条未捕获异常，界面没反应。
            from .pipeline import Pipeline
        except Exception as exc:  # noqa: BLE001
            crash.warn("live 依赖缺失: %r" % (exc,))
            self.error.emit(f"实时字幕依赖缺失（{type(exc).__name__}），请重跑 setup.bat 装依赖")
            return
        p = Pipeline(_LiveConfig())
        p.sig_status.connect(self.status)
        p.sig_error.connect(self.error)
        p.sig_partial.connect(self.partial)
        p.sig_segment.connect(lambda seg: self.segment.emit(seg.sid, seg.jp))
        p.sig_live_zh.connect(self.live_zh)
        p.sig_final_zh.connect(self.final_zh)
        p.sig_level.connect(self.level)
        p.finished.connect(lambda p=p: self._finished() if self.pipe is p else None)
        self.pipe = p
        self.running = True
        p.start()
        self.running_changed.emit(True)

    def _downloaded(self, ok: bool, msg: str):
        self.downloading_changed.emit(False)
        self.models_changed.emit(bool(ok and self.models_present()))
        if ok:
            self.status.emit("模型下载完成，点「开始聆听」")
        elif msg != "已取消":
            self.error.emit(msg)

    def clip(self, sid: str):
        for pipe in (self.pipe, getattr(self, "_last_pipe", None)):
            if pipe is not None and sid:
                try:
                    a = pipe.get_clip(sid)
                    if a is not None:
                        return a
                except Exception:  # noqa: BLE001
                    pass
        return None

    def stop(self, wait: bool = False):
        """停止聆听。等待音频线程结束放到后台，不阻塞界面（退出程序时 wait=True）。"""
        p, self.pipe = self.pipe, None
        if p is not None:
            self._last_pipe = p
        self._finished()
        if p is None:
            return
        if wait:
            try:
                p.stop()
            except Exception:  # noqa: BLE001
                pass
            return
        from ..core.bg import run_bg
        self._stopping = p                     # 保持引用直到线程结束
        run_bg(lambda: p.stop(), on_done=lambda _r: setattr(self, "_stopping", None))

    def _finished(self):
        if self.running:
            self.running = False
            self.running_changed.emit(False)
        self.pipe = None

    def start(self):
        pass
