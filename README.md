# Andy-media-download

视频 / 音频素材下载 Skill：把一条分享链接变成**本地实体文件**。

- **B 站**（`bilibili.com` / `b23.tv` / BV 号 / av 号）→ 本地 MP4 / MP3 音轨 / 16k WAV / 封面 / 弹幕 XML / 字幕 SRT + 稳定的 `meta.json`，支持多 P、批量、可读命名。
- **抖音**（`douyin.com` / `v.douyin.com`，含 `/video/<id>` 与 `/note/<id>`）→ 无水印原片 / MP3 / WAV / 图文图片 / 封面 + `meta.json` + 口播稿（逐字稿 / 连贯稿）。

只负责解析与下载（抖音额外含口播转写）；画面 OCR、摘要、知识库归档由下游 Skill 负责。

## 安装

本仓库根目录即 Skill 根目录（`SKILL.md` + `references/` + `scripts/`），符合 Agent Skills 规范，可被智能体直接安装。

### 方式一：一键安装脚本（推荐）

```bash
git clone https://github.com/cjx512/Andy-media-download.git
cd Andy-media-download
bash install.sh          # 自动识别 WorkBuddy / Claude Code 并装到对应 skills 目录
```

脚本默认装到用户级 skills 目录；指定项目级安装：

```bash
bash install.sh --project /path/to/your/workspace
```

### 方式二：手动安装

**WorkBuddy**（用户级，全局可用）：

```bash
git clone https://github.com/cjx512/Andy-media-download.git ~/.workbuddy/skills/andy-media-download
```

**WorkBuddy**（项目级，仅当前仓库可用）：

```bash
mkdir -p .workbuddy/skills
git clone https://github.com/cjx512/Andy-media-download.git .workbuddy/skills/andy-media-download
```

**Claude Code**：

```bash
git clone https://github.com/cjx512/Andy-media-download.git ~/.claude/skills/andy-media-download
```

安装后重启智能体会话，或直接说「下载这个 B 站视频 / 保存抖音视频」即可触发。

## 校验与依赖

换机器或首次使用时，先跑对应平台的自检：

```bash
cd scripts/bilibili && python3 bili_download.py --selfcheck
cd scripts/douyin   && python3 douyin_download.py --selfcheck
```

依赖安装：

```bash
pip install -r scripts/bilibili/requirements.txt
pip install -r scripts/douyin/requirements.txt
pip install playwright            # 抖音浏览器兜底，需本机 Chrome，无需下内核
```

| 依赖 | 缺失影响 |
|---|---|
| `python3` | 必需 |
| `ffmpeg`（`imageio-ffmpeg` 静态包即可） | 仅影响音轨产物（mp3/audio）；video/cover/弹幕/图文不受影响 |
| `requests` | 抖音必需，B 站链路只用标准库 |
| `yt-dlp` | 两家仅兜底解析用 |
| `node` + `playwright` | 仅抖音浏览器兜底 |
| `Pillow` | B 站封面统一转 JPEG，缺则原样另存 |
| B 站 `SESSDATA` | 仅画质上限（匿名最高 480P），不影响可用性 |
| `GROQ_API_KEY` | 仅抖音口播稿，缺则跳过，不影响下载 |

## 用法速查

所有命令先切到对应平台目录（`scripts/bilibili` 或 `scripts/douyin`），两个平台的同名脚本是**独立分支，禁止互换合并**。

```bash
# 下载视频 + 封面（默认）
python3 bili_download.py "<BV号或链接>" -o out
python3 douyin_download.py "<分享链接>" -o out

# 指定产物
python3 bili_download.py "<链接>" --what video,mp3,cover,danmaku,subtitle -o out
python3 douyin_download.py "<链接>" --what video,mp3,cover -o out

# 只预告不落盘
python3 bili_download.py "<链接>" --dry-run

# 批量（每行一个链接）
python3 batch_download_named.py --batch urls.txt -o out
```

主命令把结果以 JSON 打到 stdout（`ok / outdir / meta / files / errors / info`），人类可读进度打到 stderr。每条素材落独立子目录，内含字段稳定的 `meta.json`。

## 目录结构

```
Andy-media-download/
├── SKILL.md                  # Skill 定义（frontmatter + 路由说明）
├── README.md
├── install.sh                # 一键安装
├── references/
│   ├── bilibili.md
│   ├── bilibili-troubleshooting.md
│   ├── douyin.md
│   └── douyin-troubleshooting.md
└── scripts/
    ├── bilibili/             # B 站全套（独立分支）
    └── douyin/               # 抖音全套（独立分支）
```

## 安全说明

仓库内**不含任何真实凭证**。B 站 `SESSDATA` 通过 `--cookie` 或 `BILI_COOKIE` 环境变量提供；`GROQ_API_KEY` 从 `~/.workbuddy/.secrets.json` 或同名环境变量读取。脚本中出现的 `xxx` / `xxxx` 均为文档占位符。

仅供个人学习与素材备份用途，尊重创作者版权，勿二次分发。
