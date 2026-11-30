# -*- coding: utf-8 -*-
"""实时字幕的语音识别模型表。

每个模型都是 sherpa-onnx 的一套文件：模型本体 + tokens。选哪个由
config.json 的 live.asr.model 决定，下载、加载、语言校验都读这里。

全语言用 whisper-tiny / whisper-base（99 种语言，104MB / 161MB）；中文、日语
各有一份轻量模型（73~82MB），日常字幕够用，装起来也快。想加模型照着写一行就行。
"""
from __future__ import annotations

from dataclasses import dataclass

from floatisle.core.config import cfg
from floatisle.core import langs
from floatisle.live.paths import MODELS as MODELS_DIR

# silero VAD：所有模型共用
VAD_NAME = "silero_vad.onnx"
VAD_REPO = "R4kSo1997/sherpa-onnx-silero-vad-v5"
VAD_REVISION = "4a6e5a75370a3ca741c950f8feda0dbed11c18ac"
VAD_SIZE = 643_854
VAD_GITHUB = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"


@dataclass(frozen=True)
class AsrModel:
    id: str
    name: str
    folder: str
    kind: str                     # nemo_ctc / transducer / paraformer / sense_voice / whisper
    repo: str
    files: tuple[tuple[str, str, int], ...]   # (仓库里的路径, 本地文件名, 字节数)
    languages: tuple[str, ...]    # 支持的语言代码；("*",) 表示全语言
    size_mb: int
    note: str = ""

    @property
    def local_dir(self):
        return MODELS_DIR / self.folder

    def path(self, local_name: str):
        return self.local_dir / local_name

    def missing(self) -> list[str]:
        """缺的或长度不对的文件（下载中断留下的半截文件也算缺）。"""
        out = []
        for _, name, size in self.files:
            path = self.path(name)
            if not path.is_file() or path.stat().st_size != size:
                out.append(name)
        return out

    def present(self) -> bool:
        return not self.missing()


MODELS: dict[str, AsrModel] = {
    "reazonspeech-ja": AsrModel(
        id="reazonspeech-ja",
        name="日语 · ReazonSpeech 小",
        folder="reazonspeech-k2-v2-ja-en",
        kind="transducer",
        repo="csukuangfj/reazonspeech-k2-v2-ja-en",
        files=(("encoder-epoch-35-avg-1.int8.onnx", "encoder.int8.onnx", 70_876_409),
               ("decoder-epoch-35-avg-1.int8.onnx", "decoder.int8.onnx", 1_308_690),
               ("joiner-epoch-35-avg-1.int8.onnx", "joiner.int8.onnx", 1_033_417),
               ("tokens.txt", "tokens.txt", 26_631)),
        languages=("ja", "en"),
        size_mb=73,
        note="日语轻量版（约 Parakeet 的九分之一），准确率略低",
    ),
    "paraformer-zh-small": AsrModel(
        id="paraformer-zh-small",
        name="中文 · Paraformer 小",
        folder="paraformer-zh-small-2024-03-09",
        kind="paraformer",
        repo="csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09",
        files=(("model.int8.onnx", "model.int8.onnx", 81_828_675),
               ("tokens.txt", "tokens.txt", 75_352)),
        languages=("zh", "yue"),
        size_mb=82,
        note="中文轻量版，准确率略低但省一半",
    ),
    "whisper-tiny": AsrModel(
        id="whisper-tiny",
        name="全语言 · Whisper Tiny",
        folder="whisper-tiny",
        kind="whisper",
        repo="csukuangfj/sherpa-onnx-whisper-tiny",
        files=(("tiny-encoder.int8.onnx", "tiny-encoder.int8.onnx", 12_937_772),
               ("tiny-decoder.int8.onnx", "tiny-decoder.int8.onnx", 89_855_401),
               ("tiny-tokens.txt", "tiny-tokens.txt", 816_730)),
        languages=("*",),
        size_mb=104,
        note="全语言最省，适合清晰人声；嘈杂环境不如 Base",
    ),
    "whisper-base": AsrModel(
        id="whisper-base",
        name="全语言 · Whisper Base",
        folder="whisper-base",
        kind="whisper",
        repo="csukuangfj/sherpa-onnx-whisper-base",
        files=(("base-encoder.int8.onnx", "base-encoder.int8.onnx", 29_120_534),
               ("base-decoder.int8.onnx", "base-decoder.int8.onnx", 130_672_026),
               ("base-tokens.txt", "base-tokens.txt", 816_730)),
        languages=("*",),
        size_mb=161,
        note="99 种语言，含法语/德语/俄语等",
    ),
    "paraformer-zh": AsrModel(
        id="paraformer-zh",
        name="中文 · Paraformer",
        folder="paraformer-zh-2024-03-09",
        kind="paraformer",
        repo="csukuangfj/sherpa-onnx-paraformer-zh-2024-03-09",
        files=(("model.int8.onnx", "model.int8.onnx", 227_330_205),
               ("tokens.txt", "tokens.txt", 75_354)),
        languages=("zh", "yue"),
        size_mb=228,
        note="中文/粤语，速度快",
    ),
    "sense-voice": AsrModel(
        id="sense-voice",
        name="中英日韩粤 · SenseVoice",
        folder="sense-voice-zh-en-ja-ko-yue-2024-07-17",
        kind="sense_voice",
        repo="csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
        files=(("model.int8.onnx", "model.int8.onnx", 239_233_841),
               ("tokens.txt", "tokens.txt", 315_894)),
        languages=("zh", "en", "ja", "ko", "yue"),
        size_mb=240,
        note="东亚五语，带标点",
    ),
    "parakeet-ja": AsrModel(
        id="parakeet-ja",
        name="日语 · Parakeet",
        folder="parakeet-ja-0.6b-int8",
        kind="nemo_ctc",
        repo="csukuangfj/sherpa-onnx-nemo-parakeet-tdt_ctc-0.6b-ja-35000-int8",
        files=(("tokens.txt", "tokens.txt", 28_557),
               ("model.int8.onnx", "model.int8.onnx", 655_542_604)),
        languages=("ja",),
        size_mb=656,
        note="日语专用，延迟最低",
    ),
}

