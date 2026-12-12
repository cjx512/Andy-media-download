> 来源：`Andy-douyin-download/references/troubleshooting.md`（2026-10-01 合并进 Andy-media-download）

# Andy-douyin-download 排障速查

## 1. 解析 403 —— 先怀疑签名，不是 cookie

抖音 web `aweme/detail` 接口强制校验 `a_bogus` + `msToken` 签名。裸 `requests` 必然 403。

| 现象 | 真因 | 处理 |
|---|---|---|
| direct API `403` | 没有 `a_bogus` 签名 | 交给下一级（yt-dlp / 浏览器），别反复换 cookie |
| yt-dlp `HTTP Error 403` → `Fresh cookies (not necessarily logged in) are needed` | 拿不到带签名的 detail JSON，**报错信息误导** | 同上，别把这句话当真去导 cookie |
| 页面正文是 `_$jsvmprt` 或标题「验证码中间页」 | 命中风控挑战 | 见第 2 节 |

快速判定实际用了哪一级：看 `meta.json` 的 `_fetch_path`（`api` / `yt-dlp` / `browser`），
或在命令里加 `--path browser` 强制走浏览器兜底。

## 2. 浏览器兜底（首选排障动作）

```bash
python fetch_douyin.py "<链接>" --path browser --pretty
```

`fetch_via_browser.js` 用 Playwright + 本机 Chrome（`channel: 'chrome'`）**匿名**打开页面，
旁路监听 `aweme/v1/web/aweme/detail` 响应拿到完整 `aweme_detail`；失败时退回 SSR 的 `RENDER_DATA`。

- **反直觉但实测有效：注入浏览器 cookie 反而触发「验证码中间页」（会话劫持风控），匿名才正常。**
  所以本脚本刻意不写 cookie——不要"顺手帮忙"把它补上。
- 不需要 `playwright install` 下载内核，直接复用本机 Chrome 即可。
- 有头调试：`DOUYIN_HEADLESS=0 python …`（能肉眼看到卡在哪一步）。
- 超时调整：`DOUYIN_PW_TIMEOUT=60000`（毫秒）。

**环境自检：**

```bash
node -v && npm ls playwright            # 或 python -c "import playwright"（Python 版）
ls ~/.workbuddy/binaries/node/workspace/node_modules | grep playwright
```

node 不在 PATH 时脚本会自动回落；`NODE_PATH` 由 `config.node_module_path()` 拼好传给子进程。

## 3. 直链下载 403 / 拿到的是错误页

抖音 CDN 直链**必须带 `Referer: https://www.douyin.com/`**，且 URL 带时效签名（`x-expires` / `l=` 参数）。

- `download.py` 已默认带上 Referer（见 `config.CDN_HEADERS`），并校验 mp4 文件头挡掉错误页。
- **URL 会过期**：解析拿到直链后应尽快下载（阈值提醒见 `config.URL_TTL_HINT_HOURS`）。
  隔太久再下会 403，重新跑一次解析即可拿到新直链。
- 直链失败会自动退回 `yt-dlp` 打页面 URL（在能过风控的环境下有效）。

## 4. 图文笔记（`/note/`）图片 403

图片直链同样要求 Referer。`download.py` 用 `config.CDN_HEADERS` 统一下载；
若大面积失败，先确认 `is_note=true` 且 `images` 非空（`--json-only` 可先看）。

## 5. 音频抽取失败

`download.py` 的 `find_ffmpeg()` 优先用 `imageio-ffmpeg` 自带的静态二进制，
没有再退回系统 `ffmpeg`。两者都没有时：

```bash
pip install imageio-ffmpeg
```

## 6. 短链解析不出 aweme_id

`v.douyin.com/xxx` 需要跟随 302 拿到 `www.douyin.com/video/<id>`。
若渠道把短链换成了别的形态，直接传完整页面 URL 亦可（脚本用 `/(?:video|note)/(\d+)` 提取 id）。

## 7. 输出目录约定

- 默认根：`./douyin_downloads/`，可用 `DOUYIN_OUT_ROOT` 覆盖
- 单条目录：`<video_id>_<标题前 30 字>`，标题里的非法字符会被替换成 `_`
- 重复下载同一条 → 落到同一目录、文件覆盖（**本技能不做去重记账**，去重属归档层）
