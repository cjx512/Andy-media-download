#!/usr/bin/env node
/**
 * fetch_via_browser.js — 无 cookie 浏览器兜底解析（Playwright + 本机 Chrome）
 *
 * 为什么需要它：
 *   抖音 web aweme/detail 接口现在强制校验 a_bogus/msToken 签名，裸 requests 必 403；
 *   yt-dlp 同样因为拿不到带签名的 web detail JSON 而报 "Fresh cookies are needed"。
 *   实测发现：**带浏览器 cookie 反而更容易被判为会话劫持、直接弹验证码中间页**，
 *   而匿名（不带任何 cookie）的真实 Chrome 能正常渲染视频页并自行完成签名请求。
 *   所以这里刻意不注入 cookie。
 *
 * 用法：
 *   node fetch_via_browser.js "<分享链接或 https://www.douyin.com/video/<id>>"
 *
 * 输出（stdout，单行 JSON，字段与 fetch_douyin.py 的 API 路径对齐）：
 *   { video_id, title, raw_title, author, description, publish_time, duration,
 *     video_url, audio_url, thumbnail, is_note, images, source_url, stats, author_fans,
 *     author_uid, _fetch_path:"browser" }
 *
 * 环境变量：
 *   DOUYIN_HEADLESS=0   → 有头模式（默认 headless）
 *   DOUYIN_PW_TIMEOUT   → 单页等待上限，毫秒（默认 45000）
 */
let chromium;
try {
  ({ chromium } = require('playwright'));
} catch (e) {
  console.error('playwright 未安装，跳过浏览器兜底');
  process.exit(3);
}

const input = (process.argv[2] || '').trim();
if (!input) {
  console.error('用法: node fetch_via_browser.js "<分享链接|douyin 页面 URL>"');
  process.exit(1);
}

const HEADLESS = process.env.DOUYIN_HEADLESS !== '0';
const WAIT = parseInt(process.env.DOUYIN_PW_TIMEOUT || '45000', 10);
const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 ' +
  '(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36';

function firstUrl(d) {
  return ((d || {}).url_list || [])[0] || '';
}

function normalize(det) {
  const v = det.video || {};
  const a = det.author || {};
  const images = [];
  for (const im of det.images || []) {
    const u = firstUrl(im);
    if (u) images.push(u);
  }
  let videoUrl = '';
  for (const key of ['play_addr', 'play_addr_h264']) {
    const u = firstUrl(v[key]);
    if (u) { videoUrl = u.replace('playwm', 'play'); break; }
  }
  let audioUrl = '';
  for (const key of ['play_url', 'play_url_h264']) {
    const u = firstUrl((det.music || {})[key]);
    if (u) { audioUrl = u; break; }
  }
  const ct = det.create_time || 0;
  const publish = ct ? new Date(ct * 1000).toISOString().slice(0, 10) : '';
  const desc = det.desc || '';
  // 标题 = 第一个 #话题 之前的正文；正文为空时（整条 desc 就是话题词，
  // 如 desc='#乡村自信美'）退到第一个非空分段，避免 title 带 '#' 前缀。
  const parts = desc.split('#').map(s => s.trim()).filter(Boolean);
  return {
    video_id: String(det.aweme_id || ''),
    title: parts[0] || desc.trim(),
    raw_title: desc,
    author: a.nickname || '',
    author_uid: String(a.uid || ''),
    author_douyin_id: a.unique_id || a.short_id || '',
    author_fans: a.follower_count,
    description: desc,
    publish_time: publish,
    duration: det.duration || 0,
    duration_s: det.duration ? Math.round((det.duration / 1000) * 100) / 100 : 0,
    video_url: images.length ? '' : videoUrl,
    audio_url: audioUrl,
    // 封面优先级：cover_original_scale（发布者上传的封面原图，**就是作者主页/信息流
    // 网格上显示的那张**）> cover（裁剪版）> origin_cover（视频首帧，没有标题字）
    // > dynamic_cover（动态封面 .webp）。
    thumbnail: firstUrl(v.cover_original_scale) || firstUrl(v.cover) ||
      firstUrl(v.origin_cover) || firstUrl(v.dynamic_cover),
    // 各来源都留一份，便于排障与挑选
    cover_candidates: {
      cover_original_scale: firstUrl(v.cover_original_scale),
      cover: firstUrl(v.cover),
      origin_cover: firstUrl(v.origin_cover),
      dynamic_cover: firstUrl(v.dynamic_cover),
      gaussian_cover: firstUrl(v.gaussian_cover),
    },
    is_note: images.length > 0,
    images,
    stats: {
      digg_count: (det.statistics || {}).digg_count,
      comment_count: (det.statistics || {}).comment_count,
      share_count: (det.statistics || {}).share_count,
      collect_count: (det.statistics || {}).collect_count,
    },
    _fetch_path: 'browser',
  };
}

(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: HEADLESS,
    args: ['--disable-blink-features=AutomationControlled', '--lang=zh-CN'],
  });
  // 关键：不注入任何 cookie（匿名更不容易触发风控）
  const ctx = await browser.newContext({
    userAgent: UA,
    viewport: { width: 1440, height: 900 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
  });
  const page = await ctx.newPage();

  const hits = [];
  page.on('response', async (res) => {
    if (!/aweme\/v1\/web\/aweme\/detail/.test(res.url())) return;
    try {
      const body = await res.text();
      if (body && body.length > 200) hits.push(body);
    } catch (e) { /* ignore */ }
  });

  await page.goto(input, { waitUntil: 'domcontentloaded', timeout: WAIT }).catch(() => {});
  await page.waitForTimeout(6000);

  let det = null;

  // 1) 优先从详情接口响应里取（字段最全）
  for (const body of hits) {
    try {
      const j = JSON.parse(body);
      if (j && j.aweme_detail) { det = j.aweme_detail; break; }
    } catch (e) { /* ignore */ }
  }

  // 2) 退回 SSR 的 RENDER_DATA
  if (!det) {
    const render = await page.evaluate(() => {
      const el = document.querySelector('script#RENDER_DATA');
      return el ? el.textContent : '';
    }).catch(() => '');
    if (render) {
      try {
        const j = JSON.parse(decodeURIComponent(render));
        const app = j.app || {};
        for (const k of Object.keys(app)) {
          const val = app[k];
          const cand = (val && (val.awemeDetail || (val.videoInfoRes && val.videoInfoRes.aweme_detail)));
          if (cand) { det = cand; break; }
        }
      } catch (e) { /* ignore */ }
    }
  }

  if (!det) {
    const title = await page.title().catch(() => '');
    console.error('浏览器兜底失败：未取到 aweme_detail（页面标题: ' + title + '）');
    await browser.close();
    process.exit(4);
  }

  const meta = normalize(det);
  const m = (input.match(/\/(?:video|note)\/(\d+)/) || [])[1] || meta.video_id;
  if (m) meta.video_id = String(m);
  meta.source_url = 'https://www.douyin.com/' + (meta.is_note ? 'note/' : 'video/') + meta.video_id;

  // 封面落盘（缓存目录由调用方决定；这里只回传 URL）
  console.log(JSON.stringify(meta));
  await browser.close();
})();
