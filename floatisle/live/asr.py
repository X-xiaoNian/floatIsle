# -*- coding: utf-8 -*-
"""语音识别引擎：按 live.asr.model 选择 Parakeet / Paraformer / SenseVoice / Whisper。"""
from __future__ import annotations

import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from floatisle.core import langs
from floatisle.core.config import cfg
from .audio import normalize_gain
from .models import MODELS, AsrModel, resolve, selected


@dataclass
class AsrResult:
    text: str
    seconds: float
    audio_seconds: float

    @property
    def rtf(self) -> float:
        return self.seconds / self.audio_seconds if self.audio_seconds > 0 else 0.0


def _sense_language(model: AsrModel, language: str) -> str:
    code = langs.normalize(language, langs.AUTO)
    return code if code in model.languages else "auto"


def _whisper_language(language: str) -> str:
    # 空串交给 Whisper 自动检测
    return langs.whisper(language)


class _Offline:
    """sherpa-onnx 离线识别器的统一包装。"""

    def __init__(self, model: AsrModel, num_threads: int, language: str):
        self.model = model
        self.num_threads = num_threads
        self.language = language
        self._recognizer = None

    def load(self) -> None:
        if self._recognizer is not None:
            return
        missing = self.model.missing()
        if missing:
            raise FileNotFoundError(
                f"{self.model.name}识别模型不完整（缺 {', '.join(missing)}），请先在翻译页下载模型"
            )
        import sherpa_onnx

        folder = self.model.local_dir
        if self.model.kind == "nemo_ctc":
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
                model=str(folder / "model.int8.onnx"),
                tokens=str(folder / "tokens.txt"),
                num_threads=self.num_threads,
            )
        elif self.model.kind == "paraformer":
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
                paraformer=str(folder / "model.int8.onnx"),
                tokens=str(folder / "tokens.txt"),
                num_threads=self.num_threads,
            )
        elif self.model.kind == "sense_voice":
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(folder / "model.int8.onnx"),
                tokens=str(folder / "tokens.txt"),
                num_threads=self.num_threads,
                language=_sense_language(self.model, self.language),
                use_itn=True,
            )
        elif self.model.kind == "transducer":
            names = [name for _, name, _ in self.model.files]

            def pick(*candidates):
                for cand in candidates:
                    if cand in names:
                        return str(folder / cand)
                raise FileNotFoundError(f"{self.model.name}缺少 {candidates[0]}，请重新下载模型")

            self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=pick("encoder.int8.onnx"),
                decoder=pick("decoder.int8.onnx"),
                joiner=pick("joiner.int8.onnx"),
                tokens=pick("tokens.txt"),
                num_threads=self.num_threads,
            )
        elif self.model.kind == "whisper":
            # 文件名带模型后缀（base- / tiny-），从注册表里取，别写死
            names = [name for _, name, _ in self.model.files]
            enc = next(n for n in names if n.endswith("-encoder.int8.onnx"))
            dec = next(n for n in names if n.endswith("-decoder.int8.onnx"))
            tok = next(n for n in names if n.endswith("-tokens.txt"))
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
                encoder=str(folder / enc),
                decoder=str(folder / dec),
                tokens=str(folder / tok),
                num_threads=self.num_threads,
                language=_whisper_language(self.language),
                task="transcribe",
                tail_paddings=-1,
            )
        else:  # pragma: no cover - 注册表里不会出现
            raise ValueError(f"不支持的识别模型类型：{self.model.kind}")

    def transcribe(self, samples: np.ndarray) -> AsrResult:
        self.load()
        started = time.perf_counter()
        stream = self._recognizer.create_stream()
        stream.accept_waveform(16000, normalize_gain(samples))
        self._recognizer.decode_stream(stream)
        text = stream.result.text.strip()
        seconds = time.perf_counter() - started
        return AsrResult(text=text, seconds=seconds, audio_seconds=len(samples) / 16000)


class FinalASR:
    """保留原统一入口；engine 现在是 live.asr.model 里的模型 id。"""

    def __init__(self, engine: str | None = None, num_threads: int = 6,
                 language: str | None = None, cloud=None):  # noqa: ARG002
        self.model = resolve(engine) if engine else selected()
        self.engine = self.model.id
        self.language = langs.normalize(
            language if language else cfg.get("translate.from", "ja"), "ja")
        self.num_threads = num_threads
        self._impl = None
        self._lock = threading.RLock()

    def load(self) -> None:
        with self._lock:
            if self._impl is None:
                impl = _Offline(self.model, self.num_threads, self.language)
                impl.load()
                self._impl = impl

    def transcribe(self, samples: np.ndarray, context: str = "") -> AsrResult:  # noqa: ARG002
        with self._lock:
            self.load()
            return self._impl.transcribe(samples)

    @staticmethod
    def available(engine: str | None = None) -> bool:
        return resolve(engine).present() if engine else selected().present()


def decode_wav(path: str | Path) -> np.ndarray:
    """读取 16-bit PCM WAV，转换为 16kHz 单声道 float32。"""
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate()
        frames = handle.getnframes()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        raw = handle.readframes(frames)
    if width != 2:
        raise ValueError("仅支持 16bit PCM wav")
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if rate != 16000:
        import soxr

        data = soxr.resample(data, rate, 16000)
    return data.astype(np.float32)
