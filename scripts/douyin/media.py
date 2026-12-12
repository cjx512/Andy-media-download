#!/usr/bin/env python3
"""
media.py — 媒体获取合并层（传输原语 + 来源链引擎 + 媒体规格表）

**设计要点**：mp4 与 mp3 的下载原本写成两个独立函数（`download_video` / `download_mp3`），
且 mp3 那条「直链优先、失败退视频抽轨」的逻辑在 `download.py` 与 `extract_mp3.py` 里
各写了一遍。实际上二者是同构的 —— 都是「**有序来源链 + 逐个尝试**」：

    video : cdn 直链  →  yt-dlp 打页面
    mp3   : 音频直链  →  从本地视频抽轨

差别只有四个可参数化维度：**取源字段 / 校验器 / 兜底动作 / 后处理**。
所以这里把这条链抽成一份引擎，5 种媒体各自用「规格声明」接入（见 `SPECS`）。
新增媒体类型 = 加一条声明 + 一个校验器，不再新增下载函数。

产物命名有两种模式：
  · 固定名（`stem=""`）    → `video.mp4` / `audio.mp3` / `audio.wav` / `cover.jpg`
  · 目标名（给了 `stem`）  → `<stem>.mp4` / `<stem>.mp3` / `<stem>_封面.jpg`

后者是给批量模式用的：**路径从生成那一刻就是对的**，不再需要「先落固定名 → 再改名 →
再回写 meta 路径」那条纠错链路。

⚠️ 契约冻结项（下游技能依赖，不得随意改）：
    `local_files` 键名、`via` 取值枚举、固定文件名、`meta.json` 字段名。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402

VIDEO_ID = "video"
MP3_ID = "mp3"
WAV_ID = "audio"
COVER_ID = "cover"
IMAGES_ID = "images"

# ---- 固定名（无 stem 时）与后缀（有 stem 时）。冻结，勿改 ----
FIXED_NAMES = {
    VIDEO_ID: "video.mp4",
    MP3_ID: "audio.mp3",
    WAV_ID: "audio.wav",
    COVER_ID: "cover.jpg",
}
STEM_SUFFIXES = {
    VIDEO_ID: ".mp4",
    MP3_ID: ".mp3",
    WAV_ID: ".wav",
    COVER_ID: "_封面.jpg",
    IMAGES_ID: "_images",
}


# ================================================================ 传输原语
def find_ffmpeg() -> str:
    """优先 imageio-ffmpeg 自带的静态二进制（自带 libmp3lame），其次系统 ffmpeg。"""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    return shutil.which("ffmpeg") or ""


def http_download(url: str, dest: Path, headers: dict = None,
                  timeout: int = None) -> int:
    """流式下载到 dest，返回字节数。带体积上限保护（DOUYIN_MAX_FILE_MB）。"""
    timeout = timeout or config.TIMEOUT
    h = dict(config.CDN_HEADERS)
    if headers:
        h.update(headers)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cap = config.MAX_FILE_MB * 1024 * 1024 if config.MAX_FILE_MB else 0
    tmp = dest.with_suffix(dest.suffix + ".part")
    with requests.get(url, headers=h, stream=True, timeout=timeout) as r:
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        got = 0
        with tmp.open("wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 16):
                if not chunk:
                    continue
                got += len(chunk)
                if cap and got > cap:
                    f.close()
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError(f"超过体积上限 {config.MAX_FILE_MB}MB")
                f.write(chunk)
    tmp.replace(dest)
    return got


_KBPS_RE = re.compile(r"Audio:.*?(\d+)\s*kb/s", re.S)
_DUR_RE = re.compile(r"Duration:\s*(\d+):(\d+):([\d.]+)")


def probe_duration(src: Path, ffmpeg: str = "") -> float:
    """探测媒体时长（秒）。ffprobe 优先，缺失时解析 `ffmpeg -i` 的 stderr。失败返回 0.0。"""
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            out = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(src)],
                capture_output=True, text=True, timeout=60).stdout.strip()
            if out:
                return float(out)
        except Exception:
            pass
    ff = ffmpeg or find_ffmpeg()
    if ff:
        try:
            r = subprocess.run([ff, "-hide_banner", "-i", str(src)],
                               capture_output=True, text=True, timeout=60)
            m = _DUR_RE.search(r.stderr or "")
            if m:
                h, mi, s = m.groups()
                return int(h) * 3600 + int(mi) * 60 + float(s)
        except Exception:
            pass
    return 0.0


def probe_audio_kbps(src: Path, ffmpeg: str = "") -> int:
    """探测源音轨码率（kbps）。两者都拿不到（或无音轨）返回 0，调用方据此退默认档。"""
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            out = subprocess.run(
                [ffprobe, "-v", "error", "-select_streams", "a:0",
                 "-show_entries", "stream=bit_rate", "-of", "default=nw=1:nk=1",
                 str(src)],
                capture_output=True, text=True, timeout=60).stdout.strip()
            if out.isdigit() and int(out) > 0:
                return int(out) // 1000
        except Exception:
            pass
    ff = ffmpeg or find_ffmpeg()
    if ff:
        try:
            r = subprocess.run([ff, "-hide_banner", "-i", str(src)],
                               capture_output=True, text=True, timeout=60)
            m = _KBPS_RE.search(r.stderr or "")
            if m:
                return int(m.group(1))
        except Exception:
            pass
    return 0


def pick_mp3_bitrate(src_kbps: int, override: str = "") -> tuple:
    """决定 MP3 码率。返回 (ffmpeg 用的码率串, 人类可读说明)。

    默认 auto：按源码率 ×`config.MP3_AUTO_FACTOR` 在档位表里就近向上取档。
    固定 192k 会让 52k 音轨产出「体积翻 3 倍、音质毫无提升」的虚胖文件。
    """
    ov = (override or config.MP3_BITRATE or "auto").strip().lower()
    if ov not in ("", "auto"):
        v = ov.rstrip("k")
        if not v.isdigit() or int(v) <= 0:
            raise ValueError(f"无法识别的码率：{override!r}（示例：128 / 192k / auto）")
        return f"{v}k", f"指定 {v}k"
    if not src_kbps:
        return "192k", "源码率未知 → 默认 192k"
    want = src_kbps * config.MP3_AUTO_FACTOR
    ladder = config.MP3_BITRATE_LADDER
    pick = next((b for b in ladder if b >= want), ladder[-1])
    return f"{pick}k", f"源码率 {src_kbps}k ×{config.MP3_AUTO_FACTOR} → {pick}k"


def looks_like_mp4(p: Path) -> bool:
    """mp4 文件头前 12 字节必含 'ftyp'；挡掉误存的错误页/JSON。"""
    p = Path(p)
    if not p.exists() or p.stat().st_size < 4096:
        return False
    with p.open("rb") as f:
        head = f.read(16)
    return b"ftyp" in head or head[:2] in (b"\x00\x00", b"\x1a\x45")


def looks_like_mp3(p: Path) -> bool:
    """MP3 文件头：ID3 标签或 MPEG 帧同步。"""
    p = Path(p)
    if not p.exists() or p.stat().st_size < 1024:
        return False
    with p.open("rb") as f:
        head = f.read(4)
    return head[:3] == b"ID3" or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)


# ================================================================ 转码 / 抽轨
def transcode_mp3(src: Path, dest: Path, bitrate: str = "", meta: dict = None) -> dict:
    """从本地媒体抽音轨转 MP3。不清除源文件。

    原来的函数名叫 `extract_mp3`，与 CLI 文件 `extract_mp3.py` 撞车，
    阅读与 IDE 跳转都容易混 —— 这里改名 `transcode_mp3`。
    """
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("找不到 ffmpeg（既无 imageio-ffmpeg 也无系统 ffmpeg）")
    src, dest = Path(src), Path(dest)
    if not src.exists():
        raise RuntimeError(f"源文件不存在：{src}")
    src_kbps = probe_audio_kbps(src, ffmpeg)
    br, note = pick_mp3_bitrate(src_kbps, bitrate)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(src), "-vn",
           "-acodec", "libmp3lame", "-b:a", br]
    for tag, key in (("title", "title"), ("artist", "author")):   # 顺带写 ID3
        val = (meta or {}).get(key)
        if val:
            cmd += ["-metadata", f"{tag}={val}"]
    cmd += ["-f", "mp3", str(dest)]          # -f 必要：dest 可能是 .part 等非 .mp3 名
    subprocess.run(cmd, check=True, timeout=1800)
    if not looks_like_mp3(dest):
        dest.unlink(missing_ok=True)
        raise RuntimeError("ffmpeg 产物不是合法 MP3（源可能没有音轨）")
    return {"path": str(dest), "bytes": dest.stat().st_size, "via": "ffmpeg-mp3",
            "bitrate": br, "source_kbps": src_kbps, "note": note}


_SIZE_RE = re.compile(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})")


def probe_video_size(src: Path, ffmpeg: str = "") -> tuple:
    """探测视频真实分辨率，返回 (w, h)。拿不到返回 (0, 0)。

    用途：抖音**并非每次都给同一档位** —— 实测同一链接连续下载，
    多数时候拿到 720x1280（`br=1431`），偶发拿到 576x1024（`br=958`）。
    下载后记下真实分辨率，才能回头发现「这条怎么糊了」。
    """
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            out = subprocess.run(
                [ffprobe, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0",
                 str(src)],
                capture_output=True, text=True, timeout=60).stdout.strip()
            if "x" in out:
                w, h = out.split("x")[:2]
                if w.isdigit() and h.isdigit():
                    return int(w), int(h)
        except Exception:
            pass
    ff = ffmpeg or find_ffmpeg()
    if ff:
        try:
            r = subprocess.run([ff, "-hide_banner", "-i", str(src)],
                               capture_output=True, text=True, timeout=60)
            m = _SIZE_RE.search(r.stderr or "")
            if m:
                return int(m.group(1)), int(m.group(2))
        except Exception:
            pass
    return 0, 0


def to_wav(src: Path, dest: Path) -> dict:
    """抽 16k 单声道 WAV（口播转写的标准输入）。"""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("找不到 ffmpeg（既无 imageio-ffmpeg 也无系统 ffmpeg）")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(src), "-vn",
                    "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", str(dest)],
                   check=True, timeout=300)
    return {"path": str(dest), "bytes": dest.stat().st_size, "via": "ffmpeg-from-video"}


# ================================================= MP3 来源决策（唯一实现）
@dataclass
class Mp3Plan:
    """对「这条素材的 MP3 会怎么取」的**纯预测**，不含任何 I/O。

    `--dry-run` 与真实执行**共用本函数**，所以预告与实做不会漂移
    （历史上 dry-run 曾用另一套独立分支预测同一件事）。
    """
    has_url: bool = False
    url_is_mp3: bool = False
    explicit_bitrate: bool = False
    predicted_native: bool = False
    url_note: str = ""
    fallback_note: str = ""

    @property
    def summary(self) -> str:
        if self.has_url and self.predicted_native:
            return "音频直链 audio_url → 原样保存（零转码，保真）"
        if self.has_url:
            return f"音频直链 audio_url → 转码为 MP3（{self.url_note}）"
        return f"本地视频抽轨（ffmpeg）（{self.fallback_note}）"


def plan_mp3_source(meta: dict, bitrate: str = "") -> Mp3Plan:
    """预判 MP3 取用路径。判断依据与 `src_audio_url` 的真实分支一致。"""
    url = (meta or {}).get("audio_url") or ""
    explicit = bool((bitrate or "").strip()) and (bitrate or "").strip().lower() != "auto"
    url_path = (url.split("?")[0] or "").lower()
    url_is_mp3 = url_path.endswith(".mp3")
    p = Mp3Plan(has_url=bool(url), url_is_mp3=url_is_mp3, explicit_bitrate=explicit,
                predicted_native=bool(url and url_is_mp3 and not explicit))
    # 转码档位要等真实源码率才能定，预览只报「按源码率自适应」或用户指定的固定值
    br_hint = f"指定 {bitrate.strip()}" if explicit else "按源码率自适应"
    if p.has_url and not p.predicted_native:
        p.url_note = br_hint
    p.fallback_note = br_hint
    return p


# ================================================================ 来源实现
@dataclass
class Ctx:
    """一次媒体获取的上下文。来源函数统一签名 `fn(ctx) -> dict`。"""
    meta: dict
    outdir: Path
    dest: Path = None
    stem: str = ""
    bitrate: str = ""
    video: dict = None
    note: str = ""
    extra: dict = field(default_factory=dict)

    def alt(self, ext: str) -> Path:
        """与 dest 同 stem、换扩展名（降级产物用，如 audio.wav → audio.m4a）。"""
        if self.stem:
            return self.outdir / f"{self.stem}{ext}"
        return self.outdir / f"audio{ext}"


# ---- 视频 ----
def src_cdn(ctx: Ctx) -> dict:
    """CDN 无水印直链（免签名免 cookie）。"""
    url = (ctx.meta or {}).get("video_url") or ""
    if not url:
        raise RuntimeError("meta 里没有 video_url")
    n = http_download(url, ctx.dest)
    if not looks_like_mp4(ctx.dest):
        ctx.dest.unlink(missing_ok=True)
        raise RuntimeError("CDN 直链返回的不是 mp4")
    return {"path": str(ctx.dest), "bytes": n, "via": "cdn-direct"}


def src_ytdlp(ctx: Ctx) -> dict:
    """兜底：yt-dlp 直接打页面 URL（在能过风控的环境下有效）。"""
    page = (ctx.meta or {}).get("source_url") or ""
    if not page:
        raise RuntimeError("meta 里没有 source_url")
    ytdlp = shutil.which("yt-dlp") or str(Path(sys.executable).parent / "yt-dlp")
    ck = next((p for p in config.COOKIE_PATHS if p.exists()), None)
    cmd = [ytdlp, "--no-progress", "-o", str(ctx.dest)]
    if ck:
        cmd += ["--cookies", str(ck)]
    cmd.append(page)
    subprocess.run(cmd, check=True, timeout=600,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if not looks_like_mp4(ctx.dest):
        raise RuntimeError("yt-dlp 产物不是 mp4")
    return {"path": str(ctx.dest), "bytes": ctx.dest.stat().st_size, "via": "yt-dlp"}


# ---- MP3 ----
def src_audio_url(ctx: Ctx) -> dict:
    """从 `audio_url`（= `aweme_detail.music.play_url`）取 MP3。

    实测（2026-09-23）：直链下到的是**完整音轨**，不是 BGM 循环 ——
    8/8 条与视频等长（误差 <0.5s），码率 192k/128k，远高于视频内嵌音轨的 51.8k；
    07 号那句「我找的是贵公司，又不是穷公司」视频音轨转写错成「全公司」，
    **音频直链转写正确** —— 高码率直链连 ASR 都更准。

    分支：直链本身就是 mp3 且未显式指定码率 → **原样落盘，零转码**（保真且最快）；
          是 m4a/aac 或显式指定码率 → 转成 MP3。
    守门：与视频时长差超过 max(1.5s, 2%) 判定为「只是 BGM」并抛错，由上层回退抽轨。

    链接两种形态（实测）：`.../obj/ies-music/<id>.mp3` 无签名、长期有效；
    `sf*-sign.douyinstatic.com/...?x-expires=` 带签名、约 7 小时过期。
    ⚠️ 实测补充：签名链接**并非必然过期**（归档数小时后仍可用），所以这里
    只按「拿得到就用、拿不到才降级」处理，不做任何预判跳级。
    """
    url = (ctx.meta or {}).get("audio_url") or ""
    if not url:
        raise RuntimeError("meta 里没有 audio_url")
    dest = Path(ctx.dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    seed = dest.with_name(dest.name + ".tmp")
    try:
        n = http_download(url, seed)
        adur = probe_duration(seed)
        vs = float((ctx.meta or {}).get("duration_s") or 0)
        if vs and adur and abs(adur - vs) > max(1.5, vs * 0.02):
            raise RuntimeError(
                f"直链音频 {adur:.1f}s 与视频 {vs:.1f}s 不等长，疑似只是背景乐而非完整音轨")
        plan = plan_mp3_source(ctx.meta, ctx.bitrate)
        if plan.predicted_native and looks_like_mp3(seed):
            seed.replace(dest)                      # 零转码：原样保存
            kbps = round(n * 8 / adur / 1000) if adur else 0
            return {"path": str(dest), "bytes": n, "via": "audio-url-native",
                    "bitrate": f"{kbps}k" if kbps else "unknown",
                    "source_kbps": kbps, "duration": round(adur, 2),
                    "note": "音频直链原样保存（未重编码，保真）"}
        src_kbps = probe_audio_kbps(seed)
        info = transcode_mp3(seed, dest, ctx.bitrate, ctx.meta)
        info.update({"via": "audio-url-transcoded", "duration": round(adur, 2),
                     "url_kbps": src_kbps,
                     "note": f"音频直链 {src_kbps or '?'}k 转码 → MP3 {info['bitrate']}（{info['note']}）"})
        return info
    finally:
        seed.unlink(missing_ok=True)


def src_video_transcode(ctx: Ctx) -> dict:
    """兜底：从本地视频抽音轨转 MP3（音轨只有 ~52k，明显低于直链）。"""
    cand = Path(ctx.video["path"]) if (ctx.video and ctx.video.get("path")) \
        else (ctx.outdir / FIXED_NAMES[VIDEO_ID])
    if not cand.exists():
        raise RuntimeError("没有可用的 video.mp4 可抽轨")
    info = transcode_mp3(cand, ctx.dest, ctx.bitrate, ctx.meta)
    info["via"] = "video-transcode"
    info["note"] += "（兜底路径：从视频内嵌音轨转出，码率低于音频直链）"
    return info


# ---- WAV ----
def src_video_extract(ctx: Ctx) -> dict:
    """从已下载视频抽 16k 单声道 WAV（转写标准输入）。"""
    cand = Path(ctx.video["path"]) if (ctx.video and ctx.video.get("path")) \
        else (ctx.outdir / FIXED_NAMES[VIDEO_ID])
    if not cand.exists():
        raise RuntimeError("没有可用的 video.mp4 可抽轨")
    return to_wav(cand, ctx.dest)


def src_audio_url_raw(ctx: Ctx) -> dict:
    """兜底：无视频可取时，直接下音频直链。

    有 ffmpeg → 转成 16k 单声道 WAV（`via=music-url`，符合 `audio.wav` 契约）；
    无 ffmpeg → 只能原样落 `<stem>.m4a` 并标 `via=music-url-m4a`。
    ⚠️ 这是**显式标注的降级**：旧实现会静默产出 `audio.m4a` 却让 meta 指向
    `audio.wav`，平铺改名时还会被漏掉（实测踩过）。现在路径从生成即正确。
    """
    url = (ctx.meta or {}).get("audio_url") or ""
    if not url:
        raise RuntimeError("既无本地视频也无 audio_url")
    raw = ctx.alt(".m4a")
    n = http_download(url, raw)
    if not find_ffmpeg():
        return {"path": str(raw), "bytes": n, "via": "music-url-m4a",
                "note": "无 ffmpeg，降级为原始音轨（非 16k 单声道 WAV）"}
    info = to_wav(raw, ctx.dest)
    info["via"] = "music-url"
    info["note"] = "由音频直链转 16k 单声道 WAV"
    raw.unlink(missing_ok=True)
    return info


# ---- 封面 / 图片 ----
def src_cover(ctx: Ctx) -> dict:
    url = (ctx.meta or {}).get("thumbnail") or ""
    if not url:
        raise RuntimeError("无封面地址")
    n = http_download(url, ctx.dest)
    return {"path": str(ctx.dest), "bytes": n, "via": "cover"}


def download_images(meta: dict, outdir: Path, stem: str = "") -> dict:
    """图文笔记图片。多文件产物，不走单目标来源链引擎。

    `stem` 非空时落到 `<stem>_images/`，避免平铺模式下多条笔记的图片互相混进同一个
    `images/` 目录（旧实现平铺时会把图片搬回原目录，等于没隔离）。
    """
    imgs = (meta or {}).get("images") or []
    if not imgs:
        raise RuntimeError("该内容不是图文笔记（无 images）")
    idir = outdir / (f"{stem}{STEM_SUFFIXES[IMAGES_ID]}" if stem else IMAGES_ID)
    idir.mkdir(parents=True, exist_ok=True)
    files, fail = [], 0
    for i, url in enumerate(imgs, 1):
        dest = idir / f"{i:02d}.jpg"
        try:
            http_download(url, dest)
            files.append(str(dest))
        except Exception as e:  # noqa: BLE001
            fail += 1
            print(f"  ! 图片 {i} 下载失败: {e}", file=sys.stderr)
    if not files:
        raise RuntimeError("全部图片下载失败")
    return {"paths": files, "count": len(files), "failed": fail, "dir": str(idir)}


# ================================================================ 规格表
@dataclass(frozen=True)
class Spec:
    """一种媒体的声明：来源链 + 校验器交给各自的来源函数。"""
    key: str
    fixed_name: str
    suffix: str
    chain: tuple


SPECS = {
    VIDEO_ID: Spec(VIDEO_ID, FIXED_NAMES[VIDEO_ID], STEM_SUFFIXES[VIDEO_ID],
                   ("cdn", "ytdlp")),
    MP3_ID: Spec(MP3_ID, FIXED_NAMES[MP3_ID], STEM_SUFFIXES[MP3_ID],
                 ("audio-url", "video-transcode")),
    WAV_ID: Spec(WAV_ID, FIXED_NAMES[WAV_ID], STEM_SUFFIXES[WAV_ID],
                 ("video-extract", "audio-url-raw")),
    COVER_ID: Spec(COVER_ID, FIXED_NAMES[COVER_ID], STEM_SUFFIXES[COVER_ID],
                   ("http",)),
}

SOURCES = {
    "cdn": src_cdn,
    "ytdlp": src_ytdlp,
    "audio-url": src_audio_url,
    "video-transcode": src_video_transcode,
    "video-extract": src_video_extract,
    "audio-url-raw": src_audio_url_raw,
    "http": src_cover,
}

# `--source auto|url|video` → 允许的来源名集合（None = 全链）
SOURCE_FILTERS = {
    "auto": None,
    "url": ("audio-url",),
    "video": ("video-transcode",),
}


def dest_for(key: str, outdir: Path, stem: str = "") -> Path:
    spec = SPECS[key]
    return outdir / (f"{stem}{spec.suffix}" if stem else spec.fixed_name)


# ================================================================ 引擎
def fetch_media(key: str, ctx: Ctx, source: str = "auto") -> dict:
    """按 `SPECS[key].chain` 顺序尝试取一种媒体；逐源吞异常继续；全失败抛聚合错误。

    `source` 只在 mp3 / wav 有意义（`auto` / `url` / `video`），用来把链收窄到单一来源排障。
    """
    spec = SPECS[key]
    allow = SOURCE_FILTERS.get(source, None) if key in (MP3_ID, WAV_ID) else None
    chain = [s for s in spec.chain if allow is None or s in allow]
    if not chain:
        raise RuntimeError(f"{key}: source={source!r} 把来源链过滤空了")
    errs = []
    for name in chain:
        try:
            return SOURCES[name](ctx)
        except Exception as e:  # noqa: BLE001
            errs.append(f"{name}: {e}")
    raise RuntimeError(f"{key} 获取失败 · " + " | ".join(errs))


def detect_what(meta: dict, requested: str) -> list:
    """把 `--what` 解析成任务列表；`auto` → 视频类 video,cover / 图文类 images,cover。"""
    what = [w.strip() for w in (requested or "auto").split(",") if w.strip()]
    if what == ["auto"] or not what:
        return [IMAGES_ID, COVER_ID] if meta.get("is_note") else [VIDEO_ID, COVER_ID]
    if MP3_ID in what and VIDEO_ID not in what:      # mp3 需要音轨，自动补视频
        what.insert(0, VIDEO_ID)
    if WAV_ID in what and VIDEO_ID not in what:
        what.insert(0, VIDEO_ID)
    return what


def _try(result: dict, name: str, fn):
    try:
        r = fn()
        result["files"][name] = r
        return r
    except Exception as e:  # noqa: BLE001
        result["errors"][name] = str(e)
        return None


def fetch_all(meta: dict, outdir: Path, what: str = "auto", stem: str = "",
              bitrate: str = "", source: str = "auto") -> dict:
    """取齐 `what` 要求的全部媒体，并回写 `meta.json`。

    `stem` 非空 → 直接以 `<stem>.*` 落盘（批量模式用）；否则用固定名。
    """
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    tasks = detect_what(meta, what)
    raw = [w.strip() for w in (what or "auto").split(",") if w.strip()]
    # video 只是为满足 mp3/audio 依赖被自动补进来的？那本地已有合法 video.mp4 就复用，别重下
    video_is_auto = (MP3_ID in raw or WAV_ID in raw) and VIDEO_ID not in raw

    result = {"outdir": str(outdir), "what": tasks, "files": {}, "errors": {}}
    video = None
    if VIDEO_ID in tasks:
        local = dest_for(VIDEO_ID, outdir, stem)
        fixed = outdir / FIXED_NAMES[VIDEO_ID]
        cand = local if (local.exists() and looks_like_mp4(local)) else fixed
        if video_is_auto and cand.exists() and looks_like_mp4(cand):
            video = {"path": str(cand), "bytes": cand.stat().st_size, "via": "reused-local"}
            result["files"][VIDEO_ID] = video
        else:
            ctx = Ctx(meta=meta, outdir=outdir, dest=local, stem=stem)
            video = _try(result, VIDEO_ID, lambda: fetch_media(VIDEO_ID, ctx))

    for key in (WAV_ID, MP3_ID):
        if key in tasks:
            ctx = Ctx(meta=meta, outdir=outdir, dest=dest_for(key, outdir, stem),
                      stem=stem, bitrate=bitrate, video=video)
            _try(result, key, lambda k=key, c=ctx: fetch_media(k, c, source))
    if IMAGES_ID in tasks:
        _try(result, IMAGES_ID, lambda: download_images(meta, outdir, stem))
    if COVER_ID in tasks:
        ctx = Ctx(meta=meta, outdir=outdir, dest=dest_for(COVER_ID, outdir, stem), stem=stem)
        _try(result, COVER_ID, lambda: fetch_media(COVER_ID, ctx))

    # 回写 meta.json：下游技能只认这一个文件
    if video and video.get("path"):
        # 记真实分辨率：抖音并非每次都给同一档位（实测偶发 576x1024 vs 720x1280），
        # 有了这个字段才能事后发现「这条怎么糊了」。
        try:
            w, h = probe_video_size(Path(video["path"]))
            if w and h:
                meta["_video_resolution"] = f"{w}x{h}"
        except Exception:  # noqa: BLE001
            pass
    meta["local_files"] = result["files"]
    meta["download_errors"] = result["errors"]
    meta["download_root"] = str(outdir)
    if stem:
        meta["_file_stem"] = stem
    meta_path = outdir / (f"{stem}_meta.json" if stem else "meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    result["meta"] = str(meta_path)
    result["ok"] = not result["errors"] or bool(result["files"])
    return result
