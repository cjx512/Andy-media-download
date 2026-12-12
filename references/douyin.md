> 来源：`Andy-media-download/SKILL.md`（2026-10-01 合并进 Andy-media-download）

# Andy-media-download — 抖音解析 + 下载（含口播稿）

把一条抖音分享链接变成**本地实体文件**：无水印原片、MP3 音轨、16k 音频、图文图片、封面，
外加一份字段稳定的 `meta.json`，**以及这条视频的口播稿（`_逐字稿.txt` + `_连贯稿.txt`）**。
本技能是「素材获取层」，做解析、下载与口播转写；画面理解、摘要、知识库归档由下游技能负责。

## 何时使用

- 用户给出抖音分享链接（`v.douyin.com/xxx`）或视频页 URL（`douyin.com/video/<id>`、`/note/<id>`）并要求**下载 / 保存 / 抓取**
- 需要拿到某条抖音的**无水印原片**或**元数据**（标题、作者、发布时间、时长、互动数据）
- 需要**批量**下载一批链接
- 要这条视频**说了什么**（口播文案）—— 下载时默认就会一起出，已有素材则用 `transcript.py` 补
- 作为下游技能（画面分析 / 笔记归档）的**第一步**

不适用：要看画面内容、要给画面做 OCR、要写摘要/配图 → 那是理解层技能的职责。

## 快速开始

```bash
cd <本技能目录>/scripts/douyin

# 换机器 / 首次使用：先自检环境，看缺什么、影响哪些功能
python douyin_download.py --selfcheck

# 一站式：解析 + 下载（视频类默认下 video.mp4 + cover.jpg）
python douyin_download.py "<分享链接>"

# 指定输出目录 / 指定下载内容
python douyin_download.py "<链接>" -o ./out --what video,audio,cover

# 连 MP3 一起取（走音频直链，音质比从视频抽轨好得多）
python douyin_download.py "<链接>" -o ./out --what video,mp3,cover

# 直接以目标名落盘（批量模式内部用；一般不用手敲）
python douyin_download.py "<链接>" -o ./out --stem "09_作者_标题" --what video,mp3,cover

# 只解析不下载（只拿元数据）
python douyin_download.py "<链接>" --json-only

# 批量（每行一个链接，各自落独立子目录）
python douyin_download.py --batch urls.txt

# 批量 + 可读命名（落 `<序号>_<作者>_<标题>`，详见下文「批量下载 + 可读命名」）
python batch_download_named.py urls.txt -o ./抖音素材 --numbered

# 素材已经下好了，事后只想补 MP3（不重下视频）
python extract_mp3.py ./抖音素材
python extract_mp3.py ./抖音素材 --match 07 --dry-run

# 素材已经下好了，事后只想补口播稿（不重下视频）
python transcript.py ./抖音素材
python transcript.py ./抖音素材 --match 06 --dry-run

# 只想解析（等价于 fetch_douyin 的能力）
python fetch_douyin.py "<链接>" --pretty

# 给已下载的素材换封面（不重下视频），先看有哪些来源可选
python refetch_cover.py ./抖音素材 --list
python refetch_cover.py ./抖音素材 --source cover_original_scale
```

默认输出根目录 `./douyin_downloads/`，单条落 `<video_id>_<标题>/`。可用 `DOUYIN_OUT_ROOT` 改默认根目录。

主命令把结果以 **JSON 打到 stdout**（人类可读进度打到 stderr），字段：`ok / outdir / meta / files / errors / info`。

> **要"打开就能看懂"的文件名，或要把多条素材放同一个目录 → 直接用 `batch_download_named.py`**。
> 它现在**直接以最终名落盘**（内部用 `--stem`），不再有「先落固定名 → 再改名 → 再回写路径」的过程。

## 脚本结构（2026-09-23 精简重构后）

```
scripts/douyin/
├── config.py              配置（全部可用 DOUYIN_* 环境变量覆盖）
├── fetch_douyin.py        解析：api → yt-dlp → 浏览器（三级降级）
├── fetch_via_browser.js   浏览器兜底（Playwright + 本机 Chrome，匿名）
├── media.py         ★     合并层：传输原语 + 来源链引擎 + 媒体规格表
├── naming.py        ★     命名清洗的**唯一**实现
├── douyin_download.py     入口：编排 + 落 meta（--stem / --selfcheck / --version）
├── extract_mp3.py         事后补 MP3 的 CLI（链逻辑已下沉 media）
├── refetch_cover.py       封面换源 / --best 择优
├── transcript.py         口播稿：Groq 转写 + 两遍防幻觉 + 落逐字稿/连贯稿
├── batch_download_named.py 批量 + 可读命名（进程内直调，无 subprocess/改名）
└── download.py            兼容层：只转发旧名字，不含业务逻辑
```

> ⚠️ **音视频资产什么都没动**，`mp3` / `video` / `cover` 的来源链仍全部集中在 `media.py`。
> `transcript.py` 只是**消费**下载好的音频（必要时自己补一个 mp3），投递两条文本 —— 不改变任何既有产物 contract。

**为什么 mp4 与 mp3 在同一个引擎里**：二者本是同构结构 —— 都是「有序来源链 + 逐个降级」

