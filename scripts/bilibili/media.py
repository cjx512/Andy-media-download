"""下载 / 合并 / 转码引擎。

**为什么 video 和 mp3 在同一个模块里**：二者结构同构 —— 都是「挑流 → 下载 → 校验 →
（可选）转码」，差别只在取源字段与后处理。所以这里只维护一份流程，
新增媒体类型 = 加一个 `_*()` 函数 + 在 `fetch_all` 里接一条分支。

降级原则：**缺 ffmpeg 不报错，而是换一条画质更低但不需要合并的路**
（dash 需要合并音画 → 退回 durl 整段，虽只有 ≤720P 但单文件直落）。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import bili_api
import config
import naming

# ---------------------------------------------------------------------------
# ffmpeg 小工具
# ---------------------------------------------------------------------------

_FF_RESOLUTION = re.compile(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})")
_FF_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)")
_FF_VCODEC = re.compile(r"Video:\s*([a-z0-9_]+)")
_FF_ACODEC = re.compile(r"Audio:\s*([a-z0-9_]+)")
_FF_ABITRATE = re.compile(r"Audio:.*?,\s*(\d+)\s*kb/s")
_FF_VBITRATE = re.compile(r"bitrate:\s*(\d+)\s*kb/s")


def ff() -> str:
    exe = config.ffmpeg_exe()
    if not exe:
        raise RuntimeError(
            "未找到 ffmpeg：装 `pip install imageio-ffmpeg`（推荐，静态构建自带 lame）"
            "或 `brew install ffmpeg`；也可用 BILI_FFMPEG=/path/to/ffmpeg 指定"
        )
    return exe


def probe(path: Path) -> dict:
    """用 `ffmpeg -i` 的 stderr 读真实宽高/时长/码率（不用 ffprobe，静态包没有）。"""
    path = Path(path)
    if not path.exists():
        return {}
    try:
        r = subprocess.run([ff(), "-hide_banner", "-i", str(path)],
                           capture_output=True, text=True, timeout=30)
        txt = (r.stderr or "") + (r.stdout or "")
    except Exception:
        return {}
    out = {}
    m = _FF_RESOLUTION.search(txt)
    if m:
        out["width"], out["height"] = int(m.group(1)), int(m.group(2))
        out["resolution"] = f"{m.group(1)}x{m.group(2)}"
    m = _FF_DURATION.search(txt)
    if m:
        out["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = _FF_VCODEC.search(txt)
    if m:
        out["video_codec"] = m.group(1)
    m = _FF_ACODEC.search(txt)
    if m:
        out["audio_codec"] = m.group(1)
    m = _FF_ABITRATE.search(txt)
    if m:
        out["audio_bitrate_k"] = int(m.group(1))
    m = _FF_VBITRATE.search(txt)
    if m:
        out["video_bitrate_k"] = int(m.group(1))
    return out


def _run(args: list) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=3600)


def mux(video: Path, audio: Path | None, dest: Path, log=print) -> dict:
    """DASH 音画合并：`-c copy` 零重编码，秒级完成。

    注意临时文件**必须保留 .mp4 后缀**（用隐藏文件名区分），写成 `x.mp4.tmp`
    会让 ffmpeg 认不出封装格式，报 "Unable to find a suitable output format"。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name("." + dest.name)
    r = _run([ff(), "-hide_banner", "-loglevel", "error", "-y",
              "-i", str(video), "-i", str(audio),
              "-map", "0:v:0", "-map", "1:a:0",
              "-c", "copy", "-movflags", "+faststart", str(tmp)])
    if r.returncode != 0 or not tmp.exists():
        # 某些 dash 流（av01/hevc）copy 会失败，退回重编码
        log("  · 直拷合并失败，改用重编码合并（会慢一些）")
        r = _run([ff(), "-hide_banner", "-loglevel", "error", "-y",
                  "-i", str(video), "-i", str(audio),
                  "-map", "0:v:0", "-map", "1:a:0",
                  "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                  "-c:a", "aac", "-b:a", "192k",
                  "-movflags", "+faststart", str(tmp)])
    if r.returncode != 0 or not tmp.exists():
        raise RuntimeError(f"合并失败：{(r.stderr or '').strip()[-300:]}")
    tmp.replace(dest)
    return {"path": str(dest), "bytes": dest.stat().st_size}


