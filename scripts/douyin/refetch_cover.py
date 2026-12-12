#!/usr/bin/env python3
"""
refetch_cover.py — 给**已下载**的素材换封面 / 升级到最高清，不用重下视频。

真实场景：
  1) 先按默认字段下了封面，后来发现跟作者主页/信息流上看到的那张不一样；
  2) 想把封面从接口默认的 360p 换成发布者上传的原图（高清）。

用法：
    # 自动择优：把封面升到接口允许的最高清（推荐，下完素材后跑一次）
    python refetch_cover.py ./抖音素材 --best

    # 只看比较结果，不写文件
    python refetch_cover.py ./抖音素材 --best --dry-run

    # 指定来源
    python refetch_cover.py ./抖音素材 --source cover_original_scale
    python refetch_cover.py ./抖音素材 --source origin_cover --match 03

    # 看看每条都有哪些来源可选（只打印，不下载）
    python refetch_cover.py ./抖音素材 --list

来源：
    cover_original_scale  发布者上传的封面原图（= 作者主页/信息流网格显示的那张）★语义默认
    cover                 封面裁剪版
    origin_cover          视频首帧原图（没有标题字）
    dynamic_cover         动态封面 URL；**其 `/obj/` 形态往往就是封面原图的高分辨率版** ← --best 的挑战者

--best 的判定（必须实测像素，不能信字段名，也不能信接口里的 width/height —— 实测常不准）：
    1. 先取语义首选 `cover_original_scale`（缺失则 `cover`）作为基准，下载并解析真实宽高；
    2. 再取 `dynamic_cover`，同样解析真实宽高；
    3. 仅当它**宽 ≥ 基准的 1.2 倍** 且 **宽高比与基准相差 ≤ 3%**（= 同一张图的不同分辨率版本，
       而非另一张构图不同的图）时，才升级到它；
    4. 否则保持基准不变。
    排除 `gaussian_cover`：它尺寸更大（如 540x960）但内容是**高斯模糊图**，抖音用来做背景，不可当封面。

注意：`cover_candidates` 里的 CDN 链接**带时效**，过期了要先重跑 `douyin_download.py`
或 `fetch_douyin.py` 刷新 meta，再来换封面。
"""
import argparse
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402

# 用 config 里的 CDN 请求头（带 Referer，否则抖音 CDN 403）——不再本地重复定义一份
HEADERS = config.CDN_HEADERS

SOURCES = ("cover_original_scale", "cover", "origin_cover", "dynamic_cover")
BASE_SOURCES = ("cover_original_scale", "cover")
HD_SOURCE = "dynamic_cover"
MIN_GAIN = 1.2      # 挑战者宽度至少是基准的多少倍才值得换
RATIO_TOL = 0.03    # 宽高比允许的相对偏差（超了说明不是同一张图）


# ---------------------------------------------------------------- 基础工具

def dims(b: bytes):
    """从字节流解析真实尺寸，返回 (fmt, w, h)。纯标准库，不依赖 PIL。"""
    if b[:3] == b"\xff\xd8\xff":
        i = 2
        while i < len(b) - 9:
            if b[i] == 0xFF:
                m = b[i + 1]
                if m in (0xC0, 0xC1, 0xC2, 0xC3):
                    h = int.from_bytes(b[i + 5:i + 7], "big")
                    w = int.from_bytes(b[i + 7:i + 9], "big")
                    return "jpeg", w, h
                i += 2 + int.from_bytes(b[i + 2:i + 4], "big")
            else:
                i += 1
        return "jpeg", 0, 0
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        c = b[12:16]
        if c == b"VP8X":
            return ("webp", int.from_bytes(b[24:27], "little") + 1,
                    int.from_bytes(b[27:30], "little") + 1)
        if c == b"VP8 ":
            return ("webp", int.from_bytes(b[26:28], "little") & 0x3FFF,
                    int.from_bytes(b[28:30], "little") & 0x3FFF)
        if c == b"VP8L":
            n = int.from_bytes(b[21:25], "little")
            return "webp", (n & 0x3FFF) + 1, ((n >> 14) & 0x3FFF) + 1
        return "webp", 0, 0
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
    return "?", 0, 0


def is_animated_webp(b: bytes) -> bool:
    return b[:4] == b"RIFF" and b[8:12] == b"WEBP" and b[12:16] == b"VP8X" and bool(b[20] & 0x02)