```
video : cdn 直链  →  yt-dlp 打页面
mp3   : 音频直链  →  从本地视频抽轨
```

差别只有四个可参数化维度：**取源字段 / 校验器 / 兜底动作 / 后处理**。
所以 `media.py` 把这条链抽成一份引擎，5 种媒体用「规格声明」（`media.SPECS`）接入。
**新增媒体类型 = 加一条声明 + 一个校验器**，不再新增下载函数。
（重构前 mp3 那条链在 `download.py` 与 `extract_mp3.py` 里各写了一遍，改一处漏一处。）


## 产物契约（下游技能只认这套）

```
<outdir>/
├── meta.json          元数据（解析结果 + local_files + transcript + download_errors）
├── video.mp4          无水印原片（视频类）
├── audio.mp3          MP3 音轨（--what mp3，优先音频直链）
├── audio.wav          16k 单声道 WAV（--what audio，转写用标准输入）
├── cover.jpg          封面
├── images/01.jpg…     图文笔记的图片（批量模式下为 <名称>_images/）
├── video_逐字稿.txt    口播稿·带时间轴（默认自动生成；--no-transcript 关闭）
└── video_连贯稿.txt    口播稿·去掉时间轴的连贯文本
```

> 批量模式下这两份随命名走：`<名称>_逐字稿.txt` / `<名称>_连贯稿.txt`。
> 「video」在这里是占位 —— 实际前缀由 `--stem` / `<序号>_<作者>_<标题>` 决定。

`--what` 可选值：`video` · `cover` · `audio`(WAV) · `mp3` · `images`。
`mp3` 未与 `video` 同时指定时会**自动补上下载视频**（否则无音轨可抽），
但若目录里已有合法 `video.mp4` 则直接复用、不重下。

> **`audio` 的降级产物**：`audio.wav` 需要 ffmpeg。若本机**完全没有 ffmpeg**，
> 该任务会退成「直接下音频直链原始音轨」并落 **`audio.m4a`**，
> `via` 记 `music-url-m4a`，`note` 写明是降级产物。
> （旧实现会静默产出 `audio.m4a` 却让 meta 指向 `audio.wav`，平铺改名时还会被漏掉 —— 已修。）

`meta.json` 关键字段：

| 字段 | 说明 |
|---|---|
| `video_id` | aweme_id，去重与建索引的主键 |
| `title` / `raw_title` | 标题（去掉 `#话题` 的部分）/ 原始 desc |
| `author` / `author_douyin_id` / `author_fans` | 昵称 / 抖音号 / 粉丝数 |
| `publish_time` | `YYYY-MM-DD` |
| `duration` / `duration_s` | 毫秒 / 秒 |
| `video_url` / `audio_url` | CDN 直链（**带时效**，拿到尽快下） |
| `thumbnail` | 封面 URL（默认 `cover_original_scale`；跑过 `--best` 后可能是升级过的 `dynamic_cover`）|
| `cover_candidates` | 封面候选字段（`cover_original_scale` / `cover` / `origin_cover` / `dynamic_cover` / `gaussian_cover`），排障与换封面时用 |
| `_thumbnail_source` / `_cover_resolution` / `_cover_note` | 实际用了哪个字段 / 真实宽高 / 择优判定说明（`--best` 写入）|
| `_video_resolution` | **下载到的视频真实分辨率**（如 `720x1280`）。抖音并非每次都给同一档位（实测偶发 `576x1024` vs `720x1280`），凭这个字段才能事后发现「这条怎么糊了」|
| `_file_stem` | 批量模式下该条的命名主干（如 `09_作者_标题`）|
| `is_note` / `images[]` | 是否图文笔记 / 图片直链列表 |
| `stats` | 赞 / 评 / 藏 / 转 |
| `source_url` | 规范化后的页面 URL |
| `_fetch_path` | 实际生效的解析路径：`api` / `yt-dlp` / `browser` |
| `local_files` | 落盘结果（直接写真实路径；批量模式下即 `<名称>.*`）|
| `local_files.mp3` | MP3 音轨信息 `{path, bytes, bitrate, via, duration, note}`。`via` 取值：`audio-url-native`（直链原样，保真）/ `audio-url-transcoded`（直链转码）/ `video-transcode`（视频抽轨兜底）|
| `local_files.audio.via` | `ffmpeg-from-video`（视频抽轨）/ `music-url`（音频直链转 WAV）/ `music-url-m4a`（无 ffmpeg 的降级）|
| `local_files.verbatim` / `.continuous` | 口播稿两份文件的路径 |
| **`transcript`** | 顶层块：口播稿的来源与结论。`backend` / `model` / `audio`（喂的是哪个音源文件）/ `audio_via` / `segments` / `chars` / `speech`（有没有真的人声）/ `prompt_guard` / `dropped_segments`（被判幻觉剥掉的段 + 原因）/ `mp3`（本环节现下的音轨，会同步登记进 `local_files.mp3`）/ `reference_caption` / `compare`。**失败时这里是 `{"status":"failed","error":…}`，不会让整条下载失败** |

### 分辨率只有 480p？先分清「拿到低档」还是「上游只有这一档」（**2026-09-30 实测**）

`_video_resolution` 低于预期时**别急着删掉重下**。抖音两种情形长得一样、处理却相反：

