"""命名清洗的**唯一**实现。

改清洗规则只改这里；别的模块一律 import 本文件，不要各写一份
（抖音技能历史上在 4 个副本里各存一份，改一处漏一处，出过「标题被 #话题 吃掉
变成 untitled」的 bug）。
"""

from __future__ import annotations

import re

# 装饰性 emoji / 旗帜 / 变体选择符 / ZWJ / 箭头
_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # emoji 主体
    "\U00002600-\U000027BF"  # 杂项符号
    "\U00002B00-\U00002BFF"
    "\U0000FE00-\U0000FE0F"  # 变体选择符
    "\U00002190-\U000021FF"  # 箭头
    "\U0000200D"           # ZWJ
    "]+",
    flags=re.UNICODE,
)
_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]')
_TRAIL = re.compile(r"[\s，。！？；、,._!?-]+$")
_SPLIT = re.compile(r"[，。！？；、,\s]+")


def _strip_emoji(s: str) -> str:
    return _EMOJI_RE.sub("", s or "")


def _safe(s: str) -> str:
    s = _BAD.sub("_", s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def clean_author(name: str) -> str:
    """UP 主名：去装饰 emoji，保留文字本体（外文不要动），非法字符 → _。"""
    s = _strip_emoji(name or "")
    s = _safe(s)
    return s or "unknown"


def clean_title(title: str, maxlen: int = 30) -> str:
    """视频标题：压平换行 → 去尾标点 → 非法字符 → 超长按标点贪心截断（不硬切）。"""
    s = _strip_emoji(title or "")
    s = re.sub(r"[\r\n]+", " ", s)
    s = _TRAIL.sub("", s.strip())
    s = _safe(s)
    if len(s) > maxlen > 0:
        parts = [p for p in _SPLIT.split(s) if p]
        if parts:
            buf = ""
            for p in parts:
                if buf and len(buf) + 1 + len(p) > maxlen:
                    break
                buf = f"{buf} {p}".strip()
            s = buf or s[:maxlen]
        else:
            s = s[:maxlen]
        s = _TRAIL.sub("", s)
    return s or "untitled"


def safe_name(s: str, maxlen: int = 30) -> str:
    """目录 / 兜底短名：非法字符与空白 → _，超长硬截断。"""
    s = re.sub(r"[\\/:*?\"<>|\s]+", "_", s or "")
    if 0 < maxlen < len(s):
        s = s[:maxlen]
    return s or "untitled"


def build_stem(index: int | None, author: str, title: str, scheme: str = "author-title",
               title_max: int = 30) -> str:
    """批量可读命名的主干：`<序号>_<UP主>_<标题>`（或 `<序号>_<标题>`）。"""
    parts = []
    if index:
        parts.append(f"{index:02d}")
    if scheme == "author-title":
        parts += [clean_author(author), clean_title(title, title_max)]
    else:
        parts.append(clean_title(title, title_max))
    return "_".join(p for p in parts if p) or "untitled"
