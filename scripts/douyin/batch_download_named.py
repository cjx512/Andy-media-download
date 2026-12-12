#!/usr/bin/env python3
"""
batch_download_named.py — 批量下载抖音链接，并按「可读命名」落盘到一个目录。

为什么需要它：主命令 `douyin_download.py` 默认落到 outdir 的是**固定名**
（video.mp4 / cover.jpg / meta.json）。一旦想把多条素材**放在同一个目录**里，
固定名就会互相覆盖。

命名方案（默认）：`<序号>_<作者>_<标题>`
    --scheme title          → `<序号>_<标题>`（不带作者）

用法：
    # 每行一个链接
    python batch_download_named.py urls.txt -o ./抖音素材

    # 每行 "<序号> <链接>"，序号按你给的原文顺序（推荐，便于保持人工排序）
    python batch_download_named.py urls.txt -o ./抖音素材 --numbered

    # 每条一个子目录（此时不怕重名，可以关掉序号）
    python batch_download_named.py urls.txt -o ./out --layout per-item --scheme author-title

其他：
    --what video,cover       下载内容（默认 video,cover；加 mp3 可同时要音频）
    --title-max 30           标题段最大字数，超出在标点处截断
    --no-emoji-strip         作者段保留原始 emoji（默认会去掉装饰性 emoji/旗帜）
    --no-hd-cover            关闭封面自动择优（默认为每条挑接口允许的最高清封面）

⚠️ 2026-09-23 精简重构：本脚本改为**进程内直接调用**下载管线，并**直接以目标名落盘**。
   于是「一条下完 → 立即改名 → 再回写 meta 路径」这条纠错链路整体消失 ——
   路径从生成那一刻就是对的（旧实现靠 subprocess 调主命令 + rename 5 个固定名 +
   `fix_meta_paths()` 事后修正，任何新增产物类型忘记同步就会漏改）。

stdout：JSON 汇总（ok / count / results），返回码 0=全成功 / 2=部分失败。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import media  # noqa: E402
import transcript  # noqa: E402
from fetch_douyin import parse  # noqa: E402
from naming import build_stem  # noqa: E402
from refetch_cover import upgrade_one  # noqa: E402


def read_jobs(path: str, numbered: bool) -> list:
    """返回 [(序号 or '', url)]。numbered 时每行形如 '01 https://...'。"""
    import re
    jobs = []
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        m = re.match(r"^(\d+)\s+(\S+)$", ln)
        if numbered and m:
            jobs.append((m.group(1).zfill(2), m.group(2)))
        else:
            jobs.append(("", ln))
    return jobs


def main():
    ap = argparse.ArgumentParser(description="批量下载抖音链接并按可读命名落盘")
    ap.add_argument("jobs_file", help="链接清单：每行一个链接，或 '<序号> <链接>'（配 --numbered）")
    ap.add_argument("-o", "--out", required=True, help="输出目录")
    ap.add_argument("--numbered", action="store_true", help="每行形如 '01 https://...'")
    ap.add_argument("--scheme", default="author-title",
                    choices=["author-title", "title"], help="命名方案（默认 author-title）")
    ap.add_argument("--layout", default="flat", choices=["flat", "per-item"],
                    help="flat=全部平铺一个目录 / per-item=每条一个子目录")
    ap.add_argument("--what", default="video,cover",
                    help="video,cover,audio,mp3,images 组合（mp3=音频直链优先）")
    ap.add_argument("--title-max", type=int, default=30, help="标题段最大字数")
    ap.add_argument("--no-emoji-strip", action="store_true", help="作者段保留原始 emoji")
    ap.add_argument("--no-hd-cover", action="store_true",
                    help="关闭封面自动择优（默认会挑接口允许的最高清封面）")
    ap.add_argument("--path", default="", choices=["", "api", "ytdlp", "browser"],
                    help="强制指定解析路径")
    ap.add_argument("--no-transcript", dest="transcript", action="store_false",
                    default=True, help="不生成口播稿（默认每条都出 _逐字稿/_连贯稿）")
    ap.add_argument("--bitrate", default="", help="MP3 码率（留空=自适应/原样保存）")
    ap.add_argument("--source", "--mp3-source", dest="source", default="auto",
                    choices=["auto", "url", "video"], help="MP3 来源（默认 auto）")
    a = ap.parse_args()

    outdir = Path(a.out).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    strip_emoji = not a.no_emoji_strip
    jobs = read_jobs(a.jobs_file, a.numbered)

    results = []
    for n, (idx, url) in enumerate(jobs, 1):
        idx = idx or f"{n:02d}"
        print(f"\n=== [{idx}] {url}", file=sys.stderr, flush=True)

        meta = parse(url, a.path)
        if "error" in meta:
            print(f"  ! 解析失败: {meta['error']}", file=sys.stderr, flush=True)
            results.append({"i": idx, "url": url, "ok": False, "error": meta["error"]})
            continue

        stem = build_stem(idx, meta, a.scheme, a.title_max, strip_emoji)
        target = (outdir / stem) if a.layout == "per-item" else outdir
        target.mkdir(parents=True, exist_ok=True)

        # 直接以目标名落盘：不再有「固定名 → rename → 修正路径」这一段
        res = media.fetch_all(meta, target, what=a.what, stem=stem,
                              bitrate=a.bitrate, source=a.source)
        if not res.get("ok"):
            errs = res.get("errors") or {}
            print(f"  ! 下载失败: {errs}", file=sys.stderr, flush=True)
            results.append({"i": idx, "url": url, "ok": False, "error": str(errs)})
            continue

        moved = [{"file": Path(v["path"]).name, "bytes": v.get("bytes")}
                 for k, v in (res.get("files") or {}).items()
                 if k != media.IMAGES_ID and isinstance(v, dict) and v.get("path")]
        moved.append({"file": Path(res["meta"]).name,
                      "bytes": Path(res["meta"]).stat().st_size})

        mp = Path(res["meta"])
        meta_paths = {"video": f"{stem}.mp4", "mp3": f"{stem}.mp3",
                      "audio": f"{stem}.wav", "cover": f"{stem}_封面.jpg"}
        # 封面择优会影响封面文件体积，先做；再出口播稿（两者互不影响，失败都不致命）
        try:
            if not a.no_hd_cover:
                hd_info = upgrade_one(mp, target / meta_paths["cover"])
        except Exception as e:  # noqa: BLE001
            hd_info = None
            print(f"  ! 封面择优失败（不影响视频）: {e}", file=sys.stderr, flush=True)
        if hd_info and hd_info.get("ok") and hd_info.get("file"):
            for m in moved:      # 择优后封面体积变了，同步汇总
                if m["file"].endswith("_封面.jpg"):
                    m["bytes"] = (target / hd_info["file"]).stat().st_size

        tri = transcript.attach(
            mp, target / f"{stem}.mp4", enabled=a.transcript,
            say=lambda msg: print(msg, file=sys.stderr, flush=True))
        if tri.get("files"):
            moved.append({"file": tri["files"]["verbatim"], "bytes": None})
            moved.append({"file": tri["files"]["continuous"], "bytes": None})

        print(f"  ✓ {target.name}/{stem}  <- " +
              ", ".join(f"{m['file']}({m['bytes']/1048576:.2f}MB)" for m in moved
                        if m.get("bytes") is not None),
              file=sys.stderr, flush=True)
        results.append({"i": idx, "url": url, "ok": True, "stem": stem,
                        "dir": str(target), "video_id": meta.get("video_id"),
                        "author": meta.get("author"), "title": meta.get("title"),
                        "cover": hd_info, "files": moved})

    summary = {"count": len(results),
               "ok": sum(1 for x in results if x.get("ok")), "results": results}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sys.exit(0 if summary["ok"] == summary["count"] else 2)


if __name__ == "__main__":
    main()