| 情形 | 判据 | 处理 |
|---|---|---|
| **解析拿到了低档** | `video.bit_rate` 里**存在更高档**（如同时给 `720x1280` 与 `576x1024`）| 删掉重下 / 重跑 |
| **上游只转码到这一档**（重下无用）| `video.bit_rate` 全部同尺寸 + `video.ratio` 字段就是 `480p` | 接受现状，别折腾 |

11 号（`7685926987257819264`）实测：`bit_rate` 只有两档，**都是 480x836**
（`normal_480_0` 975 kb/s / `comet_bvc1_r3_adapt_lowest_480_1` 736 kb/s），`ratio = "480p"`。
封面 `dynamic_cover` 496x864（宽高比 0.574）与视频 480x836（0.574）**一致** → 确认是原生构图，
不是解析降级。查法（零成本、不写文件）：

```bash
# 旁路监听 aweme/v1/web/aweme/detail，直接读 video.bit_rate + video.ratio
NODE_PATH=<node workspace>/node_modules node <临时脚本> "https://www.douyin.com/video/<id>"
```

> 排障别用 `yt-dlp -F` 判档位 —— 抖音 web detail 已强制签名，本机 yt-dlp 一律
> `HTTP 403 / Fresh cookies are needed`，**看不到任何格式列表**。

### MP3 音轨：优先走音频直链，别默认从视频抽（**2026-09-23 实测**）

抖音接口的 `audio_url`（= `aweme_detail.music.play_url`）下到的是**完整音轨**，不是 BGM 循环。
同批 8 条素材**全部与视频等长**（误差 <0.5s），而且码率远高于视频内嵌音轨：

| 来源 | 编码 | 码率 | 07 号那句「我找的是贵公司，又不是穷公司」 |
|---|---|---|---|
| **音频直链 `audio_url`** | mp3 / m4a | **192k / 128k** | ✅ 转写正确 |
| 视频内嵌音轨（mp4） | aac | **51.8k** | ❌ 错成「全公司」 |

同一句话，**低码率音轨连 ASR 都听错**。所以取音频一律 `--mp3-source auto`（默认）：
先试音频直链，失败才回退视频抽轨。

#### 直链分两种形态，时效不同（**关系到能不能事后补**）

| 形态 | URL 特征 | 时效 | 实测占比 |
|---|---|---|---|
| **原声库** | `.../obj/ies-music/<id>.mp3` | **无签名 → 长期有效** | 6/8 条 |
| **签名直链** | `sf*-sign.douyinstatic.com/...?x-expires=…&x-signature=…` | **约 7 小时后过期** | 2/8 条 |

→ `ies-music` 那类**随时能补**；签名那类过期后必须重跑解析刷新 `meta.json` 才行。

#### 码率策略：默认零转码

- 直链本身就是 mp3 且**未显式指定码率** → **原样落盘，不做任何重编码**（`via=audio-url-native`）
- 直链是 m4a/aac → 转 MP3；转码与 `--bitrate` 覆盖都走 auto 档：
  按源码率 ×1.4 在 96/112/128/160/192 里就近向上取档
- ⚠️ **AAC→MP3 是有损转有损**，固定 320k 只会让文件虚胖。要保留原始音轨就别转：
  `ffmpeg -i in.mp4 -vn -acodec copy out.aac`
- 相关环境变量 / 开关：`DOUYIN_MP3_BITRATE`（默认 `auto`）· `--bitrate 192` · `--source auto|url|video`
- 档位表在 `config.MP3_BITRATE_LADDER`，放大系数在 `config.MP3_AUTO_FACTOR`（默认 1.4）
- 决策函数只有一个：`media.plan_mp3_source()`，`--dry-run` 与真实执行**共用它**，
  所以预览说的来源就是实际会走的来源（历史实现里 dry-run 是另一套独立分支）

> **参数名已统一**：主命令与 `extract_mp3.py` 都叫 `--source`。
> 主命令上的旧名 `--mp3-source` 保留为**兼容别名**（两者等价，可继续用）。

#### 守门逻辑：防止下到"只是 BGM"

`audio_url` 并非总是完整音轨 —— 若这条视频用的是平台配乐，拿到的会是那首 BGM。
脚本会**比对音频时长与 `duration_s`**，差超过 `max(1.5s, 2%)` 就判定为配乐并抛错，
自动回退到视频抽轨。`--source url` 可强制只用直链（排障用），
`--source video` 可强制只用抽轨。

#### 给已下载素材补 MP3：`extract_mp3.py`

素材早就下好了、事后才想要音频时用这个，**不必重下视频**：

```bash
python extract_mp3.py ./抖音素材                   # 目录下所有 mp4 → 同名 mp3
python extract_mp3.py ./抖音素材 --dry-run --force # 先看将走哪条路（--force 才不被"已存在"挡住）
python extract_mp3.py ./抖音素材 --match 07        # 只补 07
python extract_mp3.py ./抖音素材 --source video    # 强制从 mp4 抽（不用直链）
```

它顺带回写 `<名称>_meta.json` 的 `local_files.mp3`，下游技能按这个字段找文件。

