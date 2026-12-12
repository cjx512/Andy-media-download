#!/usr/bin/env python3
"""transcript.py — 给抖音素材生成「口播稿」（逐字稿 + 连贯稿）。

下载流程里自动跑（默认开），也能事后单跑补。

## 为什么放在下载技能里

以前转写归下游技能（video-reader），结果每条素材下完还要单独再跑一遍 —— 而 MP3
是下载时顺手就有的。**下载 = 素材进库的那一步**，口播稿应该在那一步就一起落，
否则素材库里永远会有「只有画面没有文案」的半成品。

## 音源选择：只喂 `<名称>.mp3`，绝不从 mp4 抽

抖音 `audio_url` 直链是 129–192k，视频内嵌音轨只有 51.8k。同一句话，低码率音源
连 ASR 都听错（07 号「又不是穷公司」被听成「全公司」，换高码率音源即转对）。

## ASR：Groq whisper-large-v3（免费、带逐段时间戳）

用标准库 urllib 直发 multipart，**零第三方依赖**。

⚠️ **Cloudflare 会按 UA 拦 Groq**：匿名 UA（`Python-urllib/3.x`）会被打成
   `HTTP 403 "error code: 1010"`，看起来像鉴权失败，其实是 UA 被拒。
   所以必须带浏览器 UA（本文件 `_BROWSER_UA`）。

### 为什么默认带一个「简体」初始提示词（2026-09-30 实测）

whisper 的 `prompt` 会把词表/语体塞进解码器先验。同一条素材的三种输入：

| prompt | 结果 |
|---|---|
| 不传 | 繁体（`做了個夢`）、无标点、7 段；「闹钟」误为「脑中」 |
| `以下是简体中文的口播内容。` | **简体 + 自动加标点**、「闹钟」转对；同音难词不受影响（07 号「穷公司」仍正确） |

⇒ 默认带上它，产出可直接读的简体 punctuation 文本。
需要「独立信源」做跨校验时用 `--no-asr-prompt`（或 `DOUYIN_ASR_PROMPT=`）跑一份基线。

## 用法

    python transcript.py <素材目录>                  # 目录下所有 *.mp4 → 生成口播稿
    python transcript.py <素材目录> --match 07       # 只处理文件名含该串的条目
    python transcript.py <素材目录> --dry-run        # 只显示将做什么
    python transcript.py <素材目录> --force          # 覆盖已存在的口播稿
    python transcript.py <素材目录> --no-asr-prompt  # 不加初始提示词（基线/对照）
    python transcript.py <素材目录> --asr-prompt "人名 公司名"   # 自定义词汇表
    python transcript.py <素材目录> --json           # stdout 只打 JSON

单视频模式：`python transcript.py <名称>.mp4`

stdout：JSON 汇总（ok / skipped / failed / results）。返回码 0=全成功 / 2=有失败。
"""
import argparse
import difflib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402

VERBATIM_SUFFIX = "_逐字稿.txt"
CONTINUOUS_SUFFIX = "_连贯稿.txt"

_BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
               "AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/131.0.0.0 Safari/537.36")

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF"
    "\U00002B00-\U00002BFF\U0000FE00-\U0000FE0F\U0000200D]+")


# ------------------------------------------------------------------ Groq ASR
def _multipart(fields: dict, file_path: Path) -> tuple:
    boundary = "----tr" + uuid.uuid4().hex
    body = b""
    for k, v in fields.items():
        body += (f"--{boundary}\r\n"
                 f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n').encode()
    body += (f"--{boundary}\r\n"
             f'Content-Disposition: form-data; name="file"; '
             f'filename="{file_path.name}"\r\n'
             f"Content-Type: application/octet-stream\r\n\r\n").encode()
    body += file_path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def transcribe_groq(audio: Path, prompt: str = "", model: str = "") -> dict:
    """Groq whisper-large-v3 转写。返回 {text, segments, model, seconds, audio_seconds}。

    抛 RuntimeError 时 msg 里带上 HTTP 状态，便于区分「UA 被拦 403」「key 失效 401」「超限 400」
    —— 这三种运维上完全不同的病，不能都报成「转写失败」。
    """
    key = config.ASR_API_KEY
    if not key:
        raise RuntimeError("未配置 ASR key（~/.workbuddy/.secrets.json 的 GROQ_API_KEY）")
    model = model or config.ASR_MODEL
    fields = {"model": model, "response_format": "verbose_json", "language": "zh",
              "timestamp_granularities[]": "segment"}
    if prompt:
        fields["prompt"] = prompt
    body, ctype = _multipart(fields, audio)
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/audio/transcriptions", data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": ctype,
                 "User-Agent": _BROWSER_UA})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            raw, st = r.read().decode("utf-8", "replace"), r.status
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8','replace')[:200]}")
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"{type(e).__name__}: {e}")
    try:
        d = json.loads(raw)
    except Exception:  # noqa: BLE001
        raise RuntimeError(f"返回非 JSON：{raw[:200]}")
    segs = [{"start": round(s.get("start", 0), 2),
             "end": round(s.get("end", 0), 2),
             "text": _EMOJI_RE.sub("", (s.get("text") or "").strip())}
            for s in (d.get("segments") or [])]
    segs = [s for s in segs if s["text"]]
    dur = d.get("duration")
    kept, dropped = sanitize_segments(segs, dur)
    return {"text": clean_text_join([s["text"] for s in kept]),
            "segments": kept, "dropped": dropped,
            "model": model, "seconds": round(time.time() - t0, 1),
            "audio_seconds": dur, "prompt_used": bool(prompt)}


