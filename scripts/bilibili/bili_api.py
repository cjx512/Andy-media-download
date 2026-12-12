"""B 站接口层：输入解析 → 视频信息 → 播放地址 → 弹幕 / 字幕。

只依赖标准库（urllib / json / hashlib），所以任何 python3 都能跑。

实测结论（2026-09-27，影响实现方式的几条）：
- ``x/web-interface/view`` 免签名直连可用，未登录也返回完整标题/UP主/多 P 列表。
- ``x/player/playurl``（旧接口）与 ``x/player/wbi/playurl``（WBI 签名）都可用，
  优先走 wbi，失败自动退回旧接口。
- **未登录时画质硬上限是 480P**（请求 qn=127 / 120 / 80 都只返回 id ∈ {16,32}）。
  想要 1080P+ / 4K 必须给 SESSDATA，见 config.COOKIE。
- dash 流下载必须带 ``Referer: https://www.bilibili.com/``，否则 CDN 403。
- 弹幕接口返回 **protobuf**，不是历史文档里的 XML，需要自己解（见 parse_danmaku）。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

import config

# ---------------------------------------------------------------------------
# HTTP 原语
# ---------------------------------------------------------------------------

_BUVID = {"value": "", "tried": False}
_WBI = {"key": "", "ts": 0}
_MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]


def _decode(resp_bytes: bytes, encoding: str) -> bytes:
    if encoding == "gzip":
        try:
            return gzip.decompress(resp_bytes)
        except Exception:
            return resp_bytes
    if encoding == "deflate":
        try:
            return zlib.decompress(resp_bytes, -zlib.MAX_WBITS)
        except Exception:
            return resp_bytes
    return resp_bytes


def build_headers(extra: dict | None = None, referer: str | None = None) -> dict:
    h = {
        "User-Agent": config.UA,
        "Referer": referer or config.REFERER,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Origin": "https://www.bilibili.com",
        "Connection": "keep-alive",
    }
    cookie = cookie_header()
    if cookie:
        h["Cookie"] = cookie
    if extra:
        h.update(extra)
    return h


def http_get(url: str, extra: dict | None = None, referer: str | None = None,
             timeout: int | None = None, retry: int | None = None) -> bytes:
    """GET 并返回原始字节，自动解压 + 重试。"""
    last = None
    for attempt in range(int(retry or config.RETRY)):
        try:
            req = urllib.request.Request(
                url, headers=build_headers(extra, referer), method="GET"
            )
            with urllib.request.urlopen(req, timeout=timeout or config.TIMEOUT) as r:
                return _decode(r.read(), r.headers.get("Content-Encoding", ""))
        except Exception as e:  # noqa: BLE001
            last = e
            if isinstance(e, urllib.error.HTTPError) and e.code in (403, 404, 412):
                break
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"GET 失败 {url}: {last}")


def http_json(url: str, **kw) -> dict:
    raw = http_get(url, **kw)
    try:
        return json.loads(raw.decode("utf-8", "ignore"))
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"响应不是 JSON: {url} ({e})")


def http_json_ok(url: str, **kw) -> dict:
    """B 站接口统一返回 code 字段；非 0 直接抛错，消息带上 code 便于排障。"""
    j = http_json(url, **kw)
    if j.get("code") != 0:
        raise RuntimeError(
            f"接口返回 code={j.get('code')} ({j.get('message')}) — {url}"
        )
    return j


def http_download(url: str, dest: Path, referer: str | None = None,
                  timeout: int | None = None, max_mb: float = 0,
                  label: str = "") -> dict:
    """流式下载到 dest。返回 {path, bytes, status}。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    headers = build_headers(referer=referer)
    req = urllib.request.Request(url, headers=headers, method="GET")
    tmp = dest.with_suffix(dest.suffix + ".part")
    written = 0
    limit = int(max_mb * 1024 * 1024) if max_mb else 0
    try:
        with urllib.request.urlopen(req, timeout=timeout or config.TIMEOUT) as r:
            ctype = r.headers.get("Content-Type", "")
            if "text/html" in ctype and "bilibili" not in url:
                raise RuntimeError(f"疑似拿到 HTML 页面而非媒体：{ctype}")
            mode = "ab" if (tmp.exists() and r.status == 206) else "wb"
            with open(tmp, mode) as f:
                while True:
                    chunk = r.read(config.CHUNK)
                    if not chunk:
                        break
                    written += len(chunk)
                    if limit and written > limit:
                        raise RuntimeError(
                            f"超出单文件体积上限 {max_mb}MB（{label or dest.name}）"
                        )
                    f.write(chunk)
        tmp.replace(dest)
        return {"path": str(dest), "bytes": dest.stat().st_size}
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass
        raise