def fetch_bytes(url: str) -> bytes:
    import requests
    r = requests.get(url, headers=HEADERS, timeout=60)
    r.raise_for_status()
    if len(r.content) < 200:
        raise ValueError(f"响应过小（{len(r.content)}B），可能是封禁页")
    return r.content


def save_image(raw: bytes, dest: Path, fmt: str):
    """把原始字节存成 dest。webp/png 且 PIL 可用时转 JPEG（后缀与内容一致）。
    返回 (实际路径, 实际格式)。"""
    if fmt in ("webp", "png"):
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(raw))
            if getattr(im, "is_animated", False):
                im.seek(0)
            im.convert("RGB").save(dest, quality=95, subsampling=0, optimize=True)
            return dest, "jpeg"
        except Exception:
            alt = dest.with_suffix(".webp" if fmt == "webp" else ".png")
            alt.write_bytes(raw)
            return alt, fmt
    dest.write_bytes(raw)
    return dest, fmt


# ---------------------------------------------------------------- 择优逻辑

def best_cover(cands: dict, min_gain: float = MIN_GAIN, ratio_tol: float = RATIO_TOL):
    """按 --best 规则挑出最高清的封面源。返回 dict 或 None（无可用源）。"""
    base_src = next((s for s in BASE_SOURCES if cands.get(s)), None)
    if not base_src:
        return None
    try:
        raw_b = fetch_bytes(cands[base_src])
    except Exception as e:
        return {"error": f"基准源下载失败（{base_src}）: {e}", "source": base_src}
    fmt_b, w_b, h_b = dims(raw_b)
    best = {"source": base_src, "url": cands[base_src], "raw": raw_b,
            "fmt": fmt_b, "w": w_b, "h": h_b, "note": "基准（无更大同构图）"}

    chal = cands.get(HD_SOURCE)
    if not (chal and w_b and h_b):
        return best
    try:
        raw_c = fetch_bytes(chal)
    except Exception:
        return best
    fmt_c, w_c, h_c = dims(raw_c)
    if not (w_c and h_c):
        return best
    gain = w_c / w_b
    ratio_drift = abs(w_c / h_c - w_b / h_b)
    if ratio_drift <= ratio_tol and gain >= min_gain:
        best = {"source": HD_SOURCE, "url": chal, "raw": raw_c,
                "fmt": fmt_c, "w": w_c, "h": h_c,
                "animated": is_animated_webp(raw_c),
                "note": f"原图 ×{gain:.1f}（宽高比偏差 {ratio_drift:.4f}）"}
    else:
        best["note"] = (f"基准（{HD_SOURCE} 仅 {w_c}x{h_c}，"
                        f"gain {gain:.2f} / 偏差 {ratio_drift:.4f}，不达标）")
    return best