def to_mp3(src: Path, dest: Path, bitrate: str = "auto", source_kbps: int = 0) -> dict:
    """转 MP3。bitrate=auto 时按源码率 ×1.4 就近向上取档，避免低码率源虚胖成 320k。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if bitrate in ("auto", "", None):
        src_k = source_kbps or (probe(src).get("audio_bitrate_k") or 128)
        # AAC→MP3 是有损转有损，固定 320k 只会虚胖：低码率源放大 1.4 倍保听感，
        # 高码率源只放大 1.15 倍（204k 的 DASH 音流 → 256k，而不是 320k）。
        factor = 1.4 if src_k < 100 else 1.15
        want = src_k * factor
        pick = next((b for b in config.MP3_BITRATE_LADDER if b >= want),
                    config.MP3_BITRATE_LADDER[-1])
        bitrate = str(pick)
    r = _run([ff(), "-hide_banner", "-loglevel", "error", "-y",
              "-i", str(src), "-vn", "-acodec", "libmp3lame",
              "-b:a", f"{bitrate}k", str(dest)])
    if r.returncode != 0 or not dest.exists():
        raise RuntimeError(f"MP3 转码失败：{(r.stderr or '').strip()[-300:]}")
    return {"path": str(dest), "bytes": dest.stat().st_size, "bitrate": f"{bitrate}k"}


def to_wav(src: Path, dest: Path, rate: int = 16000) -> dict:
    """16k 单声道 WAV —— 转写（ASR）的标准输入。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = _run([ff(), "-hide_banner", "-loglevel", "error", "-y",
              "-i", str(src), "-vn", "-ac", "1", "-ar", str(rate),
              "-c:a", "pcm_s16le", str(dest)])
    if r.returncode != 0 or not dest.exists():
        raise RuntimeError(f"WAV 抽取失败：{(r.stderr or '').strip()[-300:]}")
    return {"path": str(dest), "bytes": dest.stat().st_size, "sample_rate": rate}


# ---------------------------------------------------------------------------
# 传输
# ---------------------------------------------------------------------------

def _download_any(urls: list, dest: Path, referer: str | None = None,
                  max_mb: float = 0, label: str = "", log=print) -> dict:
    """主 URL 失败就逐个试 backup_url（B 站 dash 流都带 2~3 个备源）。"""
    last = None
    for i, u in enumerate([x for x in urls if x]):
        try:
            return bili_api.http_download(u, dest, referer=referer,
                                          max_mb=max_mb, label=label)
        except Exception as e:  # noqa: BLE001
            last = e
            if i + 1 < len(urls):
                log(f"  · 主源失败（{e}），换备用源 {i + 1}")
    raise RuntimeError(f"下载失败（{label}）：{last}")


def _validate_mp4(path: Path) -> bool:
    """挡掉「下到的是错误页 / JSON」的情况：mp4/m4s 应以 ftyp 或 moov 盒开头。"""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
        return b"ftyp" in head or b"moov" in head or b"styp" in head
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 各类媒体
# ---------------------------------------------------------------------------