> ⚠️ **单文件模式 + `-o` 指向素材目录外时不会回写 meta**（目标与 meta 不同目录）。
> 旧实现会照写，把 `local_files.mp3.path` 指到素材目录外 —— 静默污染账目，已修。
> 排障时用 `-o /tmp/x.mp3` 是安全的。

### 口播稿（逐字稿 + 连贯稿）：下载时默认就出

**为什么放进下载流程**：MP3 是下载时顺手就有的，转写只是多一步。以前转写归下游技能，
结果素材库里永远会有「只有画面没有文案」的半成品 —— 素材**进库那一步**就该带齐文案。

链路很短：**`<名称>.mp3` → Groq `whisper-large-v3` → 两个 txt**，走 `scripts/douyin/transcript.py`。

```
逐字稿.txt    f"[{start:6.1f}-{end:6.1f}] {text}"    每行一条，起止右对齐 6 宽
连贯稿.txt    " ".join(texts)                         单行，句间一个空格
```

（格式刻意沿用项目里第一批手写样例，别自创。）

#### 音源：只喂 `<名称>.mp3`，拒绝从 mp4 抽

抖音 `audio_url` 直链是 129–192k，视频内嵌只有 51.8k。同一句话，低码率会让 ASR 听错
（07 号「我找的是贵公司，又不是**穷公司**」在低码率下被听成「全公司」，换直链 mp3 立刻转对）。

批量模式默认 `--what video,cover` **不下 mp3**，所以 `pick_audio()` 会三级保障：
`同名 mp3 → 用 media 的音频直链源链现下一个 → 最后才 ffmpeg 从视频抽轨（最差）`。
第三级命中说明这条素材的音频直链不可用，可事后 `extract_mp3.py` 再补。

#### ⚠️ 为什么要跑两遍 ASR（2026-09-30 实测，**别改成一遍**）

whisper 的 `prompt` 是把词表塞进解码器先验。素材**有人声**时它是好东西（强制简体输出 + 自动加标点），
但**没有人声时会幻觉出根本不存在的口播**：

| 素材 | 无 prompt（基线） | 带 prompt `以下是简体中文的口播内容。` |
|---|---|---|
| 01 乡村自信美 | 繁体、无标点，「闹钟」误作「脑中」 | ✅ 简体 + 标点，「闹钟」转对 |
| 07 当我在面试时只说真话 | 内容对，「穷公司」正确 | ✅ 简体 + 标点，「穷公司」仍正确 |
| **02 现在来点小奖粒**（纯笑声模板片） | `啊哈哈哈哈…` ✅ 正确反映「没有口播」 | ❌ **幻觉出「请不吝点赞 订阅 转发 打赏支持明镜与点点栏目」** |

⇒ 所以 `make_one()` 的顺序是：

1. **先跑无 prompt 的基线**（顺带得到一份独立信源）
2. `looks_like_speech()` 判有人声吗 —— 汉字 ≥6 **且** 去重后 ≥5 个不同汉字。
   第二个数是关键：纯笑声「啊哈哈哈哈…」汉字数量照样很多，但去重只剩 4 个字，
   **只看字数会把笑声判成人声**（实测踩到）。判无人声 → **跳过第二遍**，落基线并标 `speech:false`
3. 有人声 → 再跑带 prompt 的一版；两版去标点后算字符相似度，**≥0.30 才采用 prompt 版**，
   否则判定「提示词把模型带跑偏」，**退回基线**并在 `prompt_guard.reason` 里写明

代价是每条 2 次调用（短视频合计约 10 秒）。`--single-pass` 可省一半，但会失去幻觉防护 —— 
不推荐在批量场景用。

#### ⚠️ 相似度闸门拦不住的那一类：已知幻觉串（2026-09-30 实测补的第二道闸）

10 号素材（30.07s）尾部被凭空加上了：

```
[  30.0-  60.0] 请不吝点赞 订阅 转发 打赏支持明镜与点点栏目
```

这是 whisper-large-v3 中文的**著名幻觉串**（训练数据里的节目水印）。要命的是
**基线版和 prompt 版会同时中招** → 两版相似度 0.909，闸门判「正常」，幻觉就这么写进了稿子。

⇒ 所以 `sanitize_segments()` 在**算相似度之前**先剥两类不可能为真的段：

1. **`start ≥ 音频时长`** —— 物理上不存在的段。上例 30.0–60.0s 而音频只有 30.07s，一眼假
2. **命中 `_HALLUCINATION_PHRASES`**（`请不吝点赞` / `明镜与点点` / `打赏支持` / `字幕由` /
   `字幕志愿者` / `请点赞订阅` / `感谢观看` …）—— 这条表会随实测继续加

被丢掉的段不会消失，会记在 `transcript.dropped_segments` 里（含丢弃原因），可回溯。
加这道闸后 10 号从「15 段 172 字」变成「14 段 148 字」，两版相似度也从 0.909 升到 0.984。

> 顺带印证：**04 / 08 那批老稿子尾部也有这串**，是同一个幻觉，不是作者真的加了片尾语。

#### 文案对照：作者自贴的 desc 是免费的第二个信源

作者常把整段口播文案贴进标题/描述。`looks_like_full_caption()` 在**多行或 ≥20 字**时认定为全文
（判据刻意保守，宁可漏判也不能把短标题误当全文污染正文），然后与 ASR 做字符级比对，
写进 `transcript.reference_caption` / `transcript.compare`。

