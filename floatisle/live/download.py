# -*- coding: utf-8 -*-
"""在 floatisle 里直接下载实时字幕模型，不用另开命令行。

- 下载哪个模型由 live.asr.model 决定；文件清单见 floatisle.live.models
- 依次尝试 HF_ENDPOINT 环境变量、huggingface.co、hf-mirror.com（国内镜像）
- 有系统代理（Clash 等）时先走代理，失败再直连
- 断点续传：下载中断后再点一次会接着下（临时文件 *.part）
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import httpx
from PySide6 import QtCore

from .http_util import system_proxy
from .paths import MODELS
from .models import VAD_GITHUB, VAD_REPO, VAD_REVISION, AsrModel, files as model_files, selected


def files(model: AsrModel | None = None) -> list[tuple[str, str, str, int]]:
    """兼容旧调用：[(保存位置, 仓库, 仓库内文件名, 估算字节)]。"""
    return model_files(model)


def missing(model: AsrModel | None = None) -> list[tuple[str, str, str, int]]:
    """还没下全的文件；长度不对的半截文件也算，重新下会覆盖。"""
    out = []
    for item in files(model):
        path = MODELS / item[0]
        if not path.is_file() or path.stat().st_size != item[3]:
            out.append(item)
    return out


def _endpoints() -> list[str]:
    out = []
    for e in (os.environ.get("HF_ENDPOINT"), "https://huggingface.co", "https://hf-mirror.com"):
        e = (e or "").strip().rstrip("/")
        if e and e not in out:
            out.append(e)
    return out


def _urls(repo: str, name: str) -> list[str]:
    revision = VAD_REVISION if repo == VAD_REPO else "main"
    urls = [f"{e}/{repo}/resolve/{revision}/{name}" for e in _endpoints()]
    if name == "silero_vad.onnx":
        urls.insert(1, VAD_GITHUB)
    return urls


def _clients() -> list[httpx.Client]:
    t = httpx.Timeout(20.0, connect=8.0)
    hdr = {"User-Agent": "floatisle"}
    out = []
    px = system_proxy()
    if px:
        out.append(httpx.Client(proxy=px, timeout=t, follow_redirects=True, headers=hdr, trust_env=False))
    out.append(httpx.Client(timeout=t, follow_redirects=True, headers=hdr, trust_env=False))
    return out


class ModelDownloader(QtCore.QObject):
    progress = QtCore.Signal(float, str)     # (0..1, 说明文字)
    finished = QtCore.Signal(bool, str)      # (成功, 失败原因)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._model: AsrModel | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def model(self) -> AsrModel | None:
        return self._model

    def start(self, model: AsrModel | None = None):
        if self.running:
            return
        self._model = model or selected()
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, name="floatisle-models", daemon=True)
        self._thread.start()

    def cancel(self):
        self._cancel.set()

    # ---------------- 后台线程 ----------------
    def _run(self):
        model = self._model or selected()
        todo = missing(model)
        total = sum(f[3] for f in todo) or 1
        done = 0
        clients = _clients()
        try:
            for index, (rel, repo, name, size) in enumerate(todo, 1):
                dest = MODELS / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                err = ""
                for url in _urls(repo, name):
                    for c in clients:
                        try:
                            self._get(c, url, dest, size,
                                      lambda n, d=done: self._report(d + n, total, model, index, len(todo)))
                            err = ""
                            break
                        except _Cancelled:
                            self.finished.emit(False, "已取消")
                            return
                        except Exception as e:  # noqa: BLE001
                            err = f"{type(e).__name__}: {e}"[:160]
                    if dest.exists():
                        break
                if not dest.exists():
                    self.finished.emit(False, "模型下载失败（" + (err or "网络错误") + "），检查网络或代理后再点一次会接着下载")
                    return
                done += size
            self.finished.emit(True, "")
        finally:
            for c in clients:
                c.close()

    def _report(self, n: int, total: int, model: AsrModel, index: int = 1, count: int = 1):
        f = min(1.0, n / total)
        step = f"（{index}/{count} 个文件）" if count > 1 else ""
        self.progress.emit(
            f,
            f"正在下载{model.name} {f * 100:.0f}%{step}（{n / 1e6:.1f} / {total / 1e6:.1f} MB）",
        )

    def _get(self, c: httpx.Client, url: str, dest: Path, size: int, on_bytes):
        part = dest.with_name(dest.name + ".part")
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        with c.stream("GET", url, headers=headers) as r:
            if r.status_code == 416:          # 已经下完
                part.replace(dest)
                self._verify(dest, size, url)
                return
            r.raise_for_status()
            if have and r.status_code != 206:  # 服务器不支持续传：从头下
                have = 0
            with open(part, "ab" if have else "wb") as f:
                n = have
                on_bytes(n)
                for chunk in r.iter_bytes(1 << 20):
                    if self._cancel.is_set():
                        raise _Cancelled()
                    f.write(chunk)
                    n += len(chunk)
                    on_bytes(n)
        # 校验长度：镜像返回半截文件时不能当成下好了
        got = part.stat().st_size
        if got != size:
            part.unlink(missing_ok=True)
            raise ValueError(f"文件长度不符（{got} / {size} 字节）")
        part.replace(dest)

    @staticmethod
    def _verify(dest: Path, size: int, url: str):
        got = dest.stat().st_size
        if got != size:
            dest.unlink(missing_ok=True)
            raise ValueError(f"文件长度不符（{got} / {size} 字节）")


class _Cancelled(Exception):
    pass
