#!/usr/bin/env python3
"""
fetch_douyin.py — 抖音分享链接 → 视频/图文元数据 + 无水印直链（三级兜底）

三级解析路径，逐级降级：
  1) direct API   用 cookie 直接打 web `aweme/detail`（最快；但抖音现已强制
                  a_bogus/msToken 签名，裸请求通常 403，属"能用就用"）
  2) yt-dlp       命令行解析（部分环境可用；报 "Fresh cookies are needed" 时
                  其实是拿不到带签名的 detail JSON，继续降级即可）
  3) 浏览器兜底   Playwright + 本机 Chrome 匿名打开视频页，旁路监听
                  `aweme/v1/web/aweme/detail` 响应（**刻意不带 cookie**——
                  实测带 cookie 反而被判会话劫持弹验证码）。最稳的一级。

用法：
    python fetch_douyin.py "<分享链接|https://www.douyin.com/video/<id>>"
    python fetch_douyin.py "<链接>" --path browser     # 强制走浏览器兜底
    python fetch_douyin.py "<链接>" --pretty           # 缩进输出便于人看

输出（stdout，JSON）：
    { video_id, title, raw_title, author, author_uid, author_douyin_id,
      author_fans, description, publish_time, duration, duration_s,
      video_url, audio_url, thumbnail, is_note, images[], stats{}, source_url,
      _fetch_path }
失败时输出 {"error": "..."} 并 exit 1。
"""
import sys
import json
import re
import os
import subprocess
import tempfile
import shutil
from datetime import datetime
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import config


# ---------------------------------------------------------------- cookie 读写
def _cookie_path():
    for p in config.COOKIE_PATHS:
        if p.exists():
            return p
    return config.COOKIE_PATHS[0]


def _seed_for_site():
    """逐行解析 Netscape cookie，保留 domain，让 jar 完整。"""
    p = _cookie_path()
    if not p.exists():
        return []
    seed = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 7 and parts[5]:
            seed.append({"domain": parts[0], "path": parts[2] or "/",
                         "secure": parts[3] == "TRUE",
                         "name": parts[5], "value": parts[6]})
    return seed


