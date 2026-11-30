# -*- coding: utf-8 -*-
"""下载实时字幕所需的识别模型到 models/（程序里不内置任何模型）。

默认下载当前配置的模型（首次是 Whisper Base，约 161MB）+ silero_vad.onnx。
``--model`` 可换/并列下载其它模型，``--list`` 看清单与体积。

用法：
    .venv\\Scripts\\python.exe scripts\\download_models.py
    .venv\\Scripts\\python.exe scripts\\download_models.py --list
    .venv\\Scripts\\python.exe scripts\\download_models.py --model whisper-tiny
    .venv\\Scripts\\python.exe scripts\\download_models.py --model all --dict
国内网络会自动退到 hf-mirror.com，也可先设 HF_ENDPOINT=https://hf-mirror.com
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from floatisle.live import models as live_models  # noqa: E402

MODELS = live_models.MODELS_DIR   # 跟随 config.json 的 live.models_dir


def endpoints() -> list[str]:
    out = []
    for e in (os.environ.get("HF_ENDPOINT"), "https://huggingface.co", "https://hf-mirror.com"):
        e = (e or "").strip().rstrip("/")
        if e and e not in out:
            out.append(e)
    return out


def urls(repo: str, name: str) -> list[str]:
    revision = live_models.VAD_REVISION if repo == live_models.VAD_REPO else "main"
    out = [f"{e}/{repo}/resolve/{revision}/{name}" for e in endpoints()]
    if name == live_models.VAD_NAME:
        out.insert(1, live_models.VAD_GITHUB)
    return out


def fetch(item: tuple[str, str, str, int]) -> bool:
    """下单个文件；有 .part 就续传，下完按字节数校验。"""
    import httpx

    rel, repo, name, size = item
    dest = MODELS / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size == size:
        return True
    part = dest.with_name(dest.name + ".part")
    for url in urls(repo, name):
        try:
            have = part.stat().st_size if part.exists() else 0
            with httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=True,
                              trust_env=True, headers={"User-Agent": "floatisle"}) as c:
                with c.stream("GET", url, headers={"Range": f"bytes={have}-"} if have else {}) as r:
                    if r.status_code == 416:
                        have = 0
                        r.close()
                        part.unlink(missing_ok=True)
                        continue
                    r.raise_for_status()
                    if have and r.status_code != 206:
                        have = 0
                    with open(part, "ab" if have else "wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
            if part.stat().st_size == size:
                part.replace(dest)
                print(f"  ok {rel}")
                return True
            print(f"  长度不符 {part.stat().st_size}/{size}，换下一个地址")
            part.unlink(missing_ok=True)
        except Exception as e:  # noqa: BLE001
            print(f"  失败 {type(e).__name__}: {e}")
    return False


def ensure_model(model) -> bool:
    if model.present():
        print(f"{model.name} 已存在，跳过")
        return True
    todo = [f for f in live_models.files(model)
            if not (MODELS / f[0]).is_file() or (MODELS / f[0]).stat().st_size != f[3]]
    print(f"下载 {model.name}（约 {model.size_mb}MB，{len(todo)} 个文件）")
    ok = True
    for item in todo:
        ok = fetch(item) and ok
    return ok and model.present()


def main() -> int:
    parser = argparse.ArgumentParser(description="下载实时字幕识别模型")
    parser.add_argument("--model", action="append", default=None,
                        help="模型 id（whisper-tiny/whisper-base/parakeet-ja/paraformer-zh/.../all），可重复")
    parser.add_argument("--list", action="store_true", help="只列出可用模型")
    parser.add_argument("--dict", action="store_true", help="同时下载日语词典")
    args = parser.parse_args()

    if args.list:
        current = live_models.selected().id
        for m in live_models.MODELS.values():
            state = "已下载" if m.present() else "未下载"
            mark = "*" if m.id == current else " "
            print(f"{mark} {m.id:20s} {m.name:26s} {m.size_mb:4d}MB  {state}")
        print("（* 是当前设置里选的模型；换模型：设置 → 服务 → 识别模型）")
        return 0

    wanted = args.model or [live_models.selected().id]
    if "all" in wanted:
        picked = list(live_models.MODELS.values())
    else:
        picked = [live_models.resolve(x) for x in wanted]

    MODELS.mkdir(exist_ok=True)
    ok = True
    for m in picked:
        ok = ensure_model(m) and ok

    if args.dict:
        from floatisle.learn import dictionary
        from floatisle.learn.dict_download import download_recommended
        print("下载词典 …")
        d = dictionary.get()
        for z in download_recommended(print):
            print("导入", z.name)
            d.import_yomitan(z)

    print("完成" if ok else "未完成，请检查网络后重试")
    return 0 if ok else 1


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.exit(main())