**只报告，绝不自动改写。** 实测 06 号就是这样被比出来的：

```
要是有钱呐 → ASR 作「要是有钱哪」      作风优良哈哈哈 → ASR 漏了「哈哈哈」
```

> ⚠️ 冲突时**以画面烧录字幕为准**，`compare.note` 只作提示。
> （更复杂的字幕轨校对在 `Andy-video-reader/subtitle_track.py`，本技能不碰画面。）

#### CLI

```bash
python transcript.py ./抖音素材                  # 目录下所有 mp4 → 两份 txt
python transcript.py ./抖音素材 --match 06       # 只处理文件名含该串的条目
python transcript.py ./抖音素材 --dry-run        # 预告
python transcript.py ./抖音素材 --force          # 覆盖已存在的稿子
python transcript.py ./抖音素材 --no-asr-prompt  # 只要基线（繁体无标点，用于交叉校验）
python transcript.py ./抖音素材 --asr-prompt "人名 公司名 术语"   # 自定义词汇表
python transcript.py ./抖音素材 --single-pass    # 只跑一遍（省调用，放弃幻觉防护）
```

环境变量：`DOUYIN_TRANSCRIPT=0`（全局关闭）· `DOUYIN_ASR_PROMPT` · `DOUYIN_ASR_MODEL` ·
`DOUYIN_ASR_MAX_MB`（默认 24，超限跳过云端）。

> **没有 `GROQ_API_KEY` 时不会报错，只会跳过口播稿** —— 视频照下不误。
> `--selfcheck` 里的 `asr-key` 一项会告诉你是哪一项缺、影响什么。

### 封面字段的语义（**踩过坑，重点看**）

抖音的 `aweme_detail.video` 里有**四个**都能当封面的字段，含义完全不同：

| 字段 | 是什么 | 典型 URL 特征 | 尺寸 |
|---|---|---|---|
| **`cover_original_scale`** | **发布者上传的封面原图 —— 就是作者主页 / 信息流网格上显示的那张**（常带大标题字）| `.../tos-cn-i-dy/<hash>~tplv-dy-360p.jpeg` | 竖版 3:4（360×480）或 9:16（360×640）|
| `cover` | 封面裁剪版（按目标比例裁过的图）| `.../image-cut-tos-priv/<hash>~tplv-dy-resize-...` | 视目标比例 |
| `origin_cover` | **视频首帧原图**（未加任何标题字）| `.../tos-cn-p-0015/<hash>~tplv-dy-360p.jpeg` | 跟视频同比例（横版 640×360）|
| `dynamic_cover` | 动态封面 URL；**其 `/obj/` 形态往往是发布者封面原图的高分辨率版**（有时只是低清缩略图，必须实测）| `.../obj/<bucket>/<hash>`（**没有 `~tplv-` 后缀 = 原图**）| 实测 270×360 ~ 1618×2160 |
| `gaussian_cover` | **高斯模糊图**（抖音拿来做模糊背景），尺寸大但不可用 | `...~tplv-tsj2vxp0zn-gaosi:40.jpeg` | 540×960 等 |

`thumbnail` 的取值优先级：**`cover_original_scale` → `cover` → `origin_cover` → `dynamic_cover`**。

> **坑（已实测踩到）**：早先 `thumbnail` 只取 `origin_cover`，下到的是**视频首帧截图**，
> 而不是作者设置的封面 —— 用户会立刻发现"跟你下载的封面跟我在作者主页看到的不一样"。
> 修复前 03 那条下到的是「一个男孩指着前方」的照片，修复后才是作者设计的
> 「网络烂梗 / 别教孩子」海报。**改封面逻辑时四个副本都要同步**（见文末「重复副本」）。
>
> 另外 CDN 链接的签名**绑定在 `~tplv-...` 后缀上**，把 `360p` 改成 `1080p` / 去掉后缀 /
> 换成 `/obj/` 视图都会直接 **403**，只能原样使用接口给的 URL。所以"要更高清"**只能换字段，
> 不能改 URL**。

#### 高清封面：唯一可用的路子是 `dynamic_cover` 的 `/obj/` 原图

接口给的 `cover_original_scale` 恒定是 `~tplv-dy-360p`，**宽度只有 360px**。而 `dynamic_cover`
若形如 `.../obj/<bucket>/<hash>`（**没有 `~tplv-` 后缀**），拿到的就是同一张图的**原始分辨率** ——
实测同一批素材里出现过 938×1250 / 1084×1448 / 1459×1947 / 1618×2160。

但**不能盲信**：同批里也有几条的 `/obj/` 只有 **270px 宽，比 360p 还小**。判定必须基于
**真实下载字节**解析出的宽高 —— 绝不要读接口 JSON 里的 `width`/`height`，那组数字实测是错的
（声明 720×720，实际下到 270×480）。

现成命令（已封装全部判定）：

```bash
python refetch_cover.py <素材目录> --best            # 择优升级封面
python refetch_cover.py <素材目录> --best --dry-run  # 只看比较结论，不写文件
```