def fetch_video(meta: dict, outdir: Path, stem: str | None, quality: str,
                codec: str, max_mb: float = 0, keep_parts: bool = False,
                keep_audio: bool = False, log=print) -> dict:
    """下一条视频。返回 {path, bytes, ...} 并回写 meta 的画质信息。"""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    name = f"{stem}.mp4" if stem else "video.mp4"
    dest = outdir / name

    streams = bili_api.playurl(meta["bvid"], meta["cid"], quality=quality)
    meta["_stream_endpoint"] = streams.get("_endpoint")
    meta["_accept_quality"] = streams.get("accept_quality")
    meta["_accept_description"] = streams.get("accept_description")
    picked = bili_api.pick_stream(streams, quality=quality, codec=codec)

    have_ff = config.has_ffmpeg()

    # ---- 路线 A：DASH（需要 ffmpeg 合并） ----
    if streams["mode"] == "dash" and picked.get("video") and have_ff:
        v, a = picked["video"], picked.get("audio")
        meta["_quality_id"] = picked["quality_id"]
        meta["_quality_name"] = picked["quality_name"]
        meta["_codec"] = v["codecs"]
        meta["_stream_resolution"] = f"{v.get('width')}x{v.get('height')}"
        log(f"  · 画质 {picked['quality_name']} · 编码 {v['codecs'].split('.')[0]} "
            f"· {v.get('width')}x{v.get('height')}")
        tmp_v = outdir / (".part_v.m4s")
        tmp_a = outdir / (".part_a.m4s")
        try:
            _download_any([v["base_url"]] + v["backup"], tmp_v, max_mb=max_mb,
                          label="视频流", log=log)
            if not _validate_mp4(tmp_v):
                raise RuntimeError("视频流文件头异常（可能是错误页），已中止")
            if a:
                _download_any([a["base_url"]] + a["backup"], tmp_a, max_mb=max_mb,
                              label="音频流", log=log)
                meta["_audio_bitrate_k"] = round((a.get("bandwidth") or 0) / 1000)
            res = mux(tmp_v, tmp_a if a and tmp_a.exists() else None, dest, log=log)
            if a and tmp_a.exists() and (keep_audio or keep_parts):
                # 留下音流供 mp3 / wav 复用，省一次下载；fetch_all 收尾时清理
                meta["_audio_part"] = str(tmp_a)
                if keep_parts:
                    shutil.copy2(tmp_a, outdir / (f"{stem}_audio.m4a" if stem else "audio.m4a"))
        finally:
            if tmp_v.exists() and not keep_parts:
                tmp_v.unlink()
            if tmp_a.exists() and not (keep_audio or keep_parts):
                tmp_a.unlink()
        info = probe(dest)
        meta["_video_resolution"] = info.get("resolution") or meta.get("_stream_resolution")
        meta["_video_codec"] = info.get("video_codec")
        return dict(res, via="dash", quality=picked["quality_name"])

    # ---- 路线 B：durl 整段（不需要 ffmpeg） ----
    if streams["mode"] == "durl" and streams.get("durl"):
        d = streams["durl"][0]
        log(f"  · 整段直下（{streams.get('format')}），无需合并")
        suffix = ".flv" if "flv" in (streams.get("format") or "") else ".mp4"
        dest = outdir / (f"{stem}{suffix}" if stem else f"video{suffix}")
        res = _download_any([d["url"]] + d["backup"], dest, max_mb=max_mb,
                            label="整段视频", log=log)
        meta["_quality_id"] = streams.get("quality")
        meta["_quality_name"] = config.ID_QUALITY.get(streams.get("quality"), "")
        meta["_codec"] = streams.get("format")
        if have_ff:
            info = probe(dest)
            meta["_video_resolution"] = info.get("resolution")
            meta["_video_codec"] = info.get("video_codec")
        meta["_note"] = "durl 整段：音画合一，无独立音轨（mp3/audio 不可用）"
        return dict(res, via="durl")

    if streams["mode"] == "dash" and not have_ff:
        # dash 但没 ffmpeg：退到 fnval=1 再试一次整段
        log("  · 本机无 ffmpeg，改用整段流（画质会降低）")
        s2 = bili_api.playurl(meta["bvid"], meta["cid"], quality=quality, try_wbi=True)
        for alt in (s2,) + ((bili_api._norm_stream(
                bili_api.http_json_ok(
                    f"https://api.bilibili.com/x/player/playurl?bvid={meta['bvid']}"
                    f"&cid={meta['cid']}&qn=64&fnval=1&platform=pc&otype=json")["data"]),)
                if meta.get("bvid") else ()):
            if alt.get("durl"):
                d = alt["durl"][0]
                dest = outdir / (f"{stem}.mp4" if stem else "video.mp4")
                res = _download_any([d["url"]] + d["backup"], dest, max_mb=max_mb,
                                    label="整段视频", log=log)
                meta["_note"] = "无 ffmpeg 降级为整段流（音画合一，无独立音轨）"
                return dict(res, via="durl-fallback")
    raise RuntimeError("没有可用的视频流（可能需要登录，见 --cookie）")


