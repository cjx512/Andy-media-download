#!/usr/bin/env python3
"""批量下载 + 可读命名：`<序号>_<UP主>_<标题>.mp4`。

和主入口的区别：主入口按 `<bvid>_<标题>/` 建子目录、文件名固定（video.mp4），
适合程序消费；本脚本直接**以最终名落盘**（内部传 stem），打开素材库就能看懂，
平铺在一个目录里也不互相覆盖。

    python batch_download_named.py urls.txt -o ./B站素材 --numbered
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


def read_items(path: Path) -> list:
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


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="批量下载 B 站链接，落 `<序号>_<UP主>_<标题>.*` 可读文件名")
    p.add_argument("urls", help="链接清单，每行一个；也认 '<序号> <链接>'")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--numbered", action="store_true", help="解析行首序号（沿用你原文的顺序）")
    p.add_argument("--scheme", default="author-title", choices=("author-title", "title"))
    p.add_argument("--layout", default="flat", choices=("flat", "per-item"))
    p.add_argument("--title-max", type=int, default=30)
    p.add_argument("--what", default="video,cover")
    p.add_argument("--quality", default=config.DEFAULT_QUALITY)
    p.add_argument("--codec", default="auto")
    p.add_argument("--bitrate", default=config.DEFAULT_MP3_BITRATE)
    p.add_argument("--pages", default="")
    p.add_argument("--danmaku-format", default="xml", choices=("xml", "txt"))
    p.add_argument("--cookie", default=None)
    p.add_argument("--dry-run", action="store_true", help="只打印将生成的文件名，不下载")
    args = p.parse_args(argv)

    if args.cookie:
        config.COOKIE = args.cookie

    what = [w.strip() for w in args.what.split(",") if w.strip()]
    bad = [w for w in what if w not in WHAT_ALL]
    if bad:
        log(f"未知 --what：{bad}")
        return 2

    outroot = Path(args.out) if args.out else (config.OUT_ROOT / "named")
    outroot.mkdir(parents=True, exist_ok=True)
    items = read_items(Path(args.urls))
    if not items:
        log("清单里没有链接")
        return 2

    results, ok_all = [], True
    t0 = time.time()
    for i, (idx, url) in enumerate(items, 1):
        n = idx if (args.numbered and idx) else i
        try:
            parsed = bili_api.parse_input(url)
            vdata = bili_api.view(bvid=parsed["bvid"], aid=parsed["aid"])
        except Exception as e:  # noqa: BLE001
            log(f"[{n}] 解析失败：{e}")
            results.append({"index": n, "ok": False, "error": str(e)})
            ok_all = False
            continue

        total = len(vdata.get("pages") or []) or 1
        page = parsed["page"] if parsed["page"] <= total else 1
        meta = bili_api.normalize(vdata, page)
        meta["_fetch_path"] = "api"
        stem = naming.build_stem(n, meta.get("author", ""),
                                 meta.get("title", ""), args.scheme, args.title_max)
        log(f"\n=== [{n}/{len(items)}] {stem}")

        if args.dry_run:
            row = {"index": n, "stem": stem, "title": meta["title"],
                   "author": meta["author"], "page": page, "total_pages": total}
            results.append(row)
            print(json.dumps(row, ensure_ascii=False))
            continue

        outdir = outroot / stem if args.layout == "per-item" else outroot
        outdir.mkdir(parents=True, exist_ok=True)
        use_stem = None if args.layout == "per-item" else stem
        files, errors = media.fetch_all(
            meta, outdir, what=what, stem=use_stem, quality=args.quality,
            codec=args.codec, bitrate=args.bitrate, danmaku_fmt=args.danmaku_format,
            max_mb=config.MAX_FILE_MB, log=log,
        )
        meta["local_files"] = files
        meta["download_errors"] = errors
        meta_path = outdir / ((f"{stem}_meta.json") if use_stem else "meta.json")
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        ok = not errors
        ok_all = ok_all and ok
        results.append({"index": n, "stem": stem, "ok": ok,
                        "files": list(files), "errors": errors})
        log(f"  {'✓' if ok else '✗'} {stem} → {', '.join(files) or '无产物'}")

    print(json.dumps({"ok": ok_all, "count": len(results), "outdir": str(outroot),
                      "elapsed_s": round(time.time() - t0, 1),
                      "results": results}, ensure_ascii=False, indent=2))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
