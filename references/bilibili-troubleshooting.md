> 来源：`Andy-bili-download/references/troubleshooting.md`（2026-10-01 合并进 Andy-media-download）

# 排障手册

按「现象 → 原因 → 怎么办」组织。所有结论都来自本机实测，不是推测。

---

## 只能下到 480P / `--quality 4k` 没生效

**原因**：B 站按登录态决定实际返回哪些流，请求 qn 只是"上限"。实测匿名请求
`qn=127 / 120 / 112 / 80` 全部只返回 `id ∈ {16, 32}`（360P / 480P）。

**确认**：看 `meta.json` 的 `_quality_name` 与 `_video_resolution`；
`_accept_quality` 里那串 `[112, 80, 64, 32, 16]` 是账号**理论**可选，不代表真给。

**怎么办**：
1. `--selfcheck` 看 `logged_in` 字段
2. 给 cookie：`--cookie "SESSDATA=xxx"` 或 `export BILI_COOKIE="SESSDATA=xxx"`
   （Chrome → F12 → Application → Cookies → bilibili.com → 复制 SESSDATA）
3. 或直接 `--path ytdlp`（yt-dlp 能自己读浏览器登录态）
4. 大会员专享画质需要对应等级的账号，脚本不绕过任何权限校验

---

## 接口 412 Precondition Failed

**原因**：B 站风控。常见于直接裸请求、没有 `buvid3`、或短时间高频请求。

**怎么办**：
- 脚本已自动向 `x/frontend/finger/spi` 申请 `buvid3` 并缓存到 `~/.cache/andy-bili-download/buvid.json`，
  一般不会出现
- 若仍 412：换 UA（`export BILI_UA="..."`）、降低并发、加 cookie
- UP 主作品列表接口（`x/space/wbi/arc/search`）风控最严，**未登录基本必 412**。
  所以本技能不做「UP 主全部视频」展开 —— 要批量请用链接清单，或 `yt-dlp "https://space.bilibili.com/<uid>/video"`
  （后者能自己处理登录态）

---

## 视频流 403 / 下载下来是 HTML 或 JSON

**原因**：DASH 流 URL 带签名与时效，且**必须带 Referer**。

**怎么办**：
- 脚本已在 `bili_api.http_download` 里固定带 `Referer: https://www.bilibili.com/` 与桌面 UA，正常不会触发
- 若自己改代码或用 curl 复现，务必带上这两个头
- 流 URL **带时效**（若干小时），拿 `meta.json` 里的旧 URL 重下会过期 —— 重跑解析即可刷新
- 下载后脚本会校验 mp4 文件头（`ftyp`/`moov`/`styp`），挡掉误存的错误页，报错信息是
  「视频流文件头异常（可能是错误页），已中止」

---

## 「合并失败：Unable to find a suitable output format」

**原因**：ffmpeg 靠**文件后缀**猜封装格式。临时文件若命名为 `video.mp4.tmp`，它认不出来。

**怎么办**：已修 —— 现在用隐藏文件名 `.video.mp4`（后缀保留）。别再改回 `.tmp` 后缀。

---

## 合并很慢 / 卡住

**原因**：`-c copy` 直拷失败时会退回重编码（libx264），长视频会慢。

**什么时候会退回**：部分 `av01` / `hev1` 流直拷进 mp4 会失败。

**怎么办**：`--codec avc1`（默认就是）能最大限度走直拷；确认 `meta.json` 的 `_codec`
是不是 `av01`/`hev1`。直拷一条 3 分钟视频应在 1~2 秒内完成。

---

## 弹幕是空的 / 抓不全

- 弹幕接口返回 **protobuf**，不是 XML。若你自己在别处写了解析代码拿到乱码，是没解 proto
- `x/v1/dm/list.so`（旧接口）已基本废弃，返回空；必须用 `x/v2/dm/web/seg.so`
- 每 6 分钟一段，`fetch_danmaku()` 自动翻页到空为止（上限 32 段 ≈ 3 小时）。
  超长视频（如直播回放）可能截断，届时调大 `max_segments`
- 有些视频确实关了弹幕，`--what danmaku` 会报「该视频没有弹幕」

---

## 没有字幕文件

**现实**：抽测 60 个热门视频无一有字幕轨。B 站字幕覆盖率很低。

脚本会明确报「该视频没有字幕轨（UP 主未上传）」并写进 `download_errors`，
**不是 bug**。要做字幕请用转写技能从音频生成。

---

## 多 P 只下了一集 / 想下指定几集

- 默认下链接上 `?p=N` 那一集，没有则 P1
- `--pages all` 下全部（落 `P1/`、`P2/` 子目录）
- `--pages 1,3-5` 指定范围
- 批量清单里每条可以各自带 `?p=N`

---

## `无法从输入中识别 BV 号 / av 号`

**原因**：输入既不是链接也不是 BV/av 号，或短链重定向没跟上。

**怎么办**：
- 分享文案可以直接喂（脚本用正则捞第一条 URL），例如
  `【超好看】 https://b23.tv/xxxx 快来看`
- `b23.tv` / `bili2233.cn` 短链会自动跟随重定向；若网络受限跟不到，手动展开成完整链接
- 番剧/影视（`bangumi/media/md…`）与播单/收藏夹**不在本技能范围内**，请直接用 yt-dlp

---

## yt-dlp 兜底路径产物是两个文件（`.mp4` + `.m4a`）没合并

**原因**：yt-dlp 找不到 ffmpeg 时会分别落视频流和音频流。

**怎么办**：已修 —— 现在显式传 `--ffmpeg-location`（指向 `config.ffmpeg_exe()`）
与 `--merge-output-format mp4`。若仍分离，说明本机 ffmpeg 缺失，装 `imageio-ffmpeg` 即可。

---

## 想限制单文件体积 / 调超时重试

```bash
export BILI_MAX_FILE_MB=500    # 单文件上限，超出报错（0 = 不限）
export BILI_TIMEOUT=60         # 单次请求超时
export BILI_RETRY=5            # 重试次数
export BILI_OUT_ROOT=/Volumes/素材/bili
export BILI_MP3_BITRATE=192    # 固定 MP3 码率（默认 auto）
```

---

## 沙箱 / 托管环境下 home 被重写

WorkBuddy 托管环境会把 `$HOME` 重写成 app 内目录，导致 `Path.home()` 指不到真实 home。
`bili_api._runtime_dir()` 依次尝试 `~/.cache/andy-bili-download` 与技能目录下 `.runtime/`，
都失败就退到内存（只是不缓存 buvid3，不影响功能）。