def upgrade_one(meta_path: Path, cover_path: Path = None, suffix: str = "_封面.jpg",
                dry_run: bool = False, verbose: bool = True) -> dict:
    """对单条素材执行 --best 择优。供 batch_download_named.py 复用。"""
    d = json.loads(meta_path.read_text(encoding="utf-8"))
    stem = meta_path.name[: -len("_meta.json")]
    cover_path = cover_path or meta_path.parent / f"{stem}{suffix}"
    cands = d.get("cover_candidates") or {}
    got = best_cover(cands)
    if not got:
        return {"stem": stem, "ok": False, "reason": "无可用封面源"}
    if got.get("error"):
        return {"stem": stem, "ok": False, "reason": got["error"], "source": got["source"]}

    if dry_run:
        return {"stem": stem, "ok": True, "dry_run": True, "source": got["source"],
                "dim": f"{got['w']}x{got['h']}", "note": got["note"]}

    real_path, real_fmt = save_image(got["raw"], cover_path, got["fmt"])
    d["thumbnail"] = got["url"]
    d["_thumbnail_source"] = got["source"]
    d["_cover_resolution"] = f"{got['w']}x{got['h']}"
    d["_cover_note"] = got["note"]
    lf = d.get("local_files") or {}
    if isinstance(lf.get("cover"), dict):
        lf["cover"]["path"] = str(real_path.resolve())
        lf["cover"]["bytes"] = real_path.stat().st_size
        lf["cover"]["via"] = got["source"]
    d["local_files"] = lf
    meta_path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

    if verbose:
        print(f"  {'★' if got['source'] == HD_SOURCE else '·'} {stem}\n"
              f"      {got['source']} · {got['w']}x{got['h']} · "
              f"{real_path.stat().st_size / 1024:.0f}KB · {got['note']} · {real_fmt}",
              file=sys.stderr, flush=True)
    return {"stem": stem, "ok": True, "source": got["source"], "dim": f"{got['w']}x{got['h']}",
            "bytes": real_path.stat().st_size, "fmt": real_fmt, "note": got["note"],
            "file": real_path.name, "upgraded": got["source"] == HD_SOURCE}


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description="给已下载的素材换封面 / 升级到最高清")
    ap.add_argument("dir", help="素材目录（内含 *_meta.json）")
    ap.add_argument("--best", action="store_true",
                    help="自动择优：取接口允许的最高清（推荐）")
    ap.add_argument("--source", default="auto",
                    help=f"指定封面来源：auto（默认）| {' | '.join(SOURCES)}")
    ap.add_argument("--match", default="", help="只处理文件名以该串开头的条目（如 03）")
    ap.add_argument("--suffix", default="_封面.jpg", help="封面文件名后缀")
    ap.add_argument("--dry-run", action="store_true", help="只比较，不写文件")
    ap.add_argument("--list", action="store_true", help="只列出每条可用的封面来源，不下载")
    a = ap.parse_args()

    root = Path(a.dir).expanduser().resolve()
    metas = sorted(root.glob("*_meta.json"))
    if a.match:
        metas = [m for m in metas if m.name.startswith(a.match)]
    if not metas:
        print(f"没找到符合条件的 meta.json（目录 {root}）", file=sys.stderr)
        sys.exit(1)

    if a.list:
        for mp in metas:
            d = json.loads(mp.read_text(encoding="utf-8"))
            c = d.get("cover_candidates") or {}
            print(f"\n{mp.name[:-len('_meta.json')]}")
            for s in SOURCES:
                print(f"  {s:22} {'有' if c.get(s) else '无'}")
            print(f"  当前 thumbnail 取自: {d.get('_thumbnail_source') or '(未记录)'}")
        return

    if not a.best:
        # 指定来源：仍走老的简单替换
        ok = 0
        for mp in metas:
            stem = mp.name[: -len("_meta.json")]
            d = json.loads(mp.read_text(encoding="utf-8"))
            cands = d.get("cover_candidates") or {}
            if a.source == "auto":
                url = next((cands[s] for s in SOURCES if cands.get(s)), "")
                used = next((s for s in SOURCES if cands.get(s)), "无")
            else:
                url = cands.get(a.source, "")
                used = a.source
            if not url:
                print(f"✗ {stem}  无可用封面（source={used}）", file=sys.stderr)
                continue
            try:
                raw = fetch_bytes(url)
            except Exception as e:
                print(f"✗ {stem}  下载失败: {e}", file=sys.stderr)
                continue
            dest = root / f"{stem}{a.suffix}"
            real, fmt = save_image(raw, dest, dims(raw)[0])
            w, h = dims(raw)[1], dims(raw)[2]
            print(f"✓ {stem}\n    {used} · {w}x{h} · {len(raw)}B · {fmt}", file=sys.stderr)
            d["thumbnail"] = url
            d["_thumbnail_source"] = used
            d["_cover_resolution"] = f"{w}x{h}"
            lf = d.get("local_files") or {}
            if isinstance(lf.get("cover"), dict):
                lf["cover"]["path"] = str(real.resolve())
                lf["cover"]["bytes"] = real.stat().st_size
                lf["cover"]["via"] = used
            d["local_files"] = lf
            mp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            ok += 1
        print(f"\n完成 {ok}/{len(metas)}", file=sys.stderr)
        return

    # --best
    print(f"=== --best 择优（{len(metas)} 条）===", file=sys.stderr)
    res = [upgrade_one(mp, suffix=a.suffix, dry_run=a.dry_run) for mp in metas]
    up = [r for r in res if r.get("upgraded")]
    print(f"\n升级 {len(up)} 条，保持基准 {sum(1 for r in res if r.get('ok') and not r.get('upgraded'))} 条，"
          f"失败 {sum(1 for r in res if not r.get('ok'))} 条", file=sys.stderr)
    print(json.dumps({"upgraded": [r["stem"] for r in up],
                      "results": res}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
