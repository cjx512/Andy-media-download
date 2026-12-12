"""Andy-bili-download 配置层。

所有项都可用 ``BILI_*`` 环境变量覆盖，脚本内不含任何硬编码绝对路径。
核心链路只依赖标准库（urllib），因此"拷贝即用、零安装也能跑"；
ffmpeg / yt-dlp 只影响画质上限与兜底，缺了会自动降级而不是直接失败。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent


def _env(name: str, default, cast=str):
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    try:
        return cast(v)
    except Exception:
        return default


# ---------------------------------------------------------------- HTTP -----
# 桌面 Chrome 的 UA 最稳：B 站对非浏览器 UA 会直接给低码率或 412。
UA = _env(
    "BILI_UA",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)
REFERER = "https://www.bilibili.com/"

# 登录态：带 SESSDATA 才能解锁 1080P+ / 4K。格式 'SESSDATA=xxx; bili_jct=yyy'
COOKIE = _env("BILI_COOKIE", "")

TIMEOUT = _env("BILI_TIMEOUT", 30, int)          # 单次请求超时（秒）
RETRY = _env("BILI_RETRY", 3, int)               # 请求重试次数
MAX_FILE_MB = _env("BILI_MAX_FILE_MB", 0, float)  # 单文件体积上限，0 = 不限
CHUNK = 256 * 1024

# ------------------------------------------------------------- 输出 --------
OUT_ROOT = Path(_env("BILI_OUT_ROOT", "./bili_downloads")).expanduser()

# ------------------------------------------------------------- 画质 --------
# qn 档位 → 对外可读名。id 越大画质越高；B 站按「不超过请求 qn」返回实际可用列表。
QUALITY_IDS = {
    "360p": 16,
    "480p": 32,
    "720p": 64,
    "720p60": 74,
    "1080p": 80,
    "1080p+": 112,   # 高码率 1080P
    "1080p60": 116,
    "4k": 120,
    "8k": 127,
}
ID_QUALITY = {v: k for k, v in QUALITY_IDS.items()}
DEFAULT_QUALITY = _env("BILI_QUALITY", "best")   # best = 实际可选里的最高档

# 未登录时 B 站硬上限就是 480P（实测：请求 qn=127 也只返回 16/32）。
ANON_MAX_QN = 32

# 视频编码优先级：avc(H.264) 兼容性最好，hev/av01 体积更小但老播放器放不了。
CODEC_PRIORITY = _env("BILI_CODEC", "avc1,hev1,hvc1,av01").split(",")

# 音频码率档位（mp3 转码用；直链是 m4a/aac 时才转）
MP3_BITRATE_LADDER = [96, 112, 128, 160, 192, 256, 320]
MP3_AUTO_FACTOR = 1.4   # 源码率 ×1.4 后就近向上取档
DEFAULT_MP3_BITRATE = _env("BILI_MP3_BITRATE", "auto")

# ------------------------------------------------------------- ffmpeg ------
_FFMPEG_CACHE = {"exe": None}


def ffmpeg_exe() -> str:
    """返回可用的 ffmpeg 路径；没有则返回 ''（调用方据此降级）。"""
    if _FFMPEG_CACHE["exe"] is not None:
        return _FFMPEG_CACHE["exe"]
    exe = _env("BILI_FFMPEG", "")
    if not exe:
        try:
            import imageio_ffmpeg  # 静态构建，自带 libmp3lame，不污染 PATH
            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            exe = shutil.which("ffmpeg") or ""
    if exe and not Path(exe).exists():
        exe = ""
    _FFMPEG_CACHE["exe"] = exe
    return exe


def has_ffmpeg() -> bool:
    return bool(ffmpeg_exe())


def ytdlp_available() -> bool:
    """yt-dlp 既可能是命令行，也可能是可 import 的模块。"""
    if shutil.which("yt-dlp"):
        return True
    try:
        import yt_dlp  # noqa: F401
        return True
    except Exception:
        return False