# ------------------------------------------------------------------ 素材装配
def clean(s: str) -> str:
    return _EMOJI_RE.sub("", s or "").strip()


def pick_audio(video: Path, meta: dict) -> tuple:
    """选出要给 ASR 的音源，按优先级：同名直链 mp3 → 现下一个 → 视频抽轨（最差）。

    **为什么不能直接从 mp4 抽**：抖音 `audio_url` 直链是 129–192k，视频内嵌只有 51.8k。
    同一句话低码率会让 ASR 听错（07 号「又不是穷公司」→「全公司」）。
    而批量模式默认 `--what video,cover` **不下 mp3**，所以这里要能自己补一个。
    """
    for suf, label in ((".mp3", "existing-mp3"), (".wav", "existing-wav"),
                       (".m4a", "existing-m4a")):
        cand = video.with_suffix(suf)
        if cand.exists() and cand.stat().st_size > 1024:
            # 已存在的也要回一个登记项（只登记 .mp3 —— wav/m4a 不是本技能的契约产物），
            # 否则「文件在磁盘上、meta 账目里没有」，下游按 local_files 找不到。
            reg = ({"path": str(cand), "bytes": cand.stat().st_size, "via": label,
                    "note": "转写时复用的已存在音轨"} if suf == ".mp3" else None)
            return cand, label, reg
    try:
        from media import Ctx, MP3_ID, fetch_media
        dest = video.with_suffix(".mp3")
        ctx = Ctx(meta=meta or {}, outdir=video.parent, dest=dest,
                  video={"path": str(video)})
        info = fetch_media(MP3_ID, ctx)
        p = Path(info["path"]) if info and info.get("path") else None
        if p and p.exists():
            # 返回 info 是为了让调用方能把它登记进 meta 的 local_files.mp3 ——
            # 否则文件下了、账目却没有，下游技能按 local_files 找不到它（实测踩到）。
            return p, info.get("via", "audio-url"), info
    except Exception:  # noqa: BLE001
        pass
    return extract_audio_tmp(video), "video-transcode", None


_TMP_WAVS = []


def extract_audio_tmp(video: Path) -> Path:
    """无现成音频时，ffmpeg 抽 16k 单声道 wav 到临时目录。

    ⚠️ 这是**兜底**，音质必然低于音频直链。命中说明音频直链也不可用 —— 事后可补：
    `python extract_mp3.py <素材目录>`，再重跑本脚本。

    `media` 在这里**延迟 import**：本脚本常被单独拿来「只补个稿子」，那一刻
    `requests` / `imageio-ffmpeg` 未必装齐 —— 不要让它连锁拖垮顶层 import。
    """
    from media import find_ffmpeg
    ff = find_ffmpeg()
    if not ff:
        raise RuntimeError("找不到 ffmpeg，且没有现成 mp3/wav 可供转写")
    import subprocess
    import tempfile
    out = Path(tempfile.mkdtemp(prefix="tr_")) / "audio.wav"
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(video),
                    "-vn", "-ac", "1", "-ar", "16000", str(out)],
                   check=True, capture_output=True, timeout=600)
    _TMP_WAVS.append(out)
    return out


def write_txt(path: Path, body: str) -> None:
    path.write_text(body if body.endswith("\n") else body + "\n", encoding="utf-8")