# ---------------------------------------------------------------------------
# Cookie / buvid / WBI
# ---------------------------------------------------------------------------

def cookie_header() -> str:
    """用户 cookie + 自动补的 buvid3（缺 buvid3 时 B 站容易 412）。"""
    base = (config.COOKIE or "").strip()
    if "buvid3" in base.lower():
        return base
    b3 = _buvid3()
    if not b3:
        return base
    return (base + ("; " if base else "") + f"buvid3={b3}")


def _runtime_dir() -> Path:
    for base in (Path.home() / ".cache" / "andy-bili-download", config.SKILL_DIR / ".runtime"):
        try:
            base.mkdir(parents=True, exist_ok=True)
            return base
        except Exception:
            continue
    return config.SKILL_DIR


def _buvid3() -> str:
    if _BUVID["value"]:
        return _BUVID["value"]
    if _BUVID["tried"]:
        return ""
    _BUVID["tried"] = True
    cache = _runtime_dir() / "buvid.json"
    try:
        if cache.exists():
            data = json.loads(cache.read_text())
            if data.get("buvid3"):
                _BUVID["value"] = data["buvid3"]
                return _BUVID["value"]
    except Exception:
        pass
    try:
        j = http_json("https://api.bilibili.com/x/frontend/finger/spi")
        b3 = (j.get("data") or {}).get("b_3") or ""
        if b3:
            _BUVID["value"] = b3
            try:
                cache.write_text(json.dumps({"buvid3": b3, "ts": int(time.time())}))
            except Exception:
                pass
    except Exception:
        pass
    return _BUVID["value"]