判定规则：基准取 `cover_original_scale`（缺失则 `cover`），仅当 `dynamic_cover`
**宽 ≥ 基准的 1.2 倍** 且 **宽高比偏差 ≤ 3%**（= 同一张图的不同分辨率，而不是另一张构图不同的图）
时才切换过去。`gaussian_cover` 已排除（尺寸更大但是模糊图）。

`batch_download_named.py` **默认在每条重命名后自动跑一次 `--best`**（`--no-hd-cover` 可关）。

> 格式转换：`/obj/` 原图常是 **webp**。`refetch_cover.py` 的 `save_image()` 在 PIL 可用时会
> 转成 JPEG 再存 `<名称>_封面.jpg`（后缀与内容一致）；PIL 缺失时退化为另存 `.webp` 并在
> `local_files.cover.path` 里记真实路径。注意 `download.py` 直出的那条路径（`cover.jpg`）
> 仍是**原样字节**，不做转换 —— 所以下完素材建议跑一次 `--best` 统一格式与清晰度。

**想给已下载素材换封面 / 升到最高清**（不用重下视频）：

```bash
cd <本技能目录>/scripts/douyin

# 自动择优到接口允许的最高清（推荐）
python refetch_cover.py ./抖音素材 --best
python refetch_cover.py ./抖音素材 --best --dry-run     # 只看结论
python refetch_cover.py ./抖音素材 --best --match 03    # 只处理 03

# 先看每条都有哪些来源可选
python refetch_cover.py ./抖音素材 --list

# 指定来源（全部换成发布者封面原图 / 全部换成视频首帧）
python refetch_cover.py ./抖音素材 --source cover_original_scale
python refetch_cover.py ./抖音素材 --source origin_cover
```

> `cover_candidates` 里的 CDN 链接**带时效**。链接过期了要先重跑 `douyin_download.py`
> 或 `fetch_douyin.py --pretty` 刷新 `meta.json`，再来换封面。

### `title` 与 `raw_title` 的语义（做命名前必读）

- `raw_title` = 原始 `desc`，**原样带 `#话题` 与换行**，一个字不少。
- `title` = 第一个 `#话题` 之前的正文，已 strip。**若整条 desc 就是个话题词**（例如
  `desc="#乡村自信美"`），则取第一个非空分段 → `title="乡村自信美"`（不会带 `#`，也不会是空串）。
- 需要"完整原文"时永远读 `raw_title`；需要"短标题"时才读 `title`。
  超长标题（有的 desc 就是整段口播文案）**不要直接拿 `title` 当文件名**，先截断。

### 批量下载 + 可读命名：`batch_download_named.py`（推荐入口）

默认目录名 `<video_id>_<标题>` 只适合无需人工阅读的场景。想要"打开就能看懂"的素材库，
**直接用本脚本**，别再手写循环：

```bash
cd <本技能目录>/scripts/douyin

# 链接清单每行 "<序号> <链接>"（序号按你给的原文顺序，推荐）
python batch_download_named.py urls.txt -o ./抖音素材 --numbered

# 或每行一个链接，自动按出现顺序编号
python batch_download_named.py urls.txt -o ./抖音素材

# 每条一个子目录；自定义下载内容与标题上限
python batch_download_named.py urls.txt -o ./out --layout per-item --what video,audio,cover --title-max 24
```

**默认命名方案：`<序号>_<作者>_<标题>`**（`--scheme title` 可退成 `<序号>_<标题>`）。
默认每条落 5 个文件：`<名称>.mp4` · `<名称>_封面.jpg` · `<名称>_meta.json` ·
**`<名称>_逐字稿.txt` · `<名称>_连贯稿.txt`**（口播稿默认自动出，`--no-transcript` 关掉即可变回 3 个）；
加 `--what …,mp3` 再多一个 `<名称>.mp3`（音频直链优先，见上文「MP3 音轨」）。

它替你处理了两件手动很容易做错的事：

1. **一条下完立即改名** → 现在**不需要改名了**：`media.fetch_all(..., stem=...)` 直接
   以 `<序号>_<作者>_<标题>.*` 落盘，路径从生成那一刻就是对的，平铺互不覆盖。
2. **回写 `meta.json` 里 `local_files[*].path`** → 现在是**写入即正确**，
   不再需要 `fix_meta_paths()` 那种事后修正（旧实现要改 5 个固定名，任何新增产物类型忘记同步就会漏改）。

配套参数：`--numbered`（解析行首序号）· `--scheme`（`author-title` / `title`）·
`--layout`（`flat` / `per-item`）· `--title-max`（默认 30）· `--no-emoji-strip` ·
`--no-hd-cover`（关闭封面自动择优）· `--no-transcript`（关闭口播稿）·
`--path`（强制解析路径）· `--bitrate` · `--source`。

它还顺手做了第三件事：**每条重命名后自动跑一次封面择优**（等价于 `refetch_cover.py --best`），
把封面从接口默认的 360px 换成 `/obj/` 原图 —— 见上文「高清封面」。想保留 360p 就加 `--no-hd-cover`。

### 命名清理规则（实现集中在 `naming.py`，改前缀/后缀时照抄）

