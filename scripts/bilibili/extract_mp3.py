#!/usr/bin/env python3
"""素材早就下好了、事后才想要 MP3 时用这个 —— 不重下视频。

    python extract_mp3.py ./B站素材                 # 目录下所有 mp4 → 同名 mp3
    python extract_mp3.py ./B站素材 --dry-run       # 只看将走哪条路
    python extract_mp3.py ./B站素材 --match 07      # 只补 07
    python extract_mp3.py ./B站素材 --source video  # 强制从 mp4 抽（不联网要音流）

优先复用 `*_meta.json` 里的 bvid/cid 去取 DASH 音流（码率高、音质好）；
meta 缺失或取流失败时才从本地 mp4 抽轨。完成后回写 meta 的 `local_files.mp3`。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bili_api  # noqa: E402
import config  # noqa: E402
import media  # noqa: E402


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def find_meta(video: Path) -> Path | None:
    """视频旁的 meta 文件：`<stem>_meta.json` / `meta.json` / `<stem>_P1_meta.json`。"""
    stem = video.stem
    for cand in (video.with_name(f"{stem}_meta.json"),
                 video.parent / "meta.json",
                 video.with_name(f"{stem.rsplit('_P', 1)[0]}_meta.json")):
        if cand.exists():
            return cand
    return None


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="给已下载的 B 站素材补 MP3")
    p.add_argument("dir", help="素材目录（内含 *.mp4）")
    p.add_argument("--match", default=None, help="只处理文件名含该串的视频")
    p.add_argument("--source", default="auto", choices=("auto", "url", "video"),
                   help="url=只用 DASH 音流；video=只从本地 mp4 抽轨")
    p.add_argument("--bitrate", default=config.DEFAULT_MP3_BITRATE)
    p.add_argument("--force", action="store_true", help="已存在 mp3 也重做")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)

    root = Path(args.dir)
    if not root.is_dir():
        log(f"不是目录：{root}")
        return 2
    vids = sorted([p for p in root.glob("**/*.mp4")
                   if not p.name.startswith(".") and (not args.match or args.match in p.name)])
    if not vids:
        log("目录里没有 mp4")
        return 2

    done, failed = 0, 0
    for v in vids:
        mp3 = v.with_suffix(".mp3")
        meta_path = find_meta(v)
        meta = {}
        if meta_path:
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        bvid, cid = meta.get("bvid"), meta.get("cid")

        if mp3.exists() and not args.force:
            log(f"· 跳过（已存在）{mp3.name}")
            continue

        plan = "video(本地抽轨)"
        if args.source in ("auto", "url") and bvid and cid:
            plan = "url(DASH 音流)"
        log(f"[{v.name}] 计划走 {plan}")
        if args.dry_run:
            continue

        try:
            if plan.startswith("url"):
                res = media.fetch_mp3(meta, root, v.stem if "_" in v.stem else None,
                                      args.bitrate, log=log)
                if res.get("via") == "video-transcode" and args.source == "url":
                    raise RuntimeError("音流不可用，已终止（--source url）")
            else:
                res = media.to_mp3(v, mp3, args.bitrate)
                res["via"] = "video-transcode"
        except Exception as e:  # noqa: BLE001
            log(f"  ✗ {e}")
            failed += 1
            continue

        done += 1
        log(f"  ✓ {Path(res['path']).name} · {res.get('bitrate', '-')} · {res.get('via')}")
        if meta_path and Path(res["path"]).parent.resolve() == root.resolve():
            # 只在产物落回同一目录时回写，避免把 meta 指向目录外的临时文件
            meta.setdefault("local_files", {})["mp3"] = res
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                 encoding="utf-8")

    log(f"\n完成 {done} 条，失败 {failed} 条")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
