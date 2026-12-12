#!/usr/bin/env python3
"""Andy-bili-download 主入口：解析 + 下载 + 落 meta.json。

结果以 JSON 打到 stdout（进度打到 stderr），字段：
    ok / outdir / meta / files / errors / info
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bili_api  # noqa: E402
import config  # noqa: E402
import media  # noqa: E402
import naming  # noqa: E402

WHAT_ALL = ("video", "mp3", "audio", "cover", "danmaku", "subtitle")


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# yt-dlp 兜底
# ---------------------------------------------------------------------------

def fetch_via_ytdlp(url: str, outdir: Path, quality: str = "best") -> dict:
    """API 路径失败时的兜底：交给 yt-dlp，再把它写的 info.json 翻译成我们的 meta。

    yt-dlp 的产物名带格式后缀（`video.f100026.mp4`），所以这里**按后缀归类**
    而不是猜固定名；同时显式指定 ffmpeg 位置，否则它找不到 ffmpeg 时会
    把视频流和音频流分两个文件落下、不合并。
    """
    import shutil
    import subprocess

    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    exe = shutil.which("yt-dlp")
    cmd = [exe] if exe else [sys.executable, "-m", "yt_dlp"]
    cmd += ["--no-warnings", "--no-playlist", "--write-info-json",
            "--write-thumbnail", "--merge-output-format", "mp4"]
    ff = config.ffmpeg_exe()
    if ff:
        cmd += ["--ffmpeg-location", ff]
    h = {"360p": 360, "480p": 480, "720p": 720, "720p60": 720, "1080p": 1080,
         "1080p+": 1080, "1080p60": 1080, "4k": 2160, "8k": 4320}.get(quality)
    if h:
        cmd += ["-f", f"bv[height<={h}]+ba/b[height<={h}]/b"]
    cmd += ["-o", str(outdir / "video.%(ext)s"), url]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        raise RuntimeError(f"yt-dlp 失败：{(r.stderr or '')[-400:]}")
    info = None
    for p in outdir.glob("*.info.json"):
        try:
            info = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    if not info:
        raise RuntimeError("yt-dlp 未产出 info.json")
    info["_ytdlp_files"] = sorted(
        p.name for p in outdir.glob("*") if p.is_file() and not p.name.startswith("."))
    return {
        "bvid": info.get("id") or "",
        "aid": info.get("aid"),
        "cid": info.get("cid"),
        "page": 1,
        "pages_total": 1,
        "title": info.get("title") or "",
        "raw_title": info.get("description") or "",
        "author": info.get("uploader") or "",
        "author_mid": info.get("uploader_id"),
        "publish_time": (info.get("upload_date") or "")[:4] + "-"
                        + (info.get("upload_date") or "")[4:6] + "-"
                        + (info.get("upload_date") or "")[6:8]
                        if info.get("upload_date") else "",
        "duration_s": int(info.get("duration") or 0),
        "thumbnail": info.get("thumbnail") or "",
        "source_url": info.get("webpage_url") or url,
        "stats": {"view": info.get("view_count"), "like": info.get("like_count")},
        "_fetch_path": "yt-dlp",
        "_note": "兜底路径：日期按 UTC（与 API 路径可能差一天）；文件名带格式后缀",
    }


def _collect_ytdlp_files(meta: dict, outdir: Path) -> dict:
    """按后缀把 yt-dlp 的产物归类（它的文件名带格式 id，不能猜固定名）。"""
    outdir = Path(outdir)
    files = {}
    vids = [p for p in outdir.glob("*")
            if p.is_file() and p.suffix.lower() in (".mp4", ".flv", ".mkv", ".webm")]
    if vids:
        v = max(vids, key=lambda p: p.stat().st_size)
        files["video"] = {"path": str(v), "bytes": v.stat().st_size}
    auds = [p for p in outdir.glob("*") if p.suffix.lower() in (".m4a", ".mp3", ".aac")]
    if auds:
        a = max(auds, key=lambda p: p.stat().st_size)
        files["audio_only"] = {"path": str(a), "bytes": a.stat().st_size}
    imgs = [p for p in outdir.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
    if imgs:
        c = max(imgs, key=lambda p: p.stat().st_size)
        files["cover"] = {"path": str(c), "bytes": c.stat().st_size}
    return files


# ---------------------------------------------------------------------------
# 单条
# ---------------------------------------------------------------------------

def parse_pages(spec: str, total: int) -> list:
    if not spec or spec == "1":
        return [1]
    if spec.lower() in ("all", "*"):
        return list(range(1, total + 1))
    out = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out += list(range(int(a), int(b) + 1))
        elif part.isdigit():
            out.append(int(part))
    return sorted({p for p in out if 1 <= p <= total}) or [1]


def download_one(text: str, outroot: Path, what, quality="best", codec="auto",
                 bitrate="auto", danmaku_fmt="xml", pages="1", stem=None,
                 json_only=False, path="auto", keep_parts=False,
                 max_mb=None, index=None) -> dict:
    max_mb = config.MAX_FILE_MB if max_mb is None else max_mb
    try:
        parsed = bili_api.parse_input(text)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "outdir": "", "meta": {}, "files": {},
                "errors": {"parse": str(e)}, "info": {"input": text}}

    use_ytdlp = path == "ytdlp"
    vdata = None
    if not use_ytdlp:
        try:
            vdata = bili_api.view(bvid=parsed["bvid"], aid=parsed["aid"])
        except Exception as e:  # noqa: BLE001
            log(f"· API 解析失败（{e}），降级到 yt-dlp")
            use_ytdlp = True
    if use_ytdlp:
        outdir = Path(outroot) / naming.safe_name(stem or parsed["bvid"] or "video")
        try:
            meta = fetch_via_ytdlp(parsed.get("source") or text, outdir, quality=quality)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "outdir": str(outdir), "meta": {}, "files": {},
                    "errors": {"ytdlp": str(e)}, "info": {"input": text}}
        files = _collect_ytdlp_files(meta, outdir)
        if not files.get("video"):
            return {"ok": False, "outdir": str(outdir), "meta": meta, "files": files,
                    "errors": {"ytdlp": "目录里没有视频文件"}, "info": {"input": text}}
        write_meta(meta, files, {}, outdir, stem)
        return {"ok": True, "outdir": str(outdir), "meta": meta, "files": files,
                "errors": {}, "info": {"input": text}}

    bvid = vdata.get("bvid")
    total = len(vdata.get("pages") or []) or 1
    want_pages = parse_pages(pages or str(parsed["page"]), total)
    if parsed["page"] > 1 and pages in (None, "1", ""):
        want_pages = [parsed["page"]]

    base_meta = bili_api.normalize(vdata, want_pages[0])
    outdir = Path(outroot)
    if stem:
        outdir = Path(outroot)
    elif total > 1 and len(want_pages) == 1:
        outdir = Path(outroot) / f"{bvid}_P{want_pages[0]}"
    elif total > 1 and len(want_pages) > 1:
        outdir = Path(outroot) / bvid
    else:
        outdir = Path(outroot) / naming.safe_name(f"{bvid}_{base_meta['title']}", 40)

    all_files, all_errors, metas = {}, {}, []
    for p in want_pages:
        meta = bili_api.normalize(vdata, p)
        meta["_fetch_path"] = "api"
        sub_out = outdir if (stem or len(want_pages) == 1) else outdir / f"P{p}"
        sub_out.mkdir(parents=True, exist_ok=True)
        p_stem = f"{stem}_P{p}" if (stem and len(want_pages) > 1) else stem
        log(f"[{bvid}] P{p}/{total} 《{meta['page_title'] or meta['title']}》")
        if json_only:
            metas.append(meta)
            continue
        files, errors = media.fetch_all(
            meta, sub_out, what=what, stem=p_stem, quality=quality, codec=codec,
            bitrate=bitrate, danmaku_fmt=danmaku_fmt, max_mb=max_mb,
            keep_parts=keep_parts, log=log,
        )
        meta["local_files"] = files
        meta["download_errors"] = errors
        write_meta(meta, files, errors, sub_out, p_stem)
        metas.append(meta)
        if len(want_pages) == 1:
            all_files, all_errors = files, errors
        else:
            all_files[f"P{p}"] = files
            if errors:
                all_errors[f"P{p}"] = errors

    main = metas[0] if metas else {}
    ok = not all_errors
    return {"ok": ok, "outdir": str(outdir), "meta": main,
            "meta_pages": metas if len(metas) > 1 else None,
            "files": all_files, "errors": all_errors,
            "info": {"input": text, "pages": want_pages}}


def write_meta(meta: dict, files: dict, errors: dict, outdir: Path, stem: str | None) -> Path:
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / (f"{stem}_meta.json" if stem else "meta.json")
    meta = dict(meta)
    meta["local_files"] = files
    meta["download_errors"] = errors
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 批量
# ---------------------------------------------------------------------------

def read_batch(path: Path) -> list:
    """每行一个链接；也认 '<序号> <链接>'（序号沿用用户原文顺序）。"""
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        idx = None
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            idx, line = int(parts[0]), parts[1].strip()
        out.append((idx, line))
    return out


def run_batch(urls_file: Path, outroot: Path, **kw) -> dict:
    """注意参数名不能用 `path` —— 会和「解析路径」的 `--path` 关键字撞车。"""
    items = read_batch(urls_file)
    results, ok_all = [], True
    auto = kw.pop("numbered", True)
    for i, (idx, url) in enumerate(items, 1):
        n = idx if (auto and idx) else i
        log(f"\n=== [{n}/{len(items)}] {url[:70]}")
        r = download_one(url, outroot, index=n, **kw)
        r["index"] = n
        results.append(r)
        ok_all = ok_all and r["ok"]
    return {"ok": ok_all, "count": len(results), "results": results,
            "outdir": str(outroot)}


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------

def selfcheck() -> dict:
    import platform
    import shutil

    rep = {"python": platform.python_version()}
    try:
        bili_api.http_json_ok(
            "https://api.bilibili.com/x/web-interface/view?bvid=BV1GJ411x7h7")
        rep["api_reachable"] = True
    except Exception as e:  # noqa: BLE001
        rep["api_reachable"] = f"不可达: {e}"
    rep["ffmpeg"] = config.ffmpeg_exe() or "缺"
    rep["yt_dlp"] = bool(shutil.which("yt-dlp")) or config.ytdlp_available()
    try:
        import PIL  # noqa: F401
        rep["pillow"] = True
    except Exception:
        rep["pillow"] = False
    logged_in, uname = False, ""
    try:
        nav = bili_api.http_json("https://api.bilibili.com/x/web-interface/nav")
        logged_in = bool((nav.get("data") or {}).get("isLogin"))
        uname = (nav.get("data") or {}).get("uname") or ""
    except Exception as e:  # noqa: BLE001
        rep["nav_error"] = str(e)
    rep["logged_in"] = logged_in
    rep["user"] = uname
    rep["quality_ceiling"] = "1080P+/4K（取决于大会员）" if logged_in else "480P（未登录硬上限）"
    rep["missing_impact"] = []
    if rep["ffmpeg"] == "缺":
        rep["missing_impact"].append(
            "无 ffmpeg → 只能走整段 durl（画质上限降到 ≤720P），且 mp3/audio 不可用")
    if not rep["yt_dlp"]:
        rep["missing_impact"].append("无 yt-dlp → API 失败时没有兜底路径")
    if not rep["pillow"]:
        rep["missing_impact"].append("无 Pillow → 封面原样另存，不做 jpg 统一")
    if not logged_in:
        rep["missing_impact"].append(
            "未登录 → 最高 480P；用 --cookie 'SESSDATA=...' 解锁 1080P+")
    return rep


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bili_download.py",
        description="下载 B 站视频 / 音频 / 封面 / 弹幕 / 字幕 + meta.json")
    p.add_argument("url", nargs="?", help="视频页链接 / BV 号 / av 号 / b23 短链 / 分享文案")
    p.add_argument("-o", "--out", default=None, help="输出根目录（默认 ./bili_downloads）")
    p.add_argument("--what", default="video,cover",
                   help=f"要下的东西，逗号分隔：{','.join(WHAT_ALL)}")
    p.add_argument("--quality", default=config.DEFAULT_QUALITY,
                   help="best / 360p / 480p / 720p / 1080p / 1080p+ / 4k（未登录最高 480p）")
    p.add_argument("--codec", default="auto", help="auto / avc1 / hev1 / av01")
    p.add_argument("--bitrate", default=config.DEFAULT_MP3_BITRATE,
                   help="MP3 码率，auto 或 128/192/320")
    p.add_argument("--pages", default="", help="分 P：all / 1,3-5（默认链接上的 ?p=N，无则 P1）")
    p.add_argument("--stem", default=None, help="文件名主干（批量内部用；一般不用手敲）")
    p.add_argument("--danmaku-format", default="xml", choices=("xml", "txt"))
    p.add_argument("--batch", default=None, help="批量：每行一个链接的文件")
    p.add_argument("--json-only", action="store_true", help="只解析不下载")
    p.add_argument("--path", default="auto", choices=("auto", "api", "ytdlp"))
    p.add_argument("--keep-parts", action="store_true", help="保留 dash 分片与音流 m4a")
    p.add_argument("--cookie", default=None, help="B 站 cookie，如 'SESSDATA=xxx'")
    p.add_argument("--selfcheck", action="store_true", help="环境自检")
    p.add_argument("--quiet", action="store_true")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cookie:
        config.COOKIE = args.cookie
    if args.selfcheck:
        print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
        return 0
    if not args.url and not args.batch:
        build_parser().print_help(sys.stderr)
        return 2

    what = [w.strip() for w in (args.what or "").split(",") if w.strip()]
    bad = [w for w in what if w not in WHAT_ALL]
    if bad:
        log(f"未知 --what 取值：{bad}；可选：{', '.join(WHAT_ALL)}")
        return 2
    outroot = Path(args.out) if args.out else config.OUT_ROOT
    kw = dict(what=what, quality=args.quality, codec=args.codec, bitrate=args.bitrate,
              danmaku_fmt=args.danmaku_format, pages=args.pages, stem=args.stem,
              json_only=args.json_only, path=args.path, keep_parts=args.keep_parts)
    t0 = time.time()
    if args.batch:
        res = run_batch(Path(args.batch), outroot, **kw)
        res.setdefault("info", {})["batch"] = str(args.batch)
    else:
        res = download_one(args.url, outroot, **kw)
    res.setdefault("info", {})["elapsed_s"] = round(time.time() - t0, 1)
    if not args.quiet:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
