> 来源：`Andy-media-download/SKILL.md`（2026-10-01 合并进 Andy-media-download）

# Andy-media-download — B 站解析 + 下载

把一条 B 站链接变成**本地实体文件**：视频、MP3、转写用 WAV、封面、弹幕、字幕，外加一份字段稳定的 `meta.json`。
本技能是「素材获取层」，只做解析与下载；转写、画面理解、知识库归档由下游技能各自负责。

## 何时使用

- 用户给出 B 站链接（`bilibili.com/video/BV…`、`b23.tv/…`、`av…`）并要求**下载 / 保存 / 抓取**
- 需要某条视频的**音频**（MP3 存档 / WAV 喂 ASR）
- 需要**多 P 合集**、**弹幕**、**字幕**、**互动数据**等元信息
- 需要**批量**下载一批链接
- 作为下游技能（口播转写 / 画面分析 / 笔记归档）的**第一步**

不适用：只要内容摘要、不需要落文件 → 那是分析/归档技能的职责；只要文案 → 走转写技能。

## 快速开始

> **用哪个 python**：零依赖链路（解析 / 视频 / 封面 / 弹幕）**任何 python3 都能跑**；
> 需要 ffmpeg 的功能（DASH 合并、MP3、WAV）请用装了 `imageio-ffmpeg` 的那个解释器。
> 本机是 `PY=/Users/andy/.workbuddy-cdd/binaries/python/envs/default/bin/python`，
> 下面统一写 `python`，换机器时替换即可。

```bash
cd <本技能目录>/scripts/bilibili

# 换机器 / 首次使用：先自检环境（会告诉你现在能下到什么画质）
python bili_download.py --selfcheck

# 一站式：解析 + 下载视频 + 封面 + meta.json
python bili_download.py "https://www.bilibili.com/video/BV1GJ411x7h7"

# 指定输出目录 / 指定下载内容
python bili_download.py "<链接>" -o ./out --what video,mp3,cover,danmaku

# 多 P 合集：全部下载（每个 P 一个子目录）
python bili_download.py "<链接>" -o ./out --pages all
python bili_download.py "<链接>" -o ./out --pages 1,3-5

# 只解析不下载（拿标题/UP主/时长/可用画质/弹幕样例）
python fetch_bili.py "<链接>" --pretty --streams --danmaku 3

# 批量（每行一个链接，各自落独立子目录）
python bili_download.py --batch urls.txt -o ./out

# 批量 + 可读命名（落 `01_UP主_标题.mp4`，推荐人工看的素材库）
python batch_download_named.py urls.txt -o ./B站素材 --numbered

# 素材已经下好了，事后只想补 MP3（不重下视频）
python extract_mp3.py ./B站素材
python extract_mp3.py ./B站素材 --match 07 --dry-run
```

默认输出根目录 `./bili_downloads/`，单条落 `<bvid>_<标题>/`。可用 `BILI_OUT_ROOT` 改默认根目录。

主命令把结果以 **JSON 打到 stdout**（人类可读进度打到 stderr），字段：`ok / outdir / meta / files / errors / info`。

> **要"打开就能看懂"的文件名，或要把多条素材放同一个目录 → 直接用 `batch_download_named.py`**。

## 脚本结构

```
scripts/bilibili/
├── config.py              配置（全部可用 BILI_* 环境变量覆盖）
├── bili_api.py       ★    接口层：输入解析 / view / playurl(WBI) / 弹幕 protobuf / 字幕
├── media.py          ★    下载引擎：挑流 → 下载 → 合并 → 转码 → 落盘
├── naming.py         ★    命名清洗的唯一实现
├── bili_download.py       入口：编排 + 落 meta（--selfcheck / --batch / --pages）
├── fetch_bili.py          只解析（--streams 看可用画质 / --danmaku 抽样）
├── batch_download_named.py 批量 + 可读命名
├── extract_mp3.py         事后补 MP3 的 CLI
└── requirements.txt
```

**核心链路只依赖标准库**（urllib / json / hashlib），所以**零安装也能跑通**「解析 + 视频 + 封面 + 弹幕」。
ffmpeg 与 yt-dlp 只影响画质上限和兜底，缺了自动降级而不是报错。

## 产物契约（下游技能只认这套）