def wbi_key() -> str:
    """nav 接口拿 img_key/sub_key，按官方混淆表重排取前 32 位。缓存 1 小时。"""
    if _WBI["key"] and time.time() - _WBI["ts"] < 3600:
        return _WBI["key"]
    nav = http_json("https://api.bilibili.com/x/web-interface/nav")
    w = (nav.get("data") or {}).get("wbi_img") or {}
    img = (w.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
    sub = (w.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
    if not (img and sub):
        raise RuntimeError("nav 未返回 wbi_img，无法签名")
    raw = img + sub
    _WBI["key"] = "".join(raw[i] for i in _MIXIN_TAB)[:32]
    _WBI["ts"] = time.time()
    return _WBI["key"]


def wbi_sign(params: dict) -> str:
    """返回可直接拼在 URL 后的 query（含 w_rid / wts）。"""
    p = dict(params)
    p["wts"] = int(time.time())
    clean = [(k, "".join(c for c in str(v) if c not in "!'()*")) for k, v in p.items()]
    q = urllib.parse.urlencode(sorted(clean))
    return q + "&w_rid=" + hashlib.md5((q + wbi_key()).encode()).hexdigest()


# ---------------------------------------------------------------------------
# 输入解析：把用户给的任何形式规整成 {bvid, aid, page}
# ---------------------------------------------------------------------------

BVID_RE = re.compile(r"(BV[0-9A-Za-z]{10})", re.I)
AVID_RE = re.compile(r"(?:av|aid[=/:])(\d{1,15})", re.I)
PAGE_RE = re.compile(r"[?&]p=(\d{1,4})", re.I)
URL_RE = re.compile(r"https?://[^\s，,、）)\"'<>]+", re.I)


def extract_url(text: str) -> str:
    """从分享文案里捞出第一条 URL（用户输入常是「标题 https://b23.tv/xx 」）。"""
    m = URL_RE.search(text or "")
    return m.group(0).rstrip("/") if m else (text or "").strip()


def resolve_redirect(url: str) -> str:
    """跟随 b23.tv 等短链，返回最终 URL（不下载 content）。"""
    try:
        req = urllib.request.Request(url, headers=build_headers(), method="GET")
        with urllib.request.urlopen(req, timeout=config.TIMEOUT) as r:
            return r.geturl()
    except Exception:
        return url


def parse_input(text: str) -> dict:
    """支持：视频页 URL / av 号 / BV 号 / b23.tv 短链 / 分享文案 / ?p=N。"""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("空输入")

    url = extract_url(raw)
    page = 1
    m = PAGE_RE.search(url)
    if m:
        page = int(m.group(1))
    if not m:
        # 也认 "P2" / "第2集" 这类人肉标注
        m2 = re.search(r"[Pp]\s*(\d{1,3})(?![0-9a-zA-Z])", raw)
        if m2:
            page = int(m2.group(1))

    if "b23.tv" in url or "bili2233.cn" in url or ("bilibili.com" in url and "/video/" not in url):
        url = resolve_redirect(url)
        m = PAGE_RE.search(url)
        if m:
            page = int(m.group(1))

    bvid = aid = None
    mb = BVID_RE.search(url) or BVID_RE.search(raw)
    if mb:
        bvid = mb.group(1)
        if bvid.startswith("bv"):  # 小写 bv1xx 也认
            bvid = "BV" + bvid[2:]
    ma = AVID_RE.search(url) or AVID_RE.search(raw)
    if ma:
        aid = int(ma.group(1))
    if not bvid and not aid:
        raise ValueError(f"无法从输入中识别 BV 号 / av 号：{raw[:80]}")
    return {"bvid": bvid, "aid": aid, "page": max(1, page), "source": url or raw}


# ---------------------------------------------------------------------------
# 视频信息
# ---------------------------------------------------------------------------

def view(bvid: str | None = None, aid: int | None = None) -> dict:
    """x/web-interface/view —— 免签名，未登录也可用。"""
    q = f"bvid={bvid}" if bvid else f"aid={aid}"
    return http_json_ok(f"https://api.bilibili.com/x/web-interface/view?{q}")["data"]


def player_v2(bvid: str, cid: int) -> dict:
    """字幕信息在这里；失败不影响主流程。"""
    try:
        return http_json_ok(
            f"https://api.bilibili.com/x/player/v2?bvid={bvid}&cid={cid}"
        ).get("data") or {}
    except Exception:
        return {}


def _ts_date(ts: int) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else ""


def normalize(v: dict, page: int = 1) -> dict:
    """把 view 的原始 data 压成下游只认的 meta 契约。"""
    pages = v.get("pages") or []
    owner = v.get("owner") or {}
    stat = v.get("stat") or {}
    sub = pages[page - 1] if 0 < page <= len(pages) else {}
    cid = sub.get("cid") or v.get("cid")
    desc = v.get("desc") or ""
    page_title = sub.get("part") or ""
    return {
        "bvid": v.get("bvid"),
        "aid": v.get("aid"),
        "cid": cid,
        "page": page,
        "pages_total": len(pages) or 1,
        "page_title": page_title,
        "title": v.get("title") or "",
        "raw_title": desc,
        "author": owner.get("name") or "",
        "author_mid": owner.get("mid"),
        "author_face": owner.get("face") or "",
        "publish_time": _ts_date(v.get("pubdate")),
        "pubdate": v.get("pubdate"),
        "duration_s": sub.get("duration") or v.get("duration") or 0,
        "thumbnail": v.get("pic") or "",
        "category": (v.get("tname_v2") or v.get("tname") or ""),
        "tags": [t.get("tag_name") for t in (v.get("tags") or [])][:20],
        "stats": {
            "view": stat.get("view"),
            "danmaku": stat.get("danmaku"),
            "like": stat.get("like"),
            "coin": stat.get("coin"),
            "favorite": stat.get("favorite"),
            "share": stat.get("share"),
            "reply": stat.get("reply"),
        },
        "source_url": f"https://www.bilibili.com/video/{v.get('bvid')}"
                      + (f"?p={page}" if (len(pages) or 1) > 1 else ""),
        "all_pages": [
            {"page": p.get("page"), "cid": p.get("cid"), "title": p.get("part"),
             "duration": p.get("duration")}
            for p in pages
        ],
    }


# ---------------------------------------------------------------------------
# 播放地址
# ---------------------------------------------------------------------------

def _norm_stream(d: dict) -> dict:
    """把 playurl 的 data 压成统一结构。"""
    out = {
        "mode": "dash" if d.get("dash") else ("durl" if d.get("durl") else ""),
        "quality": d.get("quality"),
        "format": d.get("format"),
        "timelength": d.get("timelength"),
        "accept_quality": d.get("accept_quality") or [],
        "accept_description": d.get("accept_description") or [],
        "video": [],
        "audio": [],
        "durl": [],
    }
    dash = d.get("dash") or {}
    for x in dash.get("video") or []:
        out["video"].append({
            "id": x.get("id"),
            "codecs": x.get("codecs") or "",
            "width": x.get("width"),
            "height": x.get("height"),
            "bandwidth": x.get("bandwidth") or 0,
            "frame_rate": x.get("frame_rate") or "",
            "base_url": x.get("baseUrl") or x.get("base_url") or "",
            "backup": [u for u in (x.get("backupUrl") or x.get("backup_url") or []) if u],
        })
    for x in dash.get("audio") or []:
        out["audio"].append({
            "id": x.get("id"),
            "codecs": x.get("codecs") or "",
            "bandwidth": x.get("bandwidth") or 0,
            "base_url": x.get("baseUrl") or x.get("base_url") or "",
            "backup": [u for u in (x.get("backupUrl") or x.get("backup_url") or []) if u],
        })
    for x in d.get("durl") or []:
        out["durl"].append({
            "url": x.get("url") or "",
            "size": x.get("size") or 0,
            "length": x.get("length") or 0,
            "backup": [u for u in (x.get("backup_url") or []) if u],
        })
    return out


def playurl(bvid: str, cid: int, quality: str = "best", try_wbi: bool = True) -> dict:
    """拿播放地址。优先 WBI 接口 → 旧接口 → 降 fnval。

    注意：B 站按登录态决定**实际返回哪些流**，请求 qn 只是上限。
    未登录请求 4K 也只会拿到 ≤480P，所以这里一律请求最高档，再在 media 里按
    实际列表挑，而不是靠 qn 精确命中。
    """
    want = config.QUALITY_IDS.get(quality, 0) or 127
    base = {"cid": cid, "qn": want, "fourk": 1, "platform": "pc", "otype": "json"}
    if bvid:
        base["bvid"] = bvid
    attempts = []
    if try_wbi:
        attempts.append(("wbi", "https://api.bilibili.com/x/player/wbi/playurl", 4048))
    attempts += [
        ("plain", "https://api.bilibili.com/x/player/playurl", 4048),
        ("plain16", "https://api.bilibili.com/x/player/playurl", 16),
        ("durl", "https://api.bilibili.com/x/player/playurl", 1),
    ]
    last_err = None
    for name, endpoint, fnval in attempts:
        try:
            params = dict(base, fnval=fnval)
            if name == "wbi":
                url = endpoint + "?" + wbi_sign(params)
            else:
                url = endpoint + "?" + urllib.parse.urlencode(params)
            j = http_json(url)
            if j.get("code") != 0:
                last_err = RuntimeError(f"{name}: code={j.get('code')} {j.get('message')}")
                continue
            s = _norm_stream(j.get("data") or {})
            if s["mode"]:
                s["_endpoint"] = name
                return s
            last_err = RuntimeError(f"{name}: 返回空流列表")
        except Exception as e:  # noqa: BLE001
            last_err = e
            continue
    raise RuntimeError(f"全部播放地址接口失败：{last_err}")


def pick_stream(streams: dict, quality: str = "best", codec: str = "auto") -> dict:
    """从实际可用列表里挑一条视频流 + 一条音频流。

    - ``best``：取实际可选里的最高画质 id
    - 指定画质：取 **不超过** 目标 id 的最高档（拿不到 1080P 就退到 720P，而不是报错）
    - codec：按 config.CODEC_PRIORITY 挑同画质下优先级最高的编码
    """
    vids = streams.get("video") or []
    if not vids:
        return {}
    ids = sorted({v["id"] for v in vids})
    if quality == "best" or quality not in config.QUALITY_IDS:
        target = ids[-1]
    else:
        want = config.QUALITY_IDS[quality]
        below = [i for i in ids if i <= want]
        target = max(below) if below else ids[0]
    cand = [v for v in vids if v["id"] == target]
    if codec and codec != "auto":
        cand = [v for v in cand if v["codecs"].startswith(codec)] or cand
    else:
        for pref in config.CODEC_PRIORITY:
            hit = [v for v in cand if v["codecs"].lower().startswith(pref.lower())]
            if hit:
                cand = hit
                break
    video = max(cand, key=lambda v: v.get("bandwidth") or 0)
    auds = streams.get("audio") or []
    audio = max(auds, key=lambda a: a.get("bandwidth") or 0) if auds else None
    return {"video": video, "audio": audio,
            "quality_id": target,
            "quality_name": config.ID_QUALITY.get(target, str(target))}


# ---------------------------------------------------------------------------
# 弹幕（protobuf）
# ---------------------------------------------------------------------------

def _read_varint(buf: bytes, i: int):
    res = 0
    shift = 0
    while True:
        b = buf[i]
        i += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, i
        shift += 7


def _parse_elem(buf: bytes) -> dict:
    """单条 DanmakuElem。字段号见 bili 弹幕 proto：
    1 id / 2 progress(ms) / 3 mode / 4 fontsize / 5 color / 6 midHash /
    7 content / 8 ctime / 9 weight / 11 pool / 12 idStr
    """
    out = {}
    i, n = 0, len(buf)
    while i < n:
        key, i = _read_varint(buf, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _read_varint(buf, i)
        elif wt == 2:
            ln, i = _read_varint(buf, i)
            v = buf[i:i + ln]
            i += ln
        elif wt == 5:
            v, i = buf[i:i + 4], i + 4
        elif wt == 1:
            v, i = buf[i:i + 8], i + 8
        else:
            break
        if f == 7 and isinstance(v, bytes):
            out["content"] = v.decode("utf-8", "ignore")
        elif f == 2:
            out["progress"] = v
        elif f == 3:
            out["mode"] = v
        elif f == 4:
            out["fontsize"] = v
        elif f == 5:
            out["color"] = v
        elif f == 6 and isinstance(v, bytes):
            out["midhash"] = v.decode("utf-8", "ignore")
        elif f == 8:
            out["ctime"] = v
        elif f == 11:
            out["pool"] = v
        elif f == 12 and isinstance(v, bytes):
            out["idstr"] = v.decode("utf-8", "ignore")
        elif f == 1:
            out["id"] = v
    return out


def parse_danmaku(buf: bytes) -> list:
    """解 seg.so 的二进制：顶层是 repeated DanmakuElem(field=1, wire=2)。"""
    items = []
    i, n = 0, len(buf)
    while i < n:
        try:
            key, i = _read_varint(buf, i)
        except IndexError:
            break
        f, wt = key >> 3, key & 7
        if wt == 2:
            ln, i = _read_varint(buf, i)
            sub = buf[i:i + ln]
            i += ln
            if f == 1:
                e = _parse_elem(sub)
                if e.get("content"):
                    items.append(e)
        elif wt == 0:
            _, i = _read_varint(buf, i)
        elif wt == 5:
            i += 4
        elif wt == 1:
            i += 8
        else:
            break
    return items


def fetch_danmaku(cid: int, max_segments: int = 32) -> list:
    """弹幕每 6 分钟一段，逐段拉取直到空。"""
    out = []
    for seg in range(1, max_segments + 1):
        url = (f"https://api.bilibili.com/x/v2/dm/web/seg.so"
               f"?type=1&oid={cid}&segment_index={seg}")
        try:
            raw = http_get(url)
        except Exception:
            break
        if len(raw) < 24:
            break
        got = parse_danmaku(raw)
        if not got:
            break
        out.extend(got)
    out.sort(key=lambda d: d.get("progress") or 0)
    return out


def danmaku_xml(items: list, cid: int, source_url: str = "") -> str:
    """标准 bilibili 弹幕 XML，剪映/播放器/danmaku2ass 都能吃。"""
    esc = lambda s: (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))  # noqa: E731
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<i>",
             "<chatserver>chat.bilibili.com</chatserver>",
             f"<chatid>{cid}</chatid>",
             f"<source>{esc(source_url)}</source>"]
    for d in items:
        t = (d.get("progress") or 0) / 1000.0
        p = ",".join([
            f"{t:.3f}", str(d.get("mode", 1)), str(d.get("fontsize", 25)),
            str(d.get("color", 16777215)), str(d.get("ctime", 0)),
            str(d.get("pool", 0)), d.get("midhash", ""), d.get("idstr", ""),
        ])
        lines.append(f'<d p="{p}">{esc(d.get("content") or "")}</d>')
    lines.append("</i>")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 字幕
# ---------------------------------------------------------------------------

def subtitle_tracks(bvid: str, cid: int) -> list:
    subs = (player_v2(bvid, cid).get("subtitle") or {}).get("subtitles") or []
    out = []
    for s in subs:
        u = s.get("subtitle_url") or ""
        if u.startswith("//"):
            u = "https:" + u
        out.append({"lan": s.get("lan") or "", "lan_doc": s.get("lan_doc") or "",
                    "url": u})
    return out


def subtitle_to_srt(body: list) -> str:
    def fmt(sec: float) -> str:
        ms = int(round(sec * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    lines = []
    for i, b in enumerate(body, 1):
        lines += [str(i), f"{fmt(float(b.get('from') or 0))} --> {fmt(float(b.get('to') or 0))}",
                  (b.get("content") or "").strip(), ""]
    return "\n".join(lines)