def fetch_mp3(meta: dict, outdir: Path, stem: str | None, bitrate: str,
              max_mb: float = 0, log=print) -> dict:
    """MP3 音轨：优先 DASH 音流（码率高、免重编码），否则从视频抽轨。"""
    outdir = Path(outdir)
    name = f"{stem}.mp3" if stem else "audio.mp3"
    dest = outdir / name
    src = meta.get("_audio_part")
    if src and Path(src).exists():
        log("  · 复用已下载的音流")
        return dict(to_mp3(Path(src), dest, bitrate,
                           meta.get("_audio_bitrate_k") or 0), via="dash-audio")
    streams = bili_api.playurl(meta["bvid"], meta["cid"], quality="best")
    picked = bili_api.pick_stream(streams, quality="best")
    a = picked.get("audio")
    if a:
        tmp = outdir / ".part_a.m4a"
        _download_any([a["base_url"]] + a["backup"], tmp, max_mb=max_mb,
                      label="音频流", log=log)
        res = to_mp3(tmp, dest, bitrate, round((a.get("bandwidth") or 0) / 1000))
        tmp.unlink(missing_ok=True)
        res["via"] = "dash-audio"
        return res
    video = Path(meta.get("local_files", {}).get("video", {}).get("path") or "")
    if not video.exists():
        vp = outdir / (f"{stem}.mp4" if stem else "video.mp4")
        if not vp.exists():
            raise RuntimeError("既没有 DASH 音流，本地也没有视频可抽轨")
        video = vp
    log("  · 无独立音流，从视频抽轨")
    res = to_mp3(video, dest, bitrate)
    res["via"] = "video-transcode"
    return res


def fetch_wav(meta: dict, outdir: Path, stem: str | None, log=print) -> dict:
    outdir = Path(outdir)
    dest = outdir / (f"{stem}.wav" if stem else "audio.wav")
    src = meta.get("_audio_part")
    if not (src and Path(src).exists()):
        # 有音流就下音流（体积小、抽 WAV 快），否则用视频
        streams = bili_api.playurl(meta["bvid"], meta["cid"], quality="best")
        a = bili_api.pick_stream(streams, quality="best").get("audio")
        if a:
            tmp = outdir / ".part_a.m4a"
            _download_any([a["base_url"]] + a["backup"], tmp, label="音频流", log=log)
            src = str(tmp)
        else:
            src = str(outdir / (f"{stem}.mp4" if stem else "video.mp4"))
            if not Path(src).exists():
                raise RuntimeError("无可抽轨的音频来源（先跑 --what video）")
    res = to_wav(Path(src), dest)
    if str(src).endswith(".part_a.m4a"):
        Path(src).unlink(missing_ok=True)
    res["via"] = "ffmpeg"
    return res


def fetch_cover(meta: dict, outdir: Path, stem: str | None, log=print) -> dict:
    outdir = Path(outdir)
    url = meta.get("thumbnail")
    if not url:
        raise RuntimeError("该视频没有封面字段")
    dest = outdir / (f"{stem}_封面.jpg" if stem else "cover.jpg")
    tmp = outdir / ".part_cover"
    bili_api.http_download(url, tmp, label="封面")
    try:
        from PIL import Image
        im = Image.open(tmp)
        if im.mode in ("RGBA", "P", "LA"):
            im = im.convert("RGB")
        im.save(dest, "JPEG", quality=92)
        meta["_cover_resolution"] = f"{im.width}x{im.height}"
        fmt = "jpeg"
    except ImportError:
        tmp.replace(dest)
        fmt = Path(url).suffix.lower().lstrip(".") or "jpg"
    except Exception as e:  # noqa: BLE001
        tmp.replace(dest)
        fmt = "raw"
        meta["_cover_error"] = str(e)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return {"path": str(dest), "bytes": dest.stat().st_size, "format": fmt}


