#!/usr/bin/env python3
"""
douyin_download.py — 抖音「解析 + 下载」一站式入口（douyin-download 技能主命令）

一条命令完成：解析分享链接 → 拿到无水印直链 → 下载到本地 → 落 meta.json。

用法：
    python douyin_download.py "<分享链接>"                        # 默认下到 ./douyin_downloads/<id>_<标题>/
    python douyin_download.py "<链接>" -o ./out                   # 指定输出目录
    python douyin_download.py "<链接>" --what video,audio,cover    # 指定要下的东西
    python douyin_download.py "<链接>" --what video,mp3,cover      # 连 MP3 一起取
    python douyin_download.py "<链接>" --json-only                 # 只解析不下载
    python douyin_download.py --batch urls.txt                     # 批量（每行一个链接）
    python douyin_download.py "<链接>" --path browser              # 强制走浏览器兜底

    python douyin_download.py --selfcheck     # 环境自检（换机器后第一条命令）
    python douyin_download.py --version

--what 可选值：video / cover / audio(WAV) / mp3 / images
    mp3 优先走接口的音频直链（实测是完整音轨且码率远高于视频内嵌音轨），
    链接不可用时回退到本地视频抽轨。

--stem <名称>
    直接以 `<名称>.mp4` / `<名称>.mp3` / `<名称>_封面.jpg` / `<名称>_meta.json` 落盘，
    而不是固定名 video.mp4 / audio.mp3 / cover.jpg / meta.json。
    批量模式（batch_download_named.py）内部用它，于是**路径从生成那一刻就是对的**，
    无需「先落固定名 → 再改名 → 再回写 meta 路径」那条纠错链路。

stdout：JSON 汇总（ok / outdir / files / errors / meta），供上层 agent 直接消费。
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import config
import media
import transcript
from fetch_douyin import parse
from naming import safe_name

VERSION = "2.0.0"


def outdir_for(meta: dict, explicit: str = "") -> Path:
    if explicit:
        return Path(explicit).expanduser()
    tag = f"{meta.get('video_id','unknown')}_{safe_name(meta.get('title',''))}"
    return Path(config.DEFAULT_OUT_ROOT).expanduser() / tag


def one(url: str, explicit_out: str = "", what: str = "auto",
        force_path: str = "", json_only: bool = False,
        bitrate: str = "", source: str = "auto", stem: str = "",
        do_transcript: bool = True) -> dict:
    meta = parse(url.strip(), force_path)
    if "error" in meta:
        return {"ok": False, "url": url, "error": meta["error"]}

    outdir = outdir_for(meta, explicit_out)
    outdir.mkdir(parents=True, exist_ok=True)

    if json_only:
        mp = outdir / (f"{stem}_meta.json" if stem else "meta.json")
        mp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "parsed_only": True, "outdir": str(outdir),
                "meta": str(mp), "info": _brief(meta)}

    # 直接把 meta（dict）交给下载层，不再落 `_meta_in.json` 种子文件再删
    res = media.fetch_all(meta, outdir, what=what, stem=stem,
                          bitrate=bitrate, source=source)

    # 口播稿：MP3 是刚才顺手下的，直接拿去转写 —— 素材进库那一步就把文案一起落好。
    # ⚠️ 失败不抛（transcript.attach 内部吞异常），视频照算下载成功。
    tri = {"status": "skipped", "reason": "无视频产物"}
    vid = (res.get("files") or {}).get("video") or {}
    if vid.get("path"):
        tri = transcript.attach(Path(res["meta"]), Path(vid["path"]),
                                enabled=do_transcript,
                                say=lambda m: print(m, file=sys.stderr, flush=True))

    return {"ok": res["ok"], "outdir": res["outdir"], "meta": res["meta"],
            "files": res["files"], "errors": res["errors"], "info": _brief(meta),
            "transcript": tri}


def _brief(m: dict) -> dict:
    return {
        "video_id": m.get("video_id"),
        "title": m.get("title"),
        "author": m.get("author"),
        "author_douyin_id": m.get("author_douyin_id"),
        "publish_time": m.get("publish_time"),
        "duration_s": m.get("duration_s"),
        "is_note": m.get("is_note"),
        "images": len(m.get("images") or []),
        "stats": m.get("stats"),
        "source_url": m.get("source_url"),
        "_fetch_path": m.get("_fetch_path"),
    }


# ------------------------------------------------------------------ 环境自检
def selfcheck() -> dict:
    """报告运行依赖齐备情况与可用功能矩阵。

    独立导出到别的 WorkBuddy 实例后，第一条命令就该跑这个：一眼看出缺什么、
    缺的东西会影响哪些功能，而不是等下载失败再猜。
    """
    checks = {}

    def probe(name, fn, impact, required=False):
        try:
            ok, detail = fn()
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"{type(e).__name__}: {e}"
        checks[name] = {"ok": bool(ok), "detail": detail, "impact": impact,
                        "required": required}

    def _requests():
        import requests
        return True, f"requests {requests.__version__}"

    def _ytdlp():
        import shutil as _sh
        p = _sh.which("yt-dlp") or str(Path(sys.executable).parent / "yt-dlp")
        if Path(p).exists():
            return True, p
        return False, "未找到（pip install yt-dlp）"

    def _node():
        n = config.find_node()
        return (True, n) if n else (False, "未找到 node")

    def _playwright():
        cand = config.find_workbuddy_dir("binaries/node/workspace/node_modules/playwright")
        if cand:
            return True, str(cand)
        import shutil as _sh
        if _sh.which("playwright"):
            return True, "playwright (PATH)"
        return False, "未安装（npm i playwright；仅最难链接才需要）"

    probe("requests", _requests, "全部网络下载", required=True)
    probe("ffmpeg", lambda: ((lambda f: (bool(f), f or "未找到"))(media.find_ffmpeg())),
          "MP3 转码 / WAV 抽轨（--what mp3,audio）", required=True)
    probe("yt-dlp", _ytdlp, "解析兜底 + 视频下载兜底")
    probe("node", _node, "浏览器兜底（最难的那批链接）")
    probe("playwright", _playwright, "浏览器兜底")
    probe("asr-key", lambda: ((True, config.ASR_MODEL + " · Groq") if config.ASR_API_KEY
                              else (False, "未找到 GROQ_API_KEY（~/.workbuddy/.secrets.json）")),
          "口播稿（_逐字稿 / _连贯稿）。缺了只会跳过文案，不影响视频下载")

    caps = {
        "video": checks["requests"]["ok"],
        "cover": checks["requests"]["ok"],
        "images": checks["requests"]["ok"],
        "mp3(音频直链·原样)": checks["requests"]["ok"],
        "mp3(转码/视频抽轨)": checks["ffmpeg"]["ok"],
        "audio(WAV)": checks["ffmpeg"]["ok"],
        "口播稿(逐字稿+连贯稿)": checks["asr-key"]["ok"],
        "解析: direct API": True,
        "解析: yt-dlp": checks["yt-dlp"]["ok"],
        "解析: 浏览器兜底": checks["node"]["ok"] and checks["playwright"]["ok"],
    }
    missing_required = [k for k, v in checks.items() if v["required"] and not v["ok"]]
    return {"version": VERSION, "python": sys.version.split()[0],
            "ok": not missing_required, "missing_required": missing_required,
            "checks": checks, "capabilities": caps}


def main():
    ap = argparse.ArgumentParser(description="抖音解析 + 下载")
    ap.add_argument("url", nargs="?", help="抖音分享链接 / 视频页 URL")
    ap.add_argument("-o", "--out", default="", help="输出目录（默认 ./douyin_downloads/<id>_<标题>）")
    ap.add_argument("--what", default="auto",
                    help="video,cover,audio(WAV),mp3,images 的逗号组合；默认 auto")
    ap.add_argument("--bitrate", default="",
                    help="MP3 码率（留空=直链原样保存/转码时按源码率自适应）")
    ap.add_argument("--source", "--mp3-source", dest="source", default="auto",
                    choices=["auto", "url", "video"],
                    help="MP3 来源：auto=优先音频直链、失败回退视频抽轨（--mp3-source 为兼容别名）")
    ap.add_argument("--path", default="", choices=["", "api", "ytdlp", "browser"],
                    help="强制指定解析路径")
    ap.add_argument("--stem", default="",
                    help="以 <名称>.* 直接落盘（批量模式用），而非固定名 video.mp4/audio.mp3")
    ap.add_argument("--json-only", action="store_true", help="只解析不下载")
    ap.add_argument("--no-transcript", dest="transcript", action="store_false",
                    default=True, help="不生成口播稿（默认每条都会出 _逐字稿/_连贯稿）")
    ap.add_argument("--batch", default="", help="批量文件：每行一个链接")
    ap.add_argument("--selfcheck", action="store_true", help="打印环境自检 JSON 后退出")
    ap.add_argument("--version", action="version", version=f"douyin-download {VERSION}")
    a = ap.parse_args()

    if a.selfcheck:
        r = selfcheck()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        sys.exit(0 if r["ok"] else 1)

    if a.batch:
        urls = [ln.strip() for ln in Path(a.batch).read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.startswith("#")]
    elif a.url:
        urls = [a.url]
    else:
        ap.print_help()
        sys.exit(1)

    results = []
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for u in urls:
        r = one(u, a.out, a.what, a.path, a.json_only, a.bitrate, a.source, a.stem,
                a.transcript)
        r["url"] = u
        results.append(r)
        mark = "✓" if r.get("ok") else "✗"
        title = (r.get("info") or {}).get("title") or r.get("error", "")
        print(f"  {mark} {title}", file=sys.stderr)

    summary = {"at": ts, "count": len(results),
               "ok": sum(1 for r in results if r.get("ok")), "results": results}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sys.exit(0 if summary["ok"] == summary["count"] else 2)


if __name__ == "__main__":
    main()