```
<outdir>/
├── meta.json          元数据（解析结果 + local_files + download_errors）
├── video.mp4          视频（DASH 音画合并，或整段直落）
├── audio.mp3          MP3 音轨（--what mp3）
├── audio.wav          16k 单声道 WAV（--what audio，转写用标准输入）
├── cover.jpg          封面
├── danmaku.xml        弹幕（--what danmaku，标准 B 站 XML）
└── subtitle.srt       字幕（--what subtitle，多数视频没有）
```

`--what` 可选值：`video` · `mp3` · `audio`(WAV) · `cover` · `danmaku` · `subtitle`。默认 `video,cover`。

多 P 下载时，每个 P 落一个子目录 `P1/` `P2/`，各自带 `meta.json`。

`meta.json` 关键字段：

| 字段 | 说明 |
|---|---|
| `bvid` / `aid` / `cid` | BV 号 / av 号 / 弹幕与流用的 cid（**cid 是取流的键**） |
| `page` / `pages_total` / `page_title` | 第几 P / 共几 P / 该 P 的标题（单 P 时等于 title） |
| `all_pages[]` | 全部分 P 的 `{page, cid, title, duration}` |
| `title` / `raw_title` | 视频标题 / 简介 desc 原文 |
| `author` / `author_mid` / `author_face` | UP 主昵称 / UID / 头像 |
| `publish_time` / `pubdate` | `YYYY-MM-DD` / Unix 秒 |
| `duration_s` | 本 P 时长（秒） |
| `thumbnail` | 封面 URL |
| `stats` | 播放 / 弹幕 / 赞 / 币 / 收藏 / 分享 / 评论 |
| `source_url` | 规范化后的页面 URL（多 P 带 `?p=N`） |
| `_fetch_path` | 实际生效的解析路径：`api` / `yt-dlp` |
| `_quality_id` / `_quality_name` | **实际下到的画质**（不是请求的画质） |
| `_codec` / `_video_codec` | DASH 编码串 / 封装后的真实编码 |
| `_video_resolution` | **下载到的视频真实分辨率**（如 `852x480`） |
| `_audio_bitrate_k` | 音流码率（kbps） |
| `_accept_quality` / `_accept_description` | 账号**理论**可选项（不代表下得到，见下节） |
| `local_files` | 落盘结果（`video` / `mp3` / `audio` / `cover` / `danmaku` / `subtitle`） |
| `download_errors` | 各项失败原因（为空即全部成功） |

## 画质与登录态（**最容易踩的坑，先看这段**）

B 站按**登录态**决定实际给哪些流，请求里传多高的 qn 都没用：

| 登录态 | 实测能拿到的画质 |
|---|---|
| **匿名**（默认） | **最高 480P**。实测请求 `qn=127/120/112/80` 全部只返回 `id ∈ {16,32}` |
| **有 SESSDATA** | 1080P / 1080P+ / 4K（取决于是否大会员） |

所以 `--quality 4k` 在匿名状态下**不会报错，只会静默给你 480P**。想知道到底下到了什么，看 `meta.json` 的
`_quality_name` 与 `_video_resolution`；`_accept_quality` 列的是账号**理论**可选，不代表真给。

要解锁高画质，两种方式：

```bash
# 1) 直接给 cookie（浏览器 F12 → 应用 → Cookie → 复制 SESSDATA）
python bili_download.py "<链接>" --cookie "SESSDATA=xxxx; bili_jct=yyyy"
export BILI_COOKIE="SESSDATA=xxxx"      # 或写进环境变量，省得每次敲

# 2) 走 yt-dlp 兜底，它能直接读浏览器登录态
python bili_download.py "<链接>" --path ytdlp
```

`--selfcheck` 会直接报告当前是否登录、画质上限是多少 —— 换机器第一条命令就跑它。

**画质选择逻辑**：拿不到目标档就**向下退**到最近的可用档（要 1080P 只给 480P → 落 480P），
而不是报错中断。编码默认挑 `avc1`（H.264，兼容性最好）；要更小体积用 `--codec hev1` 或 `av01`
（老播放器可能放不了）。

## 音频：MP3 与 WAV

- **MP3 优先走 DASH 音流**（独立音轨、码率高），而不是从视频里抽。
  实测 DASH 音流有 44k / 103k / **204k** 三档，取最高那档；视频内嵌音轨往往远低于此。