def fetch_danmaku(meta: dict, outdir: Path, stem: str | None,
                  fmt: str = "xml", log=print) -> dict:
    outdir = Path(outdir)
    items = bili_api.fetch_danmaku(meta["cid"])
    if not items:
        raise RuntimeError("该视频没有弹幕（或弹幕接口未返回）")
    if fmt == "txt":
        dest = outdir / (f"{stem}_弹幕.txt" if stem else "danmaku.txt")
        body = "\n".join(d.get("content") or "" for d in items) + "\n"
    else:
        dest = outdir / (f"{stem}_弹幕.xml" if stem else "danmaku.xml")
        body = bili_api.danmaku_xml(items, meta["cid"], meta.get("source_url", ""))
    dest.write_text(body, encoding="utf-8")
    return {"path": str(dest), "bytes": dest.stat().st_size,
            "count": len(items), "format": fmt}


def fetch_subtitle(meta: dict, outdir: Path, stem: str | None, log=print) -> dict:
    outdir = Path(outdir)
    tracks = bili_api.subtitle_tracks(meta["bvid"], meta["cid"])
    tracks = [t for t in tracks if t.get("url")]
    if not tracks:
        raise RuntimeError("该视频没有字幕轨（UP 主未上传）")
    saved = []
    for t in tracks:
        lan = t.get("lan") or "zh"
        try:
            data = json.loads(bili_api.http_get(t["url"]).decode("utf-8", "ignore"))
        except Exception as e:  # noqa: BLE001
            log(f"  · 字幕 {lan} 下载失败：{e}")
            continue
        body = data.get("body") if isinstance(data, dict) else data
        srt = bili_api.subtitle_to_srt(body or [])
        suffix = "" if len(tracks) == 1 else f"_{lan}"
        dest = outdir / (f"{stem}_字幕{suffix}.srt" if stem else f"subtitle{suffix}.srt")
        dest.write_text(srt, encoding="utf-8")
        saved.append({"lan": t.get("lan_doc") or lan, "path": str(dest),
                      "bytes": dest.stat().st_size})
    if not saved:
        raise RuntimeError("字幕下载失败")
    return {"tracks": saved, "count": len(saved)}


# ---------------------------------------------------------------------------
# 编排
# ---------------------------------------------------------------------------

def fetch_all(meta: dict, outdir: Path, what=("video", "cover"), stem: str | None = None,
              quality: str = "best", codec: str = "auto", bitrate: str = "auto",
              danmaku_fmt: str = "xml", max_mb: float = 0, keep_parts: bool = False,
              log=print) -> tuple:
    """按 what 逐项下载，返回 (local_files, errors)。stem 非空时用它做文件名主干。"""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    what = set(what)
    local, errors = {}, {}
    need_audio = bool({"mp3", "audio"} & what)

    def run(key, fn):
        try:
            local[key] = fn()
        except Exception as e:  # noqa: BLE001
            errors[key] = f"{type(e).__name__}: {e}"
            log(f"  ✗ {key} 失败：{e}")

    if "video" in what:
        run("video", lambda: fetch_video(meta, outdir, stem, quality, codec,
                                         max_mb=max_mb, keep_parts=keep_parts,
                                         keep_audio=need_audio, log=log))
    if "mp3" in what:
        run("mp3", lambda: fetch_mp3(meta, outdir, stem, bitrate,
                                     max_mb=max_mb, log=log))
    if "audio" in what:
        run("audio", lambda: fetch_wav(meta, outdir, stem, log=log))
    if "cover" in what:
        run("cover", lambda: fetch_cover(meta, outdir, stem, log=log))
    if "danmaku" in what:
        run("danmaku", lambda: fetch_danmaku(meta, outdir, stem, fmt=danmaku_fmt, log=log))
    if "subtitle" in what:
        run("subtitle", lambda: fetch_subtitle(meta, outdir, stem, log=log))

    # 收尾：音流分片除非 --keep-parts，否则不留（它只是 mp3/wav 的中间产物）
    ap = meta.get("_audio_part")
    if ap and Path(ap).exists() and not keep_parts:
        try:
            Path(ap).unlink()
        except Exception:
            pass
    meta.pop("_audio_part", None)
    return local, errors