def _session():
    s = requests.Session()
    for c in _seed_for_site():
        s.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
    s.headers.update({
        "User-Agent": config.USER_AGENT,
        "Referer": "https://www.douyin.com/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    return s


def persist_cookies(s: requests.Session):
    """把 session 里新拿到的短期 cookie 合并写回文件（自动续命）。"""
    path = _cookie_path()
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    known = {}
    for line in lines:
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 7 and parts[5]:
            known.setdefault((parts[0], parts[5]), line)
    for c in s.cookies:
        if not c.name:
            continue
        domain = c.domain or ".douyin.com"
        if not domain.startswith("."):
            domain = "." + domain
        expires = int(c.expires) if c.expires else 2147483647
        secure = "TRUE" if c.secure else "FALSE"
        known[(domain, c.name)] = (
            f"{domain}\tTRUE\t/\t{secure}\t{expires}\t{c.name}\t{c.value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(["# Netscape HTTP Cookie File",
                               "# 由 fetch_douyin.persist_cookies 自动更新。"]
                              + list(known.values())) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------------ 路径 1：direct API
def _resolve_video_id(s: requests.Session, share_url: str) -> str:
    r = s.get(share_url, allow_redirects=True, timeout=15)
    m = re.search(r"/(?:video|note)/(\d+)", r.url)
    return m.group(1) if m else ""


def _fetch_by_api(s: requests.Session, aweme_id: str) -> dict:
    r = s.get("https://www.douyin.com/aweme/v1/web/aweme/detail/",
              params={"device_platform": "webapp", "aweme_id": aweme_id, "aid": "6383"},
              timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"API 返回 {r.status_code}")
    d = (r.json() or {}).get("aweme_detail")
    if not d:
        raise RuntimeError("API 无 aweme_detail（多半是缺签名）")
    return _normalize_aweme(d)


# -------------------------------------------------------------- 路径 2：yt-dlp
def _fetch_by_ytdlp(url: str) -> dict:
    tmp = Path(tempfile.mkdtemp())
    try:
        cmd = ["yt-dlp", "--dump-json", "--no-download", "--no-warnings",
               "-o", str(tmp / "%(id)s.%(ext)s")]
        ck = _cookie_path()
        if ck.exists():
            cmd += ["--cookies", str(ck)]
        cmd.append(url)
        out = subprocess.check_output(cmd, stderr=subprocess.PIPE,
                                      text=True, timeout=180)
        info = json.loads(out.strip().splitlines()[-1])
        video_url = info.get("url", "")
        if not video_url:
            for f in info.get("formats", []):
                if f.get("vcodec") != "none":
                    video_url = f.get("url", "")
                    break
        audio_url = ""
        for f in info.get("requested_formats", []):
            if f.get("vcodec") == "none" and f.get("acodec") != "none":
                audio_url = f.get("url", "")
                break
        return {
            "video_id": str(info.get("id") or info.get("display_id") or ""),
            "title": info.get("title", ""),
            "raw_title": info.get("description", "") or info.get("title", ""),
            "author": info.get("uploader", ""),
            "description": info.get("description", ""),
            "publish_time": _fmt_date(info.get("upload_date", "")),
            "duration": int((info.get("duration") or 0) * 1000),
            "duration_s": info.get("duration") or 0,
            "video_url": video_url,
            "audio_url": audio_url,
            "thumbnail": info.get("thumbnail", ""),
            "is_note": False,
            "images": [],
            "source_url": info.get("webpage_url", url),
            "_fetch_path": "yt-dlp",
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------- 路径 3：浏览器兜底
def _fetch_by_browser(url: str) -> dict:
    node = config.find_node()
    if not node:
        raise RuntimeError("未找到 node，无法走浏览器兜底")
    helper = Path(__file__).parent / "fetch_via_browser.js"
    if not helper.exists():
        raise RuntimeError("缺少 fetch_via_browser.js")
    env = dict(os.environ)
    npath = config.node_module_path()
    if npath:
        env["NODE_PATH"] = npath
    env.setdefault("DOUYIN_PW_TIMEOUT", str(config.BROWSER_TIMEOUT_MS))
    out = subprocess.check_output([node, str(helper), url], stderr=subprocess.PIPE,
                                  text=True, timeout=240, env=env)
    info = json.loads(out.strip().splitlines()[-1])
    if not info.get("video_id"):
        raise RuntimeError("浏览器兜底未取到 video_id")
    if "duration_s" not in info:
        dur = info.get("duration") or 0
        info["duration_s"] = round(dur / 1000, 2) if dur else 0
    info["_fetch_path"] = "browser"
    return info


# ------------------------------------------------------------------- 归一化
def _fmt_date(s: str) -> str:
    """'20260912' → '2026-09-12'；其它原样返回。"""
    if s and re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s or ""


def _first_url(d) -> str:
    return ((d or {}).get("url_list") or [""])[0]


def _normalize_aweme(d: dict) -> dict:
    """把抖音 aweme_detail 摊平成稳定契约（下游技能唯一依赖的字段集）。"""
    v = d.get("video") or {}
    a = d.get("author") or {}
    images = [u for u in (_first_url(im) for im in (d.get("images") or [])) if u]

    video_url = ""
    for key in ("play_addr", "play_addr_h264"):
        u = _first_url(v.get(key))
        if u:
            video_url = u.replace("playwm", "play")
            break

    audio_url = ""
    for key in ("play_url", "play_url_h264"):
        u = _first_url((d.get("music") or {}).get(key))
        if u:
            audio_url = u
            break

    ct = d.get("create_time") or 0
    desc = d.get("desc") or ""
    dur_ms = d.get("duration") or 0
    st = d.get("statistics") or {}
    # 标题 = 第一个 #话题 之前的正文。若正文为空（整条 desc 就是个话题词，
    # 例如 desc="#乡村自信美"），则退到"第一个非空分段"，而不是整个 desc——
    # 否则 title 会带着 '#' 前缀，落到文件名上很难看。
    _parts = [p.strip() for p in desc.split("#") if p.strip()]
    return {
        "video_id": str(d.get("aweme_id") or ""),
        "title": _parts[0] if _parts else desc.strip(),
        "raw_title": desc,
        "author": a.get("nickname") or "",
        "author_uid": str(a.get("uid") or ""),
        "author_douyin_id": str(a.get("unique_id") or a.get("short_id") or ""),
        "author_fans": a.get("follower_count"),
        "description": desc,
        "publish_time": datetime.fromtimestamp(ct).strftime("%Y-%m-%d") if ct else "",
        "duration": dur_ms,
        "duration_s": round(dur_ms / 1000, 2) if dur_ms else 0,
        # 图文笔记：play_addr 里是背景乐 mp3，置空避免被当视频下载
        "video_url": "" if images else video_url,
        "audio_url": audio_url,
        # 封面优先级：cover_original_scale（发布者上传的封面原图，**就是作者主页/信息流
        # 网格上显示的那张**，通常 3:4）> cover（裁剪版）> origin_cover（视频首帧，
        # 没有标题字）> dynamic_cover（动态封面）。
        # 历史 bug：早先只用 origin_cover，下到的是首帧而不是作者设置的封面。
        "thumbnail": (_first_url(v.get("cover_original_scale")) or _first_url(v.get("cover"))
                      or _first_url(v.get("origin_cover")) or _first_url(v.get("dynamic_cover"))),
        "cover_candidates": {
            "cover_original_scale": _first_url(v.get("cover_original_scale")),
            "cover": _first_url(v.get("cover")),
            "origin_cover": _first_url(v.get("origin_cover")),
            "dynamic_cover": _first_url(v.get("dynamic_cover")),
            "gaussian_cover": _first_url(v.get("gaussian_cover")),
        },
        "is_note": bool(images),
        "images": images,
        "stats": {
            "digg_count": st.get("digg_count"),
            "comment_count": st.get("comment_count"),
            "share_count": st.get("share_count"),
            "collect_count": st.get("collect_count"),
        },
        "source_url": "",
    }


# ---------------------------------------------------------------- 主入口
def parse(url: str, force_path: str = "") -> dict:
    """解析分享链接。force_path ∈ {'', 'api', 'ytdlp', 'browser'}。"""
    s = _session() if force_path in ("", "api") else None
    errors = []

    if force_path in ("", "api") and s is not None:
        try:
            aweme_id = _resolve_video_id(s, url)
            if not aweme_id:
                raise RuntimeError("未能从短链解析出 aweme_id")
            info = _fetch_by_api(s, aweme_id)
            info["source_url"] = ("https://www.douyin.com/note/" if info["is_note"]
                                  else "https://www.douyin.com/video/") + aweme_id
            info["_fetch_path"] = "api"
            try:
                persist_cookies(s)
            except Exception:
                pass
            if info.get("video_url") or info.get("is_note"):
                return info
            errors.append("api: 无直链")
        except Exception as e:
            errors.append(f"api: {e}")
    elif force_path == "api":
        errors = ["api: 已跳过（未请求）"]

    if force_path in ("", "ytdlp"):
        try:
            info = _fetch_by_ytdlp(url)
            if not info.get("video_url"):
                raise RuntimeError("yt-dlp 未返回可下载直链")
            return info
        except Exception as e:
            errors.append(f"yt-dlp: {e}")

    if force_path in ("", "browser"):
        try:
            return _fetch_by_browser(url)
        except Exception as e:
            errors.append(f"browser: {e}")

    return {"error": "解析失败 · " + " | ".join(errors)}


def main():
    argv = [a for a in sys.argv[1:]]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        sys.exit(1)
    url = argv[0]
    force_path = ""
    if "--path" in argv:
        i = argv.index("--path")
        if i + 1 < len(argv):
            force_path = argv[i + 1].strip().lower()
    pretty = "--pretty" in argv

    result = parse(url, force_path)
    print(json.dumps(result, ensure_ascii=False, indent=2 if pretty else None))
    if "error" in result:
        sys.exit(1)


if __name__ == "__main__":
    main()