```
作者段  naming.clean_author()
  1. 去掉装饰性 emoji / 旗帜 / 变体选择符 / ZWJ（U+1F000-1FAFF、U+2600-27BF、
     U+2B00-2BFF、U+FE00-FE0F、U+200D、U+2190-21FF）
     例：'亮仔💗💗💗' → '亮仔'；'🇲🇲မီးလက်မေမေ🇨🇳' → 'မီးလက်မေမေ'
  2. 保留文字本体（缅甸文等非拉丁文字**不要**动）
  3. 换行/空白压平 → 替换非法字符 [\\/:*?"<>|] → _
  4. 清空则回落 'unknown'

标题段  naming.clean_title()
  1. 先按 '#' 切分取**第一个非空分段**
  2. 换行压平为空格
  3. 去尾部标点 [。.…] 与首尾 ，。！？；、,._
  4. 替换非法字符
  5. 超 --title-max（默认 30）字：按 ，。！？；、 与空格切段后**贪心累加**，不硬切
  6. 清空则回落 'untitled'（例：作者没写文案时 → `09_作者_untitled`）

目录/兜底短名  naming.safe_name()
  非法字符→_、空白→_、超 30 字硬截断（主命令落 `<video_id>_<标题>/` 用）
```

> 规则实现**只有一份**（`naming.py`）。重构前这套清洗在 `douyin_download.safe_name()`
> 与 `batch_download_named._flatten/_BAD` 里各存一份，改一处漏一处。

> **坑（已实测踩到，别再犯）**：标题段**绝不能**写 `re.sub(r"#\S*", "", s)`。
> 有的视频整条 `desc` 就是一个话题词（`desc="#乡村自信美"`），这样删会把标题整条吃掉，
> 文件名变 `untitled`。正确做法是**按 `#` 切分后取第一个非空分段**。
>
> 这个 bug 曾在本技能的两份解析实现里同时存在（`fetch_douyin.py` 的 `_normalize_aweme`、
> `fetch_via_browser.js`），已全部修掉。
> 改标题清洗逻辑时**两处都要同步**。

## 三级解析路径（脚本自动降级）

`fetch_douyin.py` 依次尝试，前一级失败自动降级，`_fetch_path` 会告诉你最终用了哪一级：

1. **direct API** — 用 cookie 直打 web `aweme/detail`。抖音现已强制 `a_bogus`/`msToken` 签名，裸请求通常 403，属"能用就用"。
2. **yt-dlp** — 命令行解析 + 页面直下兜底。
3. **浏览器兜底** — `fetch_via_browser.js`（Playwright + 本机 Chrome）**匿名**打开视频页，旁路监听 `aweme/v1/web/aweme/detail` 响应。**最稳的一级。**

> **反直觉但实测有效**：注入浏览器 cookie 反而更容易被判「会话劫持」而弹验证码中间页；匿名才正常。
> 因此 cookie 只是可选项，没有 cookie 也能跑通。

强制指定路径便于排障：`--path api|ytdlp|browser`。

## 下载行为细节

- 优先走 **CDN 无水印直链**（`video_url`），免签名免 cookie；下载后校验 mp4 文件头，挡掉误存的错误页/JSON
- 直链失败时退回 `yt-dlp` 打页面 URL
- **MP3 优先走音频直链 `audio_url`**（完整音轨、码率高），失败才从本地视频抽轨；
  是 mp3 且未指定码率时**零转码原样保存**（见上文「MP3 音轨」）
- WAV 由 `imageio-ffmpeg` 自带的静态 ffmpeg 从视频抽 16k 单声道，不依赖系统 ffmpeg；
  MP3 转码复用同一个 ffmpeg（该静态构建**自带 libmp3lame**，已实测）
- 图片以带 `Referer: https://www.douyin.com/` 的请求下载
- `DOUYIN_MAX_FILE_MB` 可设单文件体积上限（0 = 不限）

## 依赖

```bash
pip install -r scripts/douyin/requirements.txt        # requests / yt-dlp / imageio-ffmpeg
# 浏览器兜底还需（仅 Python 侧全失败时才启用）：
pip install playwright                          # 本机需有 Chrome，无需 playwright install 下内核
```

**口播稿额外只需要一枚 `GROQ_API_KEY`**，放在跨技能共享的 `~/.workbuddy/.secrets.json`
（`config.load_secret()` 负责找；也吃同名环境变量）。**没了它只是不出稿子，不影响下载。**
（这就是为什么它被设计成「锦上添花」而不是必需依赖。）

**先跑 `python douyin_download.py --selfcheck` 看齐备情况**，它按「缺了会怎样」分层报告：

| 依赖 | 缺了会怎样 |
|---|---|
| `requests` | **必需** —— 全部网络下载都停 |
| `ffmpeg`（`imageio-ffmpeg` 自带静态包即可） | **必需** —— `--what mp3,audio` 停；`--what video,cover` 不受影响。也是口播稿的音源兜底（有 mp3 时用不到）|
| `yt-dlp` | 仅影响「解析兜底」与「视频下载兜底」。CDN 直链 + 浏览器解析正常时**用不到**（本机实测就是没装的） |
| `node` + `playwright` | 仅影响浏览器兜底，即最难的那批链接 |

node 不在 PATH 时，脚本会自动回落到 `~/.workbuddy/binaries/node/versions/*/bin/node`，并把 `NODE_PATH` 指向 `~/.workbuddy/binaries/node/workspace/node_modules`。

