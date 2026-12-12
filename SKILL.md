---
name: andy-media-download
description: 视频/音频素材下载总入口，两家平台：① B站（bilibili.com）——把视频链接 / BV 号 / av 号 / b23 短链变成本地 MP4 / MP3 音轨 / 16k WAV / 封面 / 弹幕 XML / 字幕 SRT + 一份稳定的 meta.json，支持多 P、批量与可读命名；② 抖音（douyin.com）——把分享链接变成本地无水印原片 / MP3 / WAV / 图文图片 / 封面 + meta.json + 一份口播稿（逐字稿/连贯稿）。当用户说「下载这个 B 站视频」「保存 bilibili 视频」「把这条 B 站视频的音频/MP3 扒下来」「批量下载 B 站」「抓一下这个 UP 主的视频素材」「下载这个抖音视频」「解析抖音链接」「保存抖音无水印视频」「批量下载抖音」「把抖音图文笔记存下来」「下载这条视频的音频/mp3」「抓一下这条抖音的素材」「这段视频说了什么/给我文案」时使用。只负责解析与下载（抖音额外含口播转写），不做画面 OCR、摘要或入库归档。
agent_created: true
---

# Andy-media-download — 视频 / 音频素材下载总入口

把一条分享链接变成**本地实体文件**。本技能是「素材获取层」，按平台路由到两套**各自独立**的脚本：

- **B站**（`bilibili.com` / `b23.tv` / BV 号 / av 号）→ `scripts/bilibili/`
- **抖音**（`douyin.com` / `v.douyin.com`，含 `/video/<id>` 与 `/note/<id>`）→ `scripts/douyin/`

只负责解析与下载（抖音额外含口播转写）；转写、画面理解、摘要、知识库归档由下游技能负责。

## 平台路由（先选平台）

| 平台 | 何时用 | 脚本目录 | 详细文档 |
|---|---|---|---|
| **B站** | 链接域名为 `bilibili.com` / `b23.tv`，或给出 BV 号 / av 号 | `scripts/bilibili/` | `references/bilibili.md` |
| **抖音** | 链接域名为 `douyin.com` / `v.douyin.com`（`/video/<id>`、`/note/<id>`） | `scripts/douyin/` | `references/douyin.md` |

判据就是**看链接域名**。抖音额外提供**口播稿**（`_逐字稿.txt` + `_连贯稿.txt`），B站没有。

## ⚠️ 脚本路径前缀说明（合并后最重要的一条）

两家平台的脚本**各自独立演进、互不共用**，合并时按平台分目录**原样保留（逐字节未改）**：

```
Andy-media-download/scripts/
├── bilibili/    ← B站全套（原 Andy-bili-download/scripts/）
└── douyin/      ← 抖音全套（原 Andy-douyin-download/scripts/，含 fetch_via_browser.js）
```

**有 5 个同名脚本**：`media.py` · `config.py` · `naming.py` · `extract_mp3.py` · `batch_download_named.py`。
它们是两条独立分支（实测共同行仅 7%~16%），**不是重复、禁止互换、禁止合并** ——
调用时**必须带平台前缀**：`scripts/bilibili/media.py` 与 `scripts/douyin/media.py` 是两个不同的文件。

运行任何命令前，先把 cwd 切到对应平台目录：

```bash
cd <本技能目录>/scripts/bilibili      # B站
cd <本技能目录>/scripts/douyin        # 抖音
```

## 共用 CLI 约定（两家一致）

- `--selfcheck`：换机器 / 首次使用第一条命令，报告**现在能下到什么 + 缺什么依赖、影响哪些功能**
- `--what video,mp3,cover,…`：指定要下哪些产物（默认 B站 `video,cover`、抖音 `video,cover`）
- `-o <目录>`：输出目录
- `--batch <urls.txt>`：批量（每行一个链接，各自落独立子目录）
- `batch_download_named.py`：**批量 + 可读命名**（落 `<序号>_<UP主/作者>_<标题>`，推荐人工看的素材库）
- `--dry-run`：只预告、不落盘
- 主命令把结果以 **JSON 打到 stdout**（人类可读进度打到 stderr）：`ok / outdir / meta / files / errors / info`
- 每条素材落**独立子目录**，内含字段稳定的 **`meta.json`** —— 这是下游技能唯一认的产物契约

各平台具体 `--what` 取值、`meta.json` 字段、画质 / 音轨 / 封面策略见对应 references。

## 环境前置 / 依赖安装（两家取并集）

```bash
# B站
pip install -r scripts/bilibili/requirements.txt   # imageio-ffmpeg（+可选 yt-dlp / Pillow）
# 抖音
pip install -r scripts/douyin/requirements.txt      # requests / yt-dlp / imageio-ffmpeg
pip install playwright                               # 抖音浏览器兜底（需本机 Chrome，无需下内核）
```

**装完先跑对应平台的 `--selfcheck`**（B站 `bili_download.py --selfcheck` / 抖音 `douyin_download.py --selfcheck`）。

| 依赖 | 缺了会怎样 |
|---|---|
| python3 | 必需 |
| `ffmpeg`（`imageio-ffmpeg` 静态包即可）| **只影响音轨产物**：B站 `mp3`/`audio` 不可用、退成音画合一 durl；抖音 `--what mp3,audio` 停。**`video` / `cover` / 弹幕 / 图文均不受影响** |
| `requests` | **抖音必需** —— 全部网络下载都会停（B站链路只用标准库 urllib）|
| `yt-dlp` | 两家都**仅影响兜底**解析 / 下载路径（正常路径用不到）|
| `node` + `playwright` | 仅抖音**浏览器兜底**（最难的那批链接）|
| `Pillow` | B站封面统一转 JPEG；缺了原样另存（webP/PNG 保持原格式）|
| B站 `SESSDATA` cookie | 只影响**画质上限**（匿名最高 480P），不影响功能可用性 |
| `GROQ_API_KEY`（`~/.workbuddy/.secrets.json`）| 仅抖音口播稿；**缺了只是不出稿子，不影响视频下载** |

沙箱 / 托管环境把 `$HOME` 重写时，两家脚本各自内置多候选 home 推导（详见各 references）。

## 边界（不要越界）

- **只负责解析与下载**（抖音额外含口播转写）；**不做**画面 OCR、字幕轨抽取、摘要、分类、入库归档 —— 那些是下游技能的职责
- **不做**内容去重记账（属归档层）；本技能只保证重复调用落到同一目录、文件覆盖
- 会员 / 付费视频受账号权限限制，本技能不绕过任何付费或风控机制
- 仅供个人学习与素材备份用途，尊重创作者版权，勿二次分发

## 深入阅读（按需）

| 场景 | 去哪 |
|---|---|
| 下载 / 解析 **B站**视频：多 P 合集、弹幕、字幕、画质与登录态、批量可读命名 | `references/bilibili.md` |
| 下载 / 解析**抖音**视频与图文：无水印直链、MP3 音源、封面择优、口播稿 | `references/douyin.md` |
| B站 403 / 412 / 只能下 480P / 弹幕为空 / 合并失败 / 短链解析 | `references/bilibili-troubleshooting.md` |
| 抖音 403 / 验证码中间页 / 浏览器兜底 / 图文图片 403 / 短链解析 / 口播稿排障 | `references/douyin-troubleshooting.md` |