def build_files(stem_path: Path, segs: list) -> tuple:
    """落 `<名称>_逐字稿.txt` + `<名称>_连贯稿.txt`。

    逐字稿格式沿用项目既有样例（`[  起-  止] 文本`，6 宽右对齐），别自创格式。
    """
    lines = [f"[{s['start']:6.1f}-{s['end']:6.1f}] {s['text']}" for s in segs]
    continuous = clean_text_join([s["text"] for s in segs])
    # ⚠️ 不能用 with_suffix()：它只认以 `.` 开头的新后缀，`_逐字稿.txt` 会抛 ValueError。
    # 要用 stem 拼 —— 否则会落成 `<名称>.mp4_逐字稿.txt`（实测踩到）。
    base = stem_path.parent / stem_path.stem
    vb, ct = Path(str(base) + VERBATIM_SUFFIX), Path(str(base) + CONTINUOUS_SUFFIX)
    write_txt(vb, "\n".join(lines))
    write_txt(ct, continuous)
    return vb, ct, len(continuous)


def clean_text_join(parts: list) -> str:
    """句间的空格由「去掉独立空白 + 再拼接」决定，避免重复标点后的多余空格。"""
    out = " ".join(p.strip() for p in parts if p and p.strip())
    return re.sub(r"\s{2,}", " ", out).strip()


# ------------------------------------------------------------------ 文案对照
def looks_like_full_caption(meta: dict) -> str:
    """判断作者是不是把整段口播文案贴进了 desc。

    判据刻意保守：**只在「多行」或「明显长（≥20 字）」时认定为全文**。因为作者也可能
    只贴一句短标题 —— 误判会让标题污染正文对照，**宁可漏判，不能误判**。
    """
    raw = clean(meta.get("raw_title") or "") or clean(meta.get("title") or "")
    if not raw:
        return ""
    body = ""
    for part in raw.split("#"):
        part = part.strip()
        if part:
            body = part
            break
    if not body:
        return ""
    if "\n" in body or len(clean_ratio(body)) >= 20:
        return "\n".join(x.strip() for x in body.splitlines() if x.strip())
    return ""


def clean_ratio(s: str) -> str:
    return re.sub(r"[\s#]", "", s)


def compare_with_caption(caption: str, asr_text: str) -> dict:
    """把作者自贴文案与 ASR 结果做字符级对照，**只报告不改写**。"""
    a, b = clean_ratio(caption), clean_ratio(asr_text)
    if not a or not b:
        return {"ratio": 0.0}
    r = difflib.SequenceMatcher(None, a, b).ratio()
    out = {"ratio": round(r, 3)}
    if r < 0.995:
        ops = [f"{tag} {a[i1:i2] or '∅'!s} → {b[j1:j2] or '∅'!s}"
               for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes()
               if tag != "equal"]
        out["opcodes"] = ops[:20]
        out["note"] = ("作者自贴文案与 ASR 不完全一致（相似度 %.1f%%）。"
                       "**应以画面烧录字幕为准**，本对照只作提示。" % (r * 100))
    return out


# ------------------------------------------------------------------ 主流程
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
# prompt 版与基线版的字符相似度低于此值 → 判为「提示词把模型带跑偏了」
_HALLUCINATION_MIN_SIM = 0.30

# whisper-large-v3 在中文音频上的**已知幻觉串**（训练数据里的节目水印/片尾）。
# 实测 2026-09-30：10 号素材尾部凭空多出「请不吝点赞 订阅 转发 打赏支持明镜与点点栏目」，
# 而且落在 **30.0–60.0s**，可音频只有 30.07s —— 时长本身就证明它是假的。
# 两遍 ASR 会**同时**中招，所以相似度闸门拦不住它，只能显式拉黑。
_HALLUCINATION_PHRASES = (
    "请不吝点赞", "明镜与点点", "明镜与点", "打赏支持",
    "字幕由", "字幕志愿者", "字幕提供", "请点赞订阅", "感谢观看",
)


