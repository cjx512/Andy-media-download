#!/usr/bin/env python3
"""
naming.py — 文件/目录命名清洗的**唯一实现**

历史上这套规则散在两个文件里（`douyin_download.safe_name` 与
`batch_download_named._flatten/_BAD/clean_author/clean_title`），改一处漏一处。
现在集中到这里，两边都从这里导入。

两类命名，用途不同，不要混用：
  · `safe_name()`   —— 目录名/兜底名，短、平、无空格（主命令落 `<id>_<标题>/` 用）
  · `build_stem()`  —— 素材库可读名 `<序号>_<作者>_<标题>`（批量模式用）

⚠️ 标题段绝不能写 `re.sub(r"#\\S*", "", s)`。有的视频整条 `desc` 就是一个话题词
（`desc="#乡村自信美"`），那样删会把标题整条吃掉，文件名变 `untitled`。
正确做法是**按 `#` 切分后取第一个非空分段**（见 `clean_title`）。
这个 bug 历史上曾在 4 个副本里同时存在，别再犯。
"""
import re

# 装饰性 emoji / 符号区间（含 Regional Indicator 旗帜、ZWJ、变体选择符、肤色修饰符）
EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"   # emoji、旗帜、扩展 pictographic
    "\U00002600-\U000027BF"   # 杂项符号与装饰符
    "\U00002B00-\U00002BFF"
    "\U0000FE00-\U0000FE0F"   # 变体选择符
    "\U0000200D"              # ZWJ
    "\U000020E3"
    "\U00002190-\U000021FF"   # 箭头
    "]+"
)

# 文件系统非法字符（含换行/制表）
_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]')
_WS = re.compile(r"\s+")
# 标题段允许的「切段标点」（贪心截断时在这些位置断开，不硬切）
_SEG_BREAK = re.compile(r"(?<=[，。！？；、,])|\s+")
# 段首尾要清掉的标点
_TRIM = " ，。！？；、,._"


def sanitize(s: str) -> str:
    """替换文件系统非法字符 + 压平空白。只做这两件事，不截断、不清理 emoji。"""
    return _WS.sub(" ", _BAD.sub("_", s or "")).strip()


def safe_name(s: str, maxlen: int = 30) -> str:
    """目录/兜底用短名：非法字符→_、空白→_、超长硬截断。

    与 `clean_title` 的区别：本函数**不做** `#` 语义切分，也不做标点处贪心截断，
    直接按字符数裁。供主命令落 `<video_id>_<标题>/` 目录名使用。
    """
    s = re.sub(r'[\\/:*?"<>|\n\r\t]', "_", (s or "").strip())
    s = re.sub(r"\s+", "_", s).strip("_")
    return (s[:maxlen] or "untitled").strip("_")


def clean_author(raw: str, strip_emoji: bool = True) -> str:
    """作者段：可选去掉装饰性 emoji，保留文字本体（含缅甸文等非拉丁文字）。"""
    s = EMOJI_RE.sub("", raw or "") if strip_emoji else (raw or "")
    s = sanitize(s).strip(" _-·.")
    return s or "unknown"


def clean_title(raw: str, maxlen: int = 30) -> str:
    """标题段：按 `#` 切分取第一个非空分段 → 压平 → 去尾标点 → 超长在标点处贪心截断。"""
    s = (raw or "").strip()
    parts = [p.strip() for p in s.split("#") if p.strip()]
    s = parts[0] if parts else s
    s = sanitize(s)
    s = re.sub(r"[。\.…]+$", "", s).strip(_TRIM)
    if len(s) <= maxlen:
        return s or "untitled"
    segs = [x for x in _SEG_BREAK.split(s) if x]
    out = ""
    for seg in segs:
        if len(out) + len(seg) > maxlen:
            break
        out += seg
    out = out.strip(_TRIM)
    return (out or s[:maxlen]).strip(_TRIM) or "untitled"


def build_stem(idx: str, meta: dict, scheme: str = "author-title",
               title_max: int = 30, strip_emoji: bool = True) -> str:
    """素材库可读名：`<序号>_<作者>_<标题>`（scheme=title 时省掉作者段）。

    标题取 `raw_title`（完整 desc）而非 `title`，因为 `title` 可能被早先的
    「第一个 # 之前」规则裁得只剩一点；清洗交给 `clean_title` 统一处理。
    """
    author = clean_author(meta.get("author", ""), strip_emoji)
    title = clean_title(meta.get("raw_title") or meta.get("title"), title_max)
    if scheme == "title":
        return f"{idx}_{title}"
    return f"{idx}_{author}_{title}"