> **沙箱 home 重写兼容**：WorkBuddy 托管环境会把 `$HOME` 重写成 `<app>/home`，此时 `Path.home()` 指不到真实 home。`scripts/douyin/config.py` 的 `home_candidates()` 会先取 passwd 数据库里的真实 home（`pwd.getpwuid(os.getuid()).pw_dir`），再补 `WORKBUDDY_HOME` / `$HOME` / `Path.home()` 兜底，逐个探测 `~/.workbuddy/...`。可用 `WORKBUDDY_HOME=/Users/xxx` 显式覆盖。

## 排障

403 / 验证码中间页 / 「Fresh cookies are needed」/ 直链过期 / 图文图片 403 等，见 `references/douyin-troubleshooting.md`。

口播稿相关：

| 现象 | 原因与对策 |
|---|---|
| 没出 `_逐字稿.txt` | 先看 `--selfcheck` 的 `asr-key`：没配 `GROQ_API_KEY` 会直接跳过（**不影响视频下载**）。再看 meta 的 `transcript.status` |
| `transcript.status = failed` | `transcript.error` 有原文。`HTTP 403 error code: 1010` = **Cloudflare 按 UA 拦**，`transcript.py` 已内置浏览器 UA，自写脚本必须补（别误判成 key 失效） |
| 稿子内容是繁体、没标点 | 说明走了基线版 —— 要么 `--single-pass` 没走 prompt，要么被幻觉防护退回了基线。看 `transcript.prompt_guard.reason` |
| 稿子出现音视频里根本没有的话 | **提示词幻觉**（纯音乐/纯笑声素材最容易触发）。本技能的防护是「两遍 + 相似度」，命中会在 `prompt_guard.reason` 写明并退回基线 |
| 只有语气词（`啊哈哈哈哈`） | 正常 —— 这类素材本来就没有口播，已标 `speech: false` 并在 `note` 里说明 |
| 逐字稿里全是 `- - - - -` | 正常 —— **纯音乐 / 音效素材**（无任何语气词），whisper 对非语音段会吐一连串 `-`。已标 `speech: false`，`note` 会写明「只有无意义占位符」。**别当成下载或转写失败**（11 号实测；两句 `note` 由 `make_one()` 按「段里有没有汉字」分叉） |

## 边界（不要越界）

- **口播转写到此为止**：只出口播稿（ASR + 作者自贴文案对照）。**不做**画面 OCR / 字幕轨抽取、
  画面理解、摘要、分类、入库归档。需要「逐帧校对烧录字幕」时用 `Andy-video-reader` 的
  `subtitle_track.py`（那是画面侧能力，本技能不持有）
- **不做**内容去重记账（去重属归档层）；本技能只保证重复调用落到同一目录、文件覆盖
- 仅供个人学习与素材备份用途，尊重创作者版权，勿二次分发

> 本技能从不修改已下好的音视频，只在元数据与新增文本产物上做增量 ——
> 发现某条素材「画面变了」先怀疑上游换源，不要怀疑本地被改写。

## 独立导出 / 复用到别的 WorkBuddy

本技能**零硬编码绝对路径**（只用 `Path(__file__).parent`；node / playwright 兜底用多候选 home 推导）、
**零跨技能 import**，所以**拷贝即用**：

> ⚠️ 唯一一处「跨技能协作」是密钥文件：口播稿要从 `~/.workbuddy/.secrets.json` 读
> `GROQ_API_KEY`（多个技能共用同一份，这也是项目的既有惯例）。**读不到只是跳过口播稿，
> 不会报错也不会拖累下载**（`config.load_secret()` 内置了多候选 home，兼容沙箱 `$HOME` 重写）。

```bash
# 用户级（跨项目可用）
cp -R Andy-media-download ~/.workbuddy/skills/
# 或项目级（仅当前项目）
cp -R Andy-media-download <项目>/.workbuddy/skills/
```

技能加载靠 `SKILL.md` frontmatter 的 `name` / `description`（agent 用它做发现与触发判据），
搬运时**不要动这两个字段**。

打包分发（对齐本机既有惯例）：

```bash
cd ~/.workbuddy/skills
zip -r Andy-media-download.zip Andy-media-download -x "*__pycache__*" "*.DS_Store" "*.pyc"
```

换机后第一条命令跑 `--selfcheck`，一眼看出缺什么、影响哪些功能，而不是等下载失败再猜。

## 维护提醒：解析层只有一份权威实现

解析层由本技能**独家持有**，共 2 个文件：

| 文件 | 负责 |
|---|---|
| `scripts/douyin/fetch_douyin.py` | API 路径 + `_normalize_aweme()` |
| `scripts/douyin/fetch_via_browser.js` | 浏览器兜底路径 |

改**标题/作者清洗、封面字段优先级、解析路径、字段契约**时，**这两处都要同步改**，
否则会出现"同一个链接不同路径给出不同 title / 不同封面"的诡异现象。
（历史上 `#乡村自信美` 被清成 `untitled`、封面错用首帧这两个 bug，都是两处同时存在的。）

**下载层已不再有重复**（2026-09-23 重构）：`media.py` 是唯一的来源链引擎，
`download.py` 只剩转发旧名字的兼容壳，不含业务逻辑；命名清洗集中在 `naming.py`。
