#!/usr/bin/env python3
"""
extract_mp3.py — 给**已下载**的素材补 MP3 音轨（不重新下载视频）

取音频有两条路，脚本默认自动择优（来源链定义在 `media.SPECS['mp3']`）：

  ① **音频直链**（首选）：读 meta.json 的 `audio_url`（= 接口 `music.play_url`）
     · 链接是 mp3 且未指定码率 → **原样落盘，零转码零损失**
     · 是 m4a/aac → 转成 MP3
     · 链接过期 / 时长与视频差得多 → 自动回退 ②
  ② **本地视频抽轨**（兜底）：ffmpeg 从 mp4 抽音轨转 MP3。mp4 里的音轨只有 ~52k，
     音质明显低于直链（实测 192k/128k vs 51.8k），仅在 ① 不可用时使用。

⚠️ AAC→MP3 属有损转有损，不会提升音质。要**保留原始音轨**就别用本脚本：
    ffmpeg -i in.mp4 -vn -acodec copy out.aac

用法：
    python extract_mp3.py <素材目录>                  # 目录下所有 .mp4 → 同名 .mp3
    python extract_mp3.py <素材目录> --match 07       # 只处理文件名含该串的条目
    python extract_mp3.py <素材目录> --source url     # 强制只走音频直链（排障）
    python extract_mp3.py <素材目录> --source video   # 强制只从 mp4 抽轨
    python extract_mp3.py <素材目录> --bitrate 192    # 固定码率（默认 auto 自适应 / 原样保存）
    python extract_mp3.py <素材目录> --force          # 覆盖已存在的 mp3
    python extract_mp3.py <素材目录> --dry-run        # 只显示将做什么，不写文件
    python extract_mp3.py <单个视频.mp4> -o <输出.mp3> # 单文件模式
    python extract_mp3.py <素材目录> --json           # stdout 只打 JSON

stdout：JSON 汇总（ok / skipped / failed / results / total_bytes）。
返回码 0=全部成功或无待办 / 2=有失败。

⚠️ 单文件模式配 `-o <素材目录外的路径>` 时**不会**回写 meta（防止把素材账目指向外部文件）。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import media  # noqa: E402
from media import (Ctx, MP3_ID, find_ffmpeg, plan_mp3_source,  # noqa: E402
                   probe_audio_kbps)

MP3_SUFFIX = ".mp3"

VIA_LABEL = {"audio-url-native": "音频直链·原样", "audio-url-transcoded": "音频直链·转码",
             "video-transcode": "视频抽轨"}


def load_meta_for(video: Path) -> tuple:
    """找同目录的 `<stem>_meta.json`。返回 (dict, Path or None)。"""
    mp = video.with_name(video.stem + "_meta.json")
    if mp.exists():
        try:
            return json.loads(mp.read_text(encoding="utf-8")), mp
        except Exception:  # noqa: BLE001
            return {}, mp
    return {}, None


def write_meta_path(meta_path: Path, info: dict, dest: Path) -> bool:
    """把 mp3 落盘信息写进 meta.json 的 `local_files.mp3`（下游技能靠这个找文件）。

    ⚠️ **仅当目标 mp3 与 meta 同目录时才回写**。历史上单文件模式 `-o /tmp/x.mp3`
    也会回写素材 meta，把 `local_files.mp3.path` 指到素材目录外 —— 静默污染账目
    （实测踩到过，已修）。
    """
    if not meta_path or not meta_path.exists():
        return False
    if Path(dest).parent.resolve() != Path(meta_path).parent.resolve():
        return False
    try:
        d = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False
    lf = d.get("local_files") or {}
    lf["mp3"] = info
    d["local_files"] = lf
    meta_path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def make_one(video: Path, dest: Path, meta: dict, bitrate: str, source: str) -> dict:
    """取 MP3：优先音频直链（音质高），回退本地视频抽轨。

    整条来源链在 `media.py`（与主命令共用同一份实现），本函数只做上下文装配。
    """
    ctx = Ctx(meta=meta, outdir=Path(dest).parent, dest=Path(dest),
              bitrate=bitrate, video={"path": str(video)})
    return media.fetch_media(MP3_ID, ctx, source)


def collect(job: Path, match: str) -> list:
    """收集待处理的 mp4。单文件模式直接返回它。"""
    if job.is_file():
        return [job]
    vids = sorted(p for p in job.glob("*.mp4") if p.is_file())
    if match:
        vids = [p for p in vids if p.name.startswith(match) or match in p.name]
    return vids


def to_mp3_path(video: Path, out: str) -> Path:
    return Path(out).expanduser().resolve() if out else video.with_suffix(MP3_SUFFIX)


def describe(meta: dict, video: Path, bitrate: str, source: str) -> tuple:
    """给出「这条会怎么转」的**预告**。

    与真实执行共用 `media.plan_mp3_source()`，所以预告与实做不会漂移
    （历史实现里 dry-run 是另一套独立分支，容易和实际行为不一致）。
    """
    plan = plan_mp3_source(meta, bitrate)
    if source == "video":
        kbps = probe_audio_kbps(video)
        return "本地视频抽轨（ffmpeg）", media.pick_mp3_bitrate(kbps, bitrate)[1]
    if source == "url":
        return ("音频直链 audio_url → " +
                ("原样保存（零转码，保真）" if plan.predicted_native else "转码为 MP3"),
                "" if plan.predicted_native else plan.url_note)
    return plan.summary, ""


def main():
    ap = argparse.ArgumentParser(
        description="给已下载的抖音素材补 MP3 音轨（优先音频直链，回退视频抽轨）")
    ap.add_argument("target", help="素材目录（扫 *.mp4 + 同名 *_meta.json）或单个视频文件")
    ap.add_argument("-o", "--out", default="", help="单文件模式的输出 mp3 路径")
    ap.add_argument("--match", default="", help="只处理文件名含该串的条目（如 07）")
    ap.add_argument("--source", default="auto", choices=["auto", "url", "video"],
                    help="auto=优先音频直链、失败回退视频抽轨（默认）")
    ap.add_argument("--bitrate", default="",
                    help="MP3 码率；留空=直链原样保存 / 转码时按源码率自适应")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的 mp3")
    ap.add_argument("--dry-run", action="store_true", help="只显示将做什么，不写文件")
    ap.add_argument("--json", dest="as_json", action="store_true",
                    help="stdout 只打 JSON（进度不输出）")
    a = ap.parse_args()

    def say(msg):
        if not a.as_json:
            print(msg, file=sys.stderr, flush=True)

    job = Path(a.target).expanduser().resolve()
    if not job.exists():
        sys.exit(f"路径不存在：{job}")
    if a.source != "url" and not find_ffmpeg():
        sys.exit("找不到 ffmpeg（既无 imageio-ffmpeg 也无系统 ffmpeg）")

    vids = collect(job, a.match)
    if not vids:
        sys.exit(f"没找到可处理的 mp4：{job}" + (f"（--match {a.match}）" if a.match else ""))
    if a.match and not a.as_json:
        say(f"匹配到 {len(vids)} 个文件")

    results, skipped, failed, total = [], 0, 0, 0
    for i, vid in enumerate(vids, 1):
        dest = to_mp3_path(vid, a.out)
        meta, meta_path = load_meta_for(vid)
        label = f"[{i}/{len(vids)}] {vid.name}"

        # dry-run 优先于「已存在则跳过」，否则对已有 mp3 的素材预览什么都看不到
        if a.dry_run:
            src_desc, note = describe(meta, vid, a.bitrate, a.source)
            exists = dest.exists()
            say(f"{label}\n    → 将转 {dest.name}  来源：{src_desc}"
                + (f"  {note}" if note else "")
                + ("  · 目标已存在，实际运行会跳过（--force 覆盖）" if exists else ""))
            results.append({"video": str(vid), "mp3": str(dest), "status": "dry-run",
                            "source": src_desc, "exists": exists})
            continue

        if dest.exists() and not a.force:
            skipped += 1
            say(f"{label}\n    ↷ 已存在 {dest.name}，跳过（--force 覆盖）")
            results.append({"video": str(vid), "mp3": str(dest), "status": "skipped"})
            continue

        try:
            info = make_one(vid, dest, meta, a.bitrate, a.source)
        except Exception as e:  # noqa: BLE001
            failed += 1
            say(f"{label}\n    ✗ {type(e).__name__}: {str(e)[:200]}")
            results.append({"video": str(vid), "mp3": str(dest),
                            "status": "failed", "error": str(e)})
            continue

        wrote = write_meta_path(meta_path, info, dest) if meta_path else False
        total += info["bytes"]
        via = VIA_LABEL.get(info.get("via", ""), info.get("via", ""))
        say(f"{label}\n    ✓ {dest.name}  {info['bytes']/1048576:.2f}MB  "
            f"{info['bitrate']}  [{via}]  {info['note']}"
            + ("  · 已回写 meta" if wrote else "  · 无 meta 可回写"))
        results.append({"video": str(vid), "mp3": str(dest), "status": "ok",
                        "bytes": info["bytes"], "bitrate": info["bitrate"],
                        "via": info.get("via"), "duration": info.get("duration"),
                        "note": info["note"], "meta_updated": wrote})

    summary = {"ok": sum(1 for r in results if r["status"] == "ok"),
               "skipped": skipped, "failed": failed,
               "count": len(vids), "total_bytes": total,
               "total_mb": round(total / 1048576, 2), "results": results}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not a.as_json:
        say(f"\n完成：成功 {summary['ok']} · 跳过 {summary['skipped']} · "
            f"失败 {summary['failed']} · 合计 {summary['total_mb']}MB")
    sys.exit(2 if failed else 0)


if __name__ == "__main__":
    main()
