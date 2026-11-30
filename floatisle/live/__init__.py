# -*- coding: utf-8 -*-
"""实时字幕（系统声音 → 静音检测断句 → 多语言识别 → 翻译）。

识别模型和语言对都由 config.json 决定：live.asr.model 选模型，
translate.from / translate.to 选方向；缺模型时翻译页会先让用户下载。
"""
