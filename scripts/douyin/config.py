# douyin-download · 全局配置（负责「解析 + 下载 + 口播稿」，不依赖知识库/画面理解）
# 所有配置均可用环境变量覆盖。
import json
import os
import shutil
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent

# ---- 输出 ---- 
# 默认下载根目录（当前工作目录下的 douyin_downloads/）
DEFAULT_OUT_ROOT = Path(os.getenv("DOUYIN_OUT_ROOT", str(Path.cwd() / "douyin_downloads")))

# ---- Cookie（可选）----
# 实测：抖音 web 详情接口强制校验 a_bogus/msToken 签名，cookie 本身救不了 403；
# 且带 cookie 用浏览器打开反而更容易被判「会话劫持」弹验证码。
# 因此 cookie 只作为「API 直连路径」的辅助，缺省不存在也能正常工作（走匿名浏览器兜底）。
COOKIE_PATHS = (
    SCRIPT_DIR / "cookies_netscape.txt",
    SCRIPT_DIR / "cookies.txt",
)

# ---- 网络 ----
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")
TIMEOUT = int(os.getenv("DOUYIN_TIMEOUT", "60"))

# 单个文件体积上限（MB），防止误拉到超长视频。0 = 不限制
MAX_FILE_MB = int(os.getenv("DOUYIN_MAX_FILE_MB", "0"))

# ---- 口播稿转写（transcript.py，下载时默认自动跑）----
# 为什么放在下载技能里：MP3 是下载时顺手就有的，口播稿应该在素材进库那一步一起落，
# 否则素材库里永远会有「只有画面没有文案」的半成品。
ASR_ENABLED = os.getenv("DOUYIN_TRANSCRIPT", "1") not in ("0", "false", "no", "")
ASR_MODEL = os.getenv("DOUYIN_ASR_MODEL", "whisper-large-v3")
ASR_CLOUD_MAX_MB = int(os.getenv("DOUYIN_ASR_MAX_MB", "24"))
# 初始提示词（whisper 的 prompt）。实测：不传会吐**繁体且无标点**，
# 传「以下是简体中文的口播内容。」立刻变简体并自动加标点，且不损伤同音难词
# （07 号「又不是穷公司」在两种方式下都正确）。要跑独立基线就置空。
ASR_PROMPT = os.getenv("DOUYIN_ASR_PROMPT", "以下是简体中文的口播内容。")

# ---- 浏览器兜底（Playwright + 本机 Chrome）----
BROWSER_TIMEOUT_MS = int(os.getenv("DOUYIN_PW_TIMEOUT", "45000"))

# ---- MP3 音轨提取（--what mp3 / extract_mp3.py）----
# 抖音 mp4 的音轨是 AAC 44.1kHz 立体声，2026-09-23 实测码率普遍很低：
# 同批 8 条素材里 7 条只有 50–64 kbps，仅 1 条 128 kbps。
# 所以固定用 192k 会产出「体积翻 3–4 倍、音质毫无提升」的虚胖文件。
# 默认 auto = 按源码率 ×MP3_AUTO_FACTOR 在 MP3_BITRATE_LADDER 里就近向上取档，
# 只有源码率确实高时才给到 192k。要覆盖就显式指定：
#   DOUYIN_MP3_BITRATE=320  或  --bitrate 320
# ⚠️ AAC→MP3 是有损转有损，无法提升音质；要保留原始音轨请直接抽 AAC（见 SKILL.md）。
MP3_BITRATE = os.getenv("DOUYIN_MP3_BITRATE", "auto")   # auto 或 96/112/128/160/192/320
MP3_BITRATE_LADDER = (96, 112, 128, 160, 192)           # auto 模式的可选档位（kbps）
MP3_AUTO_FACTOR = 1.4                                   # 源码率 → 目标码率的放大系数


def home_candidates() -> list:
    """候选 home 目录（去重、保序）。

    为什么不止 Path.home()：WorkBuddy 沙箱会把 $HOME 重写成
    `<app>/home`，此时 Path.home() 指不到真实 home，`~/.workbuddy/...`
    会全部解析失败（表现为「node 找不到 / playwright 没装」）。
    所以先取 passwd 数据库里的真实 home，再补环境变量与 Path.home() 兜底。
    """
    out = []
    try:
        import pwd
        out.append(Path(pwd.getpwuid(os.getuid()).pw_dir))
    except Exception:  # noqa: BLE001
        pass
    for extra in (os.getenv("WORKBUDDY_HOME"), os.getenv("HOME")):
        if extra:
            out.append(Path(extra))
    try:
        out.append(Path.home())
    except Exception:  # noqa: BLE001
        pass
    seen, uniq = set(), []
    for p in out:
        if str(p) not in seen:
            seen.add(str(p))
            uniq.append(p)
    return uniq


def find_workbuddy_dir(name: str):
    """在候选 home 里找 `<home>/.workbuddy/<name>`，返回第一个存在的 Path，否则 None。"""
    for home in home_candidates():
        cand = home / ".workbuddy" / name
        if cand.exists():
            return cand
    return None


def find_node() -> str:
    """定位 node：优先 PATH，其次 WorkBuddy 托管运行时，最后常见安装位置。"""
    node = shutil.which("node")
    if node:
        return node
    managed = find_workbuddy_dir("binaries/node/versions")
    if managed:
        for p in sorted(managed.glob("*/bin/node"), reverse=True):
            if p.exists():
                return str(p)
    for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node"):
        if Path(p).exists():
            return p
    return ""


def node_module_path() -> str:
    """给子进程用的 NODE_PATH（playwright 可能装在托管 workspace）。"""
    parts = []
    cand = find_workbuddy_dir("binaries/node/workspace/node_modules")
    if cand:
        parts.append(str(cand))
    if os.environ.get("NODE_PATH"):
        parts.append(os.environ["NODE_PATH"])
    return ":".join(parts)


# 抖音 CDN 直链请求头：必须带 Referer，否则 403
CDN_HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": "https://www.douyin.com/",
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def load_secret(name: str) -> str:
    """读一枚密钥：环境变量 → 跨技能共享的 `~/.workbuddy/.secrets.json`。

    读失败返回空串，让调用方（transcript.py）自己降级 —— **没有 key 不该让下载失败**，
    口播稿是锦上添花，缺了它视频照样要落地。
    """
    if os.getenv(name):
        return os.getenv(name).strip()
    f = find_workbuddy_dir(".secrets.json")
    if not f:
        return ""
    try:
        v = json.loads(f.read_text(encoding="utf-8")).get(name)
    except Exception:  # noqa: BLE001
        return ""
    return str(v).strip() if v else ""


ASR_API_KEY = load_secret("GROQ_API_KEY")