- `--bitrate auto`（默认）：源码率 <100k 时 ×1.4、否则 ×1.15 就近向上取档
  （204k → 256k，**不会虚胖成 320k**）。AAC→MP3 是有损转有损，固定 320k 只会让文件变大。
- `--what audio` 出 **16k 单声道 WAV**，这是喂 ASR 的标准输入格式。
- 一次 `--what video,mp3` 只下一次音流（中间产物复用后自动清理），不会重复下载。
- 事后补 MP3 用 `extract_mp3.py`，它优先复用 `meta.json` 里的 cid 去取音流，失败才从本地 mp4 抽轨。

## 弹幕

弹幕接口返回的是 **protobuf 二进制**（`x/v2/dm/web/seg.so`），不是历史文档里说的 XML，
`bili_api.parse_danmaku()` 负责解，输出成标准 B 站 XML：

```xml
<d p="时间(秒),模式,字号,颜色(RGB十进制),发送时间,池,发送者hash,dmid">弹幕内容</d>
```

剪映 / 播放器 / danmaku2ass 都能直接吃。每 6 分钟一段，脚本自动翻页抓全。
`--danmaku-format txt` 可改成纯文本一行条（做语料时方便）。

> 热门视频弹幕上万条、XML 可达几十 MB。默认**不下弹幕**（`--what` 里默认只有 video,cover），
> 需要时显式加。

## 字幕

`--what subtitle` 走 `x/player/v2` 的字幕轨，下 JSON 后转 SRT。

> **现实情况**：抽测 60 个热门视频，**没有一个带字幕轨**。B 站的字幕覆盖率很低，
> 所以无字幕时会明确报「该视频没有字幕轨（UP 主未上传）」并记进 `download_errors`，
> 而不是静默跳过 —— 别把它当 bug。

## 分 P 合集

- 链接里的 `?p=N` 会被识别；默认只下该 P
- `--pages all` 下全部，落 `P1/` `P2/` 子目录
- `--pages 1,3-5` 指定范围
- 批量模式下每条按自己的 `?p=N` 处理

## 批量下载 + 可读命名：`batch_download_named.py`（推荐入口）

默认目录名 `<bvid>_<标题>` 只适合程序消费。想要"打开就能看懂"的素材库，直接用本脚本：

```bash
# 链接清单每行 "<序号> <链接>"（序号按你给的原文顺序，推荐）
python batch_download_named.py urls.txt -o ./B站素材 --numbered

# 每条一个子目录；自定义下载内容与标题上限
python batch_download_named.py urls.txt -o ./out --layout per-item --what video,mp3,cover --title-max 24

# 先看命名效果，不下载
python batch_download_named.py urls.txt -o ./B站素材 --numbered --dry-run
```

**默认命名方案：`<序号>_<UP主>_<标题>`**（`--scheme title` 可退成 `<序号>_<标题>`）。
默认每条落 `<名称>.mp4` · `<名称>_封面.jpg` · `<名称>_meta.json`；
加 `--what video,cover,mp3,danmaku` 会多落 `<名称>.mp3` 与 `<名称>_弹幕.xml`。

`bili_download.py --batch urls.txt` 也能批量，但落 `<bvid>_<标题>/` 子目录 + 固定文件名。

## 命名清理规则（实现集中在 `naming.py`，改规则照抄）

```
UP 主段  naming.clean_author()
  1. 去装饰性 emoji / 旗帜 / 变体选择符 / ZWJ（U+1F000-1FAFF、U+2600-27BF、
     U+2B00-2BFF、U+FE00-FE0F、U+200D、U+2190-21FF）
  2. 保留文字本体（外文不要动）
  3. 换行/空白压平 → 非法字符 [\\/:*?"<>|] → _
  4. 清空则回落 'unknown'

标题段  naming.clean_title()
  1. 换行压平为空格
  2. 去尾部标点
  3. 非法字符 → _
  4. 超 --title-max（默认 30）字：按 ，。！？；、 与空格切段后贪心累加，不硬切
  5. 清空则回落 'untitled'

目录/兜底短名  naming.safe_name()
  非法字符与空白 → _、超长硬截断
```

> 规则实现**只有一份**（`naming.py`）。抖音技能历史上把这套清洗抄在 4 个副本里，
> 改一处漏一处，出过标题被清成 `untitled` 的 bug —— 这里别重蹈覆辙。