def sanitize_segments(segs: list, audio_seconds) -> tuple:
    """剥掉两类不可能为真的段，返回 (清理后的段, 被丢弃的段)。

    ① **超出音频时长**：`start >= 音频时长` 的段物理上不存在，必为幻觉。
    ② **命中已知幻觉串**：见 `_HALLUCINATION_PHRASES`。

    ⚠️ 必须在**两遍都跑完之后、算相似度之前**做，否则基线带着幻觉串去比，
    相似度反而会偏高（实测 10 号：两遍都带幻觉，相似度 0.909 被判为「正常」）。
    """
    kept, dropped = [], []
    for s in segs:
        txt = s.get("text") or ""
        why = ""
        if audio_seconds and s.get("start", 0) >= float(audio_seconds) + 0.5:
            why = f"超出音频时长（{s.get('start')}s ≥ {audio_seconds}s）"
        else:
            hit = next((p for p in _HALLUCINATION_PHRASES if p in txt), "")
            if hit:
                why = f"命中已知幻觉串「{hit}」"
        (dropped if why else kept).append(
            {**s, "_drop": why} if why else s)
    return kept, dropped


def looks_like_speech(text: str) -> bool:
    """有没有真的人话？判据 = 汉字够多 **且** 去重后还有足够多的不同汉字。

    第二个数很重要：纯笑声素材（`啊哈哈哈哈…`）汉字数量一样很多，但去重后只剩
    「啊/哈/哎/呦」4 个字。**只看字数会把笑声判成人声**（实测踩到）。
    """
    cjk = _CJK_RE.findall(text or "")
    return len(cjk) >= 6 and len(set(cjk)) >= 5


def strip_for_compare(s: str) -> str:
    """抹掉标点/空白再比对：这样「加标点」的那次重写不会拉低相似度（07 号实测两版只差标点）。"""
    return re.sub(r"[^\u4e00-\u9fff]", "", s or "")


def make_one(video: Path, meta: dict, prompt: str = "", use_prompt: bool = True,
             model: str = "", single_pass: bool = False) -> dict:
    """给一条素材生成口播稿，返回 meta 要回写的 `transcript` 块。

    ## 为什么要跑两遍（2026-09-30 实测，别改成一遍）

    whisper 的 `prompt` 是把词表塞进解码器先验 —— 有内容时它是好东西
    （强制**简体**输出 + 自动加标点），但**没有人声时会幻觉出根本不存在的口播**：

    | 素材 | 无 prompt（基线） | 带 prompt |
    |---|---|---|
    | 01 | 繁体无标点，但内容对 | 简体 + 标点 ✅ |
    | 07 | 内容对，「穷公司」正确 | 简体 + 标点，「穷公司」仍正确 ✅ |
    | 02（纯笑声） | `啊哈哈哈哈…` ✅ | ❌ **幻觉出「请不吝点赞 订阅 转发…」** |

    ⇒ 所以：**先跑无 prompt 的基线**（也是最简单的独立信源），确认有人声后
    再补一版带 prompt 的；若两版相似度 < `_HALLUCINATION_MIN_SIM`，判定提示词跑偏，**退回基线**。
    代价是每次 2 次调用（短视频合计 ~10 秒）—— 比起把幻觉写进口播稿，值得。
    """
    audio, via, mp3_info = pick_audio(video, meta or {})
    mb = audio.stat().st_size / 1048576
    if mb > config.ASR_CLOUD_MAX_MB:
        raise RuntimeError(f"{mb:.1f}MB 超过云端上限 {config.ASR_CLOUD_MAX_MB}MB")

    p = (prompt or config.ASR_PROMPT) if use_prompt else ""
    base = transcribe_groq(audio, "", model) if (p and not single_pass) \
        else transcribe_groq(audio, p, model)
    chosen, guard = base, {"passes": 1}

    if p and not single_pass:
        if not looks_like_speech(base["text"]):
            guard = {"passes": 1, "reason": "基线无人声，跳过提示词版（防幻觉）"}
        else:
            alt = transcribe_groq(audio, p, model)
            a, b = strip_for_compare(base["text"]), strip_for_compare(alt["text"])
            sim = round(difflib.SequenceMatcher(None, a, b).ratio(), 3) if a and b else 0.0
            if sim >= _HALLUCINATION_MIN_SIM:
                chosen, guard = alt, {"passes": 2, "similarity": sim, "accepted": "prompt"}
            else:
                chosen, guard = base, {"passes": 2, "similarity": sim,
                                       "accepted": "baseline",
                                       "reason": "提示词版与基线差异过大，疑似幻觉，已退回基线"}

    vb, ct, nchar = build_files(video, chosen["segments"])
    speech = looks_like_speech(chosen["text"])
    info = {
        "backend": "groq", "model": chosen["model"],
        "audio": audio.name, "audio_mb": round(mb, 2), "audio_via": via,
        "segments": len(chosen["segments"]), "chars": nchar,
        "seconds": chosen["seconds"], "speech": speech,
        "prompt_used": bool(p), "prompt_guard": guard,
        "files": {"verbatim": vb.name, "continuous": ct.name},
    }
    cap = looks_like_full_caption(meta or {})
    if cap:
        info["reference_caption"] = cap
        info["compare"] = compare_with_caption(cap, chosen["text"])
    if mp3_info:
        info["mp3"] = mp3_info
    dropped = (base.get("dropped") or []) + (
        (chosen.get("dropped") or []) if chosen is not base else [])
    if dropped:
        info["dropped_segments"] = [
            {"start": s["start"], "text": s["text"][:40], "_drop": s["_drop"]}
            for s in dropped]
    if not speech:
        # 两种情况必须分开说：02 号那类是「只有笑声/语气词」（有汉字），
        # 11 号那类是纯音乐/音效 —— whisper 会输出一连串无意义「-」，稿子里连语气词都没有。
        # 混成一句话会让用户以为「有语气词」，也容易把这种稿子当成下载失败。
        if _CJK_RE.search(chosen["text"] or ""):
            info["note"] = ("未检测到有效人声（纯音乐 / 笑声 / 无人声素材），稿子里只有语气词。"
                            "这类素材本来就没有口播稿。")
        else:
            info["note"] = ("未检测到任何人声，逐字稿里只有 ASR 对纯音乐 / 音效输出的无意义占位符"
                            "（如连续「-」）。这类素材本来就没有口播稿，两个 txt 可忽略。")
    return info