_ALIASES = {
    "parakeet": "parakeet-ja",
    "ja": "parakeet-ja",
    "reazon": "reazonspeech-ja",
    "reazonspeech": "reazonspeech-ja",
    "paraformer": "paraformer-zh",
    "zh": "paraformer-zh",
    "paraformer-small": "paraformer-zh-small",
    "sense_voice": "sense-voice",
    "sensevoice": "sense-voice",
    "whisper": "whisper-tiny",
    "tiny": "whisper-tiny",
    "base": "whisper-base",
}


def resolve(model_id: str | None) -> AsrModel:
    key = str(model_id or "").strip().lower()
    key = _ALIASES.get(key, key)
    return MODELS.get(key) or MODELS["whisper-base"]


def selected() -> AsrModel:
    """当前配置的模型；老配置没写 model 时，已经下过 Parakeet 就继续用它。"""
    value = cfg.get("live.asr.model")
    if not value:
        legacy = cfg.get("live.asr.final_engine")
        if legacy:
            return resolve(str(legacy))
        old = MODELS["parakeet-ja"]
        if old.present():
            return old
        return MODELS["whisper-base"]
    return resolve(str(value))


def supports(model: AsrModel, language: str) -> bool:
    """专用模型只认自己那几种语言；自动检测交给模型自己判断，一律放行。"""
    code = langs.normalize(language, langs.AUTO)
    if code == langs.AUTO or "*" in model.languages:
        return True
    return code in model.languages


def choices() -> list[tuple[str, str]]:
    return [(m.name, m.id) for m in MODELS.values()]


def files(model: AsrModel | None = None) -> list[tuple[str, str, str, int]]:
    """[(本地相对路径, 仓库, 仓库内路径, 大小)]，含 VAD。"""
    m = model or selected()
    out = [(VAD_NAME, VAD_REPO, VAD_NAME, VAD_SIZE)]
    out += [(f"{m.folder}/{name}", m.repo, remote, size) for remote, name, size in m.files]
    return out


def missing(model: AsrModel | None = None) -> list[str]:
    """要下的文件：本地不存在，或长度与声明不符（半截文件重下一遍）。"""
    out = []
    for rel, _, _, size in files(model):
        path = MODELS_DIR / rel
        if not path.is_file() or path.stat().st_size != size:
            out.append(rel)
    return out
