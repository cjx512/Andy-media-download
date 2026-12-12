#!/usr/bin/env python3
"""只解析不下下载：拿标题 / UP 主 / 时长 / 分 P / 互动数据 / 可用画质 / 字幕轨。

    python fetch_bili.py "<链接>" --pretty
    python fetch_bili.py "<链接>" --streams      # 列出实际可用的画质与编码
    python fetch_bili.py "<链接>" --danmaku 5    # 先看 5 条弹幕
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bili_api  # noqa: E402
import config  # noqa: E402


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="只解析 B 站链接，输出元数据 JSON")
    p.add_argument("url")
    p.add_argument("-p", "--page", type=int, default=None, help="分 P（默认跟随链接 ?p=N）")
    p.add_argument("--pretty", action="store_true", help="缩进输出（默认紧凑）")
    p.add_argument("--streams", action="store_true", help="额外列出可用画质/编码/码率")
    p.add_argument("--danmaku", type=int, nargs="?", const=5, default=0,
                   help="额外抓取并打印前 N 条弹幕")
    p.add_argument("--cookie", default=None)
    args = p.parse_args(argv)

    if args.cookie:
        config.COOKIE = args.cookie

    parsed = bili_api.parse_input(args.url)
    v = bili_api.view(bvid=parsed["bvid"], aid=parsed["aid"])
    page = args.page or parsed["page"]
    meta = bili_api.normalize(v, page)
    meta["_fetch_path"] = "api"

    if args.streams:
        try:
            s = bili_api.playurl(meta["bvid"], meta["cid"], quality="best")
            meta["_streams"] = {
                "mode": s["mode"],
                "endpoint": s.get("_endpoint"),
                "accept_quality": s["accept_quality"],
                "accept_description": s["accept_description"],
                "video": [{"id": v_["id"], "quality": config.ID_QUALITY.get(v_["id"]),
                           "codecs": v_["codecs"], "size": f"{v_['width']}x{v_['height']}",
                           "kbps": round(v_["bandwidth"] / 1000)}
                          for v_ in s["video"]],
                "audio": [{"id": a["id"], "codecs": a["codecs"],
                           "kbps": round(a["bandwidth"] / 1000)} for a in s["audio"]],
            }
            meta["_streams"]["picked"] = {
                k: (v_ if not isinstance(v_, dict) else
                    {"codecs": v_.get("codecs"), "kbps": round((v_.get("bandwidth") or 0) / 1000)})
                for k, v_ in (bili_api.pick_stream(s, "best").items())
            }
        except Exception as e:  # noqa: BLE001
            meta["_streams_error"] = str(e)
    if args.danmaku:
        try:
            dms = bili_api.fetch_danmaku(meta["cid"])
            meta["_danmaku_total"] = len(dms)
            meta["_danmaku_sample"] = [
                {"t": round((d.get("progress") or 0) / 1000, 2), "text": d.get("content")}
                for d in dms[:args.danmaku]
            ]
        except Exception as e:  # noqa: BLE001
            meta["_danmaku_error"] = str(e)

    print(json.dumps(meta, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
