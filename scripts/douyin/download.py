#!/usr/bin/env python3
"""
download.py — 兼容层（thin shim）

⚠️ 本文件已**不再承载业务逻辑**。2026-09-23 精简重构后：

    · 传输原语、来源链引擎、媒体规格表  → `media.py`
    · 命名清洗                          → `naming.py`

保留本文件的唯一目的：不让历史上引用过 `download.xxx` 的外部脚本断掉。
新代码请直接 `import media`。

被保留的旧名字（全部转发到 media）：
    run()                → media.fetch_all()（且现在接受 meta **dict 或路径**）
    download_video/mp3/audio/cover/images
    extract_mp3          → media.transcode_mp3（旧名，与 CLI 文件名撞车的那个）
    fetch_mp3_from_url   → media.src_audio_url 的单目标封装
    detect_what / http_download / find_ffmpeg / probe_* / pick_mp3_bitrate
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import media  # noqa: E402
from media import (  # noqa: F401  —— 直接转出的公共 API
    Ctx, FIXED_NAMES, IMAGES_ID, MP3_ID, SOURCES, SOURCE_FILTERS, SPECS, STEM_SUFFIXES,
    VIDEO_ID, WAV_ID, COVER_ID, detect_what, download_images, find_ffmpeg,
    fetch_media, http_download, looks_like_mp3, looks_like_mp4, pick_mp3_bitrate,
    plan_mp3_source, probe_audio_kbps, probe_duration, to_wav, transcode_mp3,
)

# 旧名别名（`_looks_like_*` 与 `extract_mp3` 都是历史名字）
_looks_like_mp4 = looks_like_mp4
_looks_like_mp3 = looks_like_mp3
extract_mp3 = transcode_mp3


def fetch_mp3_from_url(meta: dict, dest: Path, bitrate: str = "") -> dict:
    """兼容包装：只走音频直链取 MP3（失败抛错，由调用方决定是否回退抽轨）。"""
    ctx = Ctx(meta=meta, outdir=Path(dest).parent, dest=Path(dest), bitrate=bitrate)
    return media.src_audio_url(ctx)


def download_video(meta: dict, outdir: Path, stem: str = "") -> dict:
    """兼容包装：视频来源链（cdn → yt-dlp）。"""
    ctx = Ctx(meta=meta, outdir=Path(outdir), dest=media.dest_for(VIDEO_ID, Path(outdir), stem),
              stem=stem)
    return fetch_media(VIDEO_ID, ctx)


def download_mp3(meta: dict, outdir: Path, video: dict = None,
                 bitrate: str = "", source: str = "auto", stem: str = "") -> dict:
    """兼容包装：MP3 来源链（音频直链 → 视频抽轨）。"""
    outdir = Path(outdir)
    ctx = Ctx(meta=meta, outdir=outdir, dest=media.dest_for(MP3_ID, outdir, stem),
              stem=stem, bitrate=bitrate, video=video)
    r = fetch_media(MP3_ID, ctx, source)
    if video and video.get("path") and r.get("via") != "video-transcode":
        r.setdefault("video_kept", str(video["path"]))     # 直链成功，视频仍保留
    return r


def download_audio(meta: dict, outdir: Path, video: dict = None, stem: str = "") -> dict:
    """兼容包装：WAV 来源链（视频抽轨 → 音频直链兜底）。"""
    outdir = Path(outdir)
    ctx = Ctx(meta=meta, outdir=outdir, dest=media.dest_for(WAV_ID, outdir, stem),
              stem=stem, video=video)
    return fetch_media(WAV_ID, ctx)


def download_cover(meta: dict, outdir: Path, stem: str = "") -> dict:
    """兼容包装：封面。"""
    outdir = Path(outdir)
    ctx = Ctx(meta=meta, outdir=outdir, dest=media.dest_for(COVER_ID, outdir, stem), stem=stem)
    return fetch_media(COVER_ID, ctx)


def run(meta_path, outdir, what: str = "auto", bitrate: str = "",
        mp3_source: str = "auto", stem: str = "") -> dict:
    """兼容包装：取齐一个 meta 要求的全部媒体并回写 meta.json。

    `meta_path` 现在**可以是 dict 也可以是路径** —— 入口层因此不必再落一个
    `_meta_in.json` 种子文件再删掉了。
    """
    if isinstance(meta_path, dict):
        meta = dict(meta_path)
    else:
        meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    return media.fetch_all(meta, Path(outdir), what=what, stem=stem,
                           bitrate=bitrate, source=mp3_source)