def write_meta(meta_path: Path, info: dict, outdir: Path) -> bool:
    """回写 meta：`local_files` 记文件路径（下游按它找文件），顶层 `transcript` 记来源与结论。

    ⚠️ 与 extract_mp3.py 同一条纪律：**目标与 meta 不同目录时不回写**，防止把账目指到素材目录外。
    """
    if not meta_path or not meta_path.exists():
        return False
    if Path(outdir).resolve() != Path(meta_path).parent.resolve():
        return False
    try:
        d = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False
    lf = d.get("local_files") or {}
    # 口播稿环节现下的 mp3 也要登记 —— 文件下了却不在账目里，下游会找不到（实测踩到）。
    if info.get("mp3") and "mp3" not in lf:
        lf["mp3"] = info["mp3"]
    lf["verbatim"] = {"path": str(Path(outdir) / info["files"]["verbatim"])}
    lf["continuous"] = {"path": str(Path(outdir) / info["files"]["continuous"])}
    d["local_files"] = lf
    d["transcript"] = info
    meta_path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


# ------------------------------------------------------------------ 下载流程内调用
def attach(meta_path: Path, video_path: Path, enabled: bool = True,
           say=None) -> dict:
    """下载管线跑完后调这个：生成口播稿 + 回写 meta。

    **任何失败都不抛出** —— 口播稿是锦上添花，绝不能因为转写挂了让整条下载失败。
    失败只在返回结果里记 `status="failed"` 并写入 meta 的 `transcript.error`。
    """
    say = say or (lambda m: None)
    out = {"status": "skipped", "reason": "未启用"}
    if not enabled or not config.ASR_ENABLED:
        return out
    if not video_path or not Path(video_path).exists():
        return {"status": "skipped", "reason": "没有本地视频"}
    if not config.ASR_API_KEY:
        say("  · 跳过口播稿：未配置 GROQ_API_KEY（~/.workbuddy/.secrets.json）")
        return {"status": "skipped", "reason": "no-asr-key"}
    try:
        meta, mp = load_meta_for(Path(video_path))
        if not mp and meta_path and Path(meta_path).exists():
            mp = Path(meta_path)
            meta = json.loads(mp.read_text(encoding="utf-8"))
        info = make_one(Path(video_path), meta)
        wrote = write_meta(mp, info, Path(video_path).parent)
        say(f"  · 口播稿：{info['files']['verbatim']} · {info['segments']} 段 / "
            f"{info['chars']} 字" + ("" if wrote else "（未回写 meta）"))
        if info.get("compare") and info["compare"].get("note"):
            say("    ⚠ " + info["compare"]["note"])
        out = {"status": "ok", **info}
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {str(e)[:200]}"
        say(f"  · 口播稿失败（不影响视频）：{msg}")
        out = {"status": "failed", "error": msg}
        try:
            if meta_path and Path(meta_path).exists():
                d = json.loads(Path(meta_path).read_text(encoding="utf-8"))
                d["transcript"] = {"status": "failed", "error": msg}
                Path(meta_path).write_text(
                    json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return out


def load_meta_for(video: Path) -> tuple:
    mp = video.with_name(video.stem + "_meta.json")
    if mp.exists():
        try:
            return json.loads(mp.read_text(encoding="utf-8")), mp
        except Exception:  # noqa: BLE001
            return {}, mp
    return {}, None


def main():
    ap = argparse.ArgumentParser(
        description="给抖音素材生成口播稿（逐字稿 + 连贯稿），喂高码率 mp3 走 Groq")
    ap.add_argument("target", help="素材目录（扫 *.mp4 + 同名 *_meta.json）或单个视频文件")
    ap.add_argument("-o", "--out", default="", help="单文件模式的输出目录（默认同 mp4 目录）")
    ap.add_argument("--match", default="", help="只处理文件名含该串的条目（如 07）")
    ap.add_argument("--asr-prompt", default="", help="自定义初始提示词 / 词汇表")
    ap.add_argument("--no-asr-prompt", action="store_true",
                    help="不加初始提示词（产出繁体无标点的独立基线，用于交叉校验）")
    ap.add_argument("--model", default="", help=f"覆盖 ASR 模型（默认 {config.ASR_MODEL}）")
    ap.add_argument("--single-pass", action="store_true",
                    help="只跑一遍（省一半调用；代价是失去幻觉防护，见 SKILL.md）")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的口播稿")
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
    if not config.ASR_API_KEY:
        sys.exit("未配置 GROQ_API_KEY（~/.workbuddy/.secrets.json），无法转写")

    vids = [job] if job.is_file() else sorted(p for p in job.glob("*.mp4") if p.is_file())
    if a.match:
        vids = [p for p in vids if a.match in p.name]
    if not vids:
        sys.exit(f"没找到可处理的 mp4：{job}" + (f"（--match {a.match}）" if a.match else ""))

    outdir = Path(a.out).expanduser().resolve() if a.out else (vids[0].parent if job.is_file() else job)
    results, skipped, failed = [], 0, 0
    for i, vid in enumerate(vids, 1):
        label = f"[{i}/{len(vids)}] {vid.name}"
        vb = (outdir / (vid.stem + VERBATIM_SUFFIX)) if job.is_file() \
            else vid.with_name(vid.stem + VERBATIM_SUFFIX)
        if vb.exists() and not a.force and not a.dry_run:
            skipped += 1
            say(f"{label}\n    ↷ 已存在 {vb.name}，跳过（--force 覆盖）")
            results.append({"video": vid.name, "status": "skipped"})
            continue
        if a.dry_run:
            meta, _ = load_meta_for(vid)
            mp3 = vid.with_suffix(".mp3")
            src = "音频直链 mp3（高码率，首选）" if mp3.exists() else "视频抽轨（兜底，音质差）"
            say(f"{label}\n    → 将出 {vb.name} · 音源：{src}"
                + ("" if meta else "  · 无 meta.json，将跳过文案对照"))
            results.append({"video": vid.name, "status": "dry-run", "audio_source": src})
            continue
        meta, meta_path = load_meta_for(vid)
        try:
            info = make_one(vid, meta, a.asr_prompt, not a.no_asr_prompt, a.model,
                            a.single_pass)
            wrote = write_meta(meta_path, info, vb.parent)
        except Exception as e:  # noqa: BLE001
            failed += 1
            say(f"{label}\n    ✗ {type(e).__name__}: {str(e)[:240]}")
            results.append({"video": vid.name, "status": "failed", "error": str(e)})
            continue
        tail = "" if wrote else "  · 无 meta 可回写"
        say(f"{label}\n    ✓ {info['files']['verbatim']} · {info['segments']} 段 / "
            f"{info['chars']} 字 · {info['model']} · {info['seconds']}s{tail}")
        results.append({"video": vid.name, "status": "ok", **info})

    summary = {"ok": sum(1 for r in results if r["status"] == "ok"),
               "skipped": skipped, "failed": failed, "count": len(vids),
               "asr_prompt_used": (a.asr_prompt or ("" if a.no_asr_prompt else config.ASR_PROMPT)),
               "results": results}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not a.as_json:
        say(f"\n完成：成功 {summary['ok']} · 跳过 {skipped} · 失败 {failed}")
    sys.exit(2 if failed else 0)


if __name__ == "__main__":
    main()