## 解析 / 下载路径（自动降级）

| 级 | 路径 | 说明 |
|---|---|---|
| 1 | **官方 API** | `view`（免签名）→ `playurl`（先 WBI 签名接口，失败退回旧接口，再降 fnval）→ 直连下载 |
| 2 | **yt-dlp** | API 失败时兜底；也是唯一能读浏览器登录态的通道（`--path ytdlp` 强制） |

`_fetch_path` 会告诉你最终走了哪条。

**下载降级链**（保证"总有结果"，而非硬失败）：

```
有 ffmpeg → DASH（视频流 + 音流，ffmpeg 零重编码合并）→ 音画分离、可出 MP3/WAV
无 ffmpeg → 整段 durl 直落（不需要合并，但音画合一、无独立音轨）
流失效   → 逐个试 backup_url（B 站每条流给 2~3 个备源）
```

> **反直觉但实测如此**：匿名状态下 DASH 只给 480P，而整段 durl 反而给到 **720P**
> （同一条视频实测：DASH 26MB / 480P vs durl 52MB / 720P）。
> 所以「没装 ffmpeg」不一定画质更差 —— 差的是**拿不到独立音轨**（`mp3` / `audio` 直接不可用）。
> 想要音频就必须有 ffmpeg。

> **坑（已实测踩到）**：合并的临时文件**必须保留 `.mp4` 后缀**，写成 `video.mp4.tmp`
> 会让 ffmpeg 报 "Unable to find a suitable output format"。现在用隐藏文件名 `.video.mp4` 规避。
> 另外 `x/player/playurl` 的 dash 流下载必须带 `Referer: https://www.bilibili.com/`，否则 CDN 403。

## 依赖

```bash
pip install -r scripts/bilibili/requirements.txt    # imageio-ffmpeg（+可选 yt-dlp / Pillow）
```

**先跑 `python bili_download.py --selfcheck`**，它按「缺了会怎样」分层报告：

| 依赖 | 缺了会怎样 |
|---|---|
| 标准库（urllib） | 必需，但 Python 自带，无需安装 |
| `ffmpeg`（`imageio-ffmpeg` 静态包即可） | 退成整段 durl（音画合一）→ **`mp3` / `audio` 完全不可用**；`video` / `cover` / `danmaku` 不受影响，画质未必更差（见上文） |
| `yt-dlp` | 仅影响兜底路径（API 失败时没有备用方案，也无法读浏览器 cookie） |
| `Pillow` | 仅影响封面统一转 JPEG；缺了就原样另存（webP/PNG 保持原格式） |
| 登录 cookie | **画质上限 480P**；不影响功能可用性 |

环境变量：`BILI_COOKIE` · `BILI_OUT_ROOT` · `BILI_QUALITY` · `BILI_MP3_BITRATE` ·
`BILI_TIMEOUT` · `BILI_RETRY` · `BILI_MAX_FILE_MB` · `BILI_FFMPEG` · `BILI_UA`。
全部在 `config.py`，不硬编码任何绝对路径。

## 排障

403 / 412 / 只能下 480P / 弹幕为空 / 合并失败 / 会员视频等，见 `references/bilibili-troubleshooting.md`。

## 边界（不要越界）

- **不做**转写、画面 OCR、摘要、分类、入库归档——那些是下游技能的事
- **不做**内容去重记账（去重属归档层）；本技能只保证重复调用落到同一目录、文件覆盖
- 会员/付费视频受账号权限限制，本技能不绕过任何付费或风控机制
- 仅供个人学习与素材备份用途，尊重创作者版权，勿二次分发

## 独立导出 / 复用到别的 WorkBuddy

本技能**零硬编码绝对路径**、**零跨技能 import**，拷贝即用：

```bash
cp -R Andy-media-download ~/.workbuddy/skills/          # 用户级（跨项目）
cp -R Andy-media-download <项目>/.workbuddy/skills/     # 或项目级
```

技能加载靠 `SKILL.md` frontmatter 的 `name` / `description`，搬运时**不要动这两个字段**。

打包分发：

```bash
zip -r Andy-media-download.zip Andy-media-download -x "*__pycache__*" "*.DS_Store" "*.pyc" "*.runtime*"
```

换机后第一条命令跑 `--selfcheck`。
