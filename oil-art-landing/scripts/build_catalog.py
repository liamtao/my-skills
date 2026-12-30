#!/usr/bin/env python3
"""从 assets/previews/index.json 生成离线的全部风格总览页 assets/previews/catalog.html。

用法：
    python3 <oil-art-landing>/scripts/build_catalog.py            # 重新生成
    python3 <oil-art-landing>/scripts/build_catalog.py --check    # 只检查总览页是否与 index.json 一致

总览页随 Skill 一起发布，用户直接用浏览器打开即可，不联网、不消耗积分。
外观沿用 oil-ui-pro 的风格对比页（Style Explorer）：同一套配色、字体与动效曲线。
字体与标志内联进页面（本地文件打开时浏览器不允许跨文件加载字体）；预览图按相对路径引用。
新增或修改风格后重新生成；发版前的测试会检查二者一致。
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter
import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREVIEWS = ROOT / "assets" / "previews"
INDEX = PREVIEWS / "index.json"
OUTPUT = PREVIEWS / "catalog.html"
SHELL = ROOT / "assets" / "catalog"
FONT = SHELL / "InstrumentSerif-Regular.ttf"
LOGO = SHELL / "logo.png"
PREVIEW_SIZE = (1120, 700)

# 分组顺序与中英文名称；index.json 里出现未登记的分组时生成失败，避免页面漏掉风格。
GROUPS = {
    "nature-organic": ("自然有机", "Nature"),
    "darkroom-optics": ("暗房光学", "Darkroom"),
    "print-architecture": ("版画建筑", "Print"),
    "hardware-still-life": ("硬件静物", "Still life"),
    "mobile-app": ("移动 App", "Mobile"),
}

STYLE = """
@font-face{font-family:"Instrument Serif";src:url("__FONT__") format("truetype");font-weight:400;font-style:normal;font-display:block}
:root{--canvas:#faf8f1;--well:#eeeee5;--line:#dcded3;--line-2:#c2c9bc;--text:#303c35;--soft:#606b60;--faint:#676e65;--ink:#303c35;--accent:#435a47;--chip:#e8eddf;
--sans:-apple-system,BlinkMacSystemFont,"Inter","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;--mono:ui-monospace,"SF Mono","JetBrains Mono",Menlo,Consolas,monospace;--brand:"Instrument Serif",Georgia,serif;
--snap:cubic-bezier(.2,.9,.25,1.04);--glide:cubic-bezier(.2,.8,.2,1);--exit:cubic-bezier(.4,0,1,1);--bar-h:68px;
color-scheme:light;font-family:var(--sans);color:var(--text);background:var(--canvas);-webkit-font-smoothing:antialiased;font-synthesis:none;font-variant-numeric:tabular-nums}
@supports (transition-timing-function:linear(0,1)){:root{
--snap:linear(0,.058,.186,.339,.491,.626,.739,.827,.893,.941,.973,.994,1.005,1.011,1.013,1.013,1.012,1.01,1.008,1.006,1);
--glide:linear(0,.028,.097,.186,.286,.384,.48,.565,.644,.71,.768,.816,.856,.889,.915,.936,.952,.965,.975,.983,.989,.993,.996,.998,.999,1)}}
*{box-sizing:border-box}
html.locked{overflow:hidden}
body{margin:0;min-width:320px;background:var(--canvas)}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer}
:focus-visible{outline:2px solid var(--accent);outline-offset:3px;border-radius:4px}
.bar{position:sticky;top:0;z-index:5;height:var(--bar-h);display:flex;align-items:center;gap:16px;padding:0 32px;background:color-mix(in srgb,var(--canvas) 88%,transparent);backdrop-filter:saturate(1.2) blur(10px);-webkit-backdrop-filter:saturate(1.2) blur(10px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;flex:none;color:var(--ink)}
.brand img{width:30px;height:30px}
.wordmark{font-family:var(--brand);font-size:30px;line-height:1;letter-spacing:-.01em}
.pro-badge{align-self:center;padding:4px 6px;border-radius:3px;background:var(--chip);color:var(--accent);font-size:11px;font-weight:600;line-height:1;letter-spacing:.08em}
.crumb{display:flex;align-items:center;gap:16px;color:var(--soft);font-size:14px;white-space:nowrap}
.crumb::before{content:"";width:1px;height:20px;background:var(--line-2)}
.seg{position:relative;display:flex;margin-left:auto;padding:2px;border-radius:5px;background:var(--well);overflow-x:auto;scrollbar-width:none}
.seg::-webkit-scrollbar{display:none}
.seg button{position:relative;z-index:1;font-size:13px;line-height:1.5;padding:5px 12px;border-radius:4px;color:var(--soft);white-space:nowrap;transition:color .2s}
.seg button[aria-pressed="true"]{color:var(--ink)}
.seg .count{margin-left:6px;font-family:var(--mono);font-size:11px;color:var(--faint)}
.seg-thumb{position:absolute;z-index:0;top:2px;bottom:2px;left:0;width:0;border-radius:4px;background:var(--canvas);box-shadow:0 1px 2px #0000001a,0 0 0 1px #00000008;transition:transform 330ms var(--snap),width 330ms var(--snap)}
.intro{max-width:1360px;margin:0 auto;padding:56px 32px 28px;display:flex;align-items:end;justify-content:space-between;gap:32px;flex-wrap:wrap}
.intro h1{margin:0;font-family:var(--brand);font-weight:400;font-size:clamp(40px,5.2vw,64px);line-height:1;letter-spacing:-.015em;color:var(--ink)}
.intro p{margin:0;max-width:440px;color:var(--soft);font-size:15px;line-height:1.65}
.grid{max-width:1360px;margin:0 auto;padding:4px 32px 96px;display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,360px),1fr));gap:44px 28px}
.card{display:block;text-align:left;animation:rise .7s var(--glide) both;animation-delay:calc(var(--i,0) * 60ms + 60ms)}
.card[hidden]{display:none}
.frame{position:relative;display:block;overflow:hidden;border-radius:6px;background:var(--well);aspect-ratio:1120/700;box-shadow:0 0 0 1px #00000014,0 24px 48px -30px #00000040;transition:box-shadow .3s,transform .45s var(--glide)}
.frame img{display:block;width:100%;height:100%;object-fit:cover;transition:transform .7s var(--glide)}
.card:hover .frame{transform:translateY(-4px);box-shadow:0 0 0 1px #0000001c,0 34px 60px -32px #00000059}
.card:hover .frame img{transform:scale(1.025)}
.caption{display:flex;align-items:baseline;gap:12px;margin-top:16px;min-width:0}
.num{flex:none;font-family:var(--mono);font-size:12px;color:var(--faint)}
.name{flex:none;font-family:var(--brand);font-size:28px;line-height:1;color:var(--ink)}
.medium{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--soft);font-size:14px}
@keyframes rise{from{opacity:0;transform:translateY(16px)}}
.stage{position:fixed;inset:0;width:100vw;height:100dvh;max-width:none;max-height:none;margin:0;padding:0;border:0;background:transparent;color:var(--text);overflow:hidden}
.stage::backdrop{background:transparent}
.veil{position:absolute;inset:0;background:var(--canvas)}
.stage-bar{position:absolute;z-index:2;top:0;left:0;right:0;height:var(--bar-h);display:flex;align-items:center;gap:14px;padding:0 32px}
.counter{font-family:var(--mono);font-size:12px;color:var(--faint)}
.stage-bar .spacer{flex:1}
.icon{width:38px;height:38px;display:grid;place-items:center;border-radius:6px;border:1px solid var(--line);background:var(--canvas);color:var(--ink);transition:background .2s,border-color .2s,transform .3s var(--snap)}
.icon:hover{background:var(--well);border-color:var(--line-2)}
.icon:active{transform:scale(.94)}
.icon svg{width:16px;height:16px}
.stage-body{position:absolute;inset:var(--bar-h) 0 0 0;display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:48px;align-items:center;padding:12px 32px 40px}
.hero{position:relative;margin:0;align-self:center;justify-self:center;width:min(100%,calc((100dvh - var(--bar-h) - 52px) * 1.6))}
.hero img{display:block;width:100%;height:auto;aspect-ratio:1120/700;border-radius:8px;box-shadow:0 0 0 1px #00000014,0 40px 80px -40px #00000066;transform-origin:0 0;will-change:transform}
.info{display:grid;gap:22px;align-content:center}
.info .kicker{margin:0;font-family:var(--mono);font-size:12px;color:var(--faint);letter-spacing:.02em}
.info h2{margin:-6px 0 0;font-family:var(--brand);font-weight:400;font-size:64px;line-height:.95;letter-spacing:-.015em;color:var(--ink)}
.info .lead{margin:0;font-size:17px;line-height:1.55;color:var(--text)}
.facts{margin:0;display:grid;gap:14px;padding-top:20px;border-top:1px solid var(--line)}
.facts div{display:grid;gap:4px}
.facts dt{font-size:12px;color:var(--faint)}
.facts dd{margin:0;font-size:14px;line-height:1.55}
.palette{display:flex;gap:8px;flex-wrap:wrap}
.palette span{display:inline-flex;align-items:center;gap:6px;font-family:var(--mono);font-size:12px;color:var(--soft)}
.palette i{width:16px;height:16px;border-radius:3px;box-shadow:inset 0 0 0 1px #00000014}
.choose{justify-self:start;display:inline-flex;align-items:center;gap:8px;padding:11px 20px;border-radius:6px;background:var(--ink);color:#faf8f1;font-size:15px;font-weight:500;transition:transform .3s var(--snap),background .2s}
.choose:hover{background:#26302a}
.choose:active{transform:scale(.97)}
.status{min-height:1.5em;margin:-10px 0 0;font-size:13px;color:var(--accent)}
.reveal>*{opacity:0;transform:translateY(10px)}
.reveal.in>*{opacity:1;transform:none;transition:opacity .5s var(--glide),transform .6s var(--glide);transition-delay:calc(var(--d,0) * 45ms + 140ms)}
@media (max-width:1000px){.stage-body{grid-template-columns:1fr;align-content:start;gap:24px;overflow-y:auto;padding-bottom:48px}.hero{width:100%}.info h2{font-size:48px}}
@media (max-width:760px){.bar{padding:0 16px;gap:12px}.crumb,.wordmark{display:none}.intro,.grid{padding-left:16px;padding-right:16px}.intro{padding-top:36px}.stage-bar,.stage-body{padding-left:16px;padding-right:16px}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation-duration:1ms!important;transition-duration:1ms!important;animation-delay:0ms!important}}
"""

SCRIPT = r"""
const zh = (navigator.language || '').toLowerCase().startsWith('zh');
document.documentElement.lang = zh ? 'zh-CN' : 'en';
for (const el of document.querySelectorAll('[data-zh]')) el.textContent = zh ? el.dataset.zh : el.dataset.en;
const STYLES = JSON.parse(document.getElementById('styles').textContent);
const still = matchMedia('(prefers-reduced-motion: reduce)');
const GLIDE = getComputedStyle(document.documentElement).getPropertyValue('--glide').trim() || 'cubic-bezier(.2,.8,.2,1)';
const cards = [...document.querySelectorAll('.card')];
const byId = new Map(cards.map(card => [card.dataset.id, card]));
const visible = () => cards.filter(card => !card.hidden);
const ms = (value) => still.matches ? 1 : value;

// 分组筛选：指示条滑到选中项；离开的卡片先淡出，原本就在屏幕上的卡片滑到新位置，
// 从屏幕外来的卡片原地依次浮现（不从远处飞过整页，避免中途出现空白）。
const seg = document.querySelector('.seg'), thumb = seg.querySelector('.seg-thumb');
const placeThumb = (button, animate = true) => {
  if (!animate) thumb.style.transition = 'none';
  thumb.style.width = `${button.offsetWidth}px`;
  thumb.style.transform = `translateX(${button.offsetLeft - 2}px)`;
  if (!animate) requestAnimationFrame(() => thumb.style.transition = '');
};
placeThumb(seg.querySelector('[aria-pressed="true"]'), false);
addEventListener('resize', () => placeThumb(seg.querySelector('[aria-pressed="true"]'), false));
const onScreen = (rect) => rect && rect.bottom > 0 && rect.top < innerHeight;
let filtering = false;
for (const button of seg.querySelectorAll('button')) button.addEventListener('click', async () => {
  if (filtering || button.getAttribute('aria-pressed') === 'true') return;
  filtering = true;
  for (const other of seg.querySelectorAll('button')) other.setAttribute('aria-pressed', String(other === button));
  placeThumb(button);
  const keep = (card) => button.dataset.group === 'all' || card.dataset.group === button.dataset.group;
  const before = new Map(visible().map(card => [card, card.getBoundingClientRect()]));
  const leaving = visible().filter(card => !keep(card) && onScreen(before.get(card)));
  const fades = leaving.map(card => card.animate([{ opacity: 1 }, { opacity: 0, transform: 'scale(.985)' }], { duration: ms(170), easing: 'cubic-bezier(.4,0,1,1)', fill: 'forwards' }));
  await Promise.all(fades.map(a => a.finished.catch(() => {})));
  for (const card of cards) { card.hidden = !keep(card); card.style.animation = 'none'; }
  fades.forEach(a => a.cancel());
  let arriving = 0;
  for (const card of visible()) {
    const from = before.get(card), to = card.getBoundingClientRect();
    if (!onScreen(to)) continue;
    if (onScreen(from)) card.animate([{ transform: `translate(${from.left - to.left}px, ${from.top - to.top}px)` }, { transform: 'none' }], { duration: ms(560), easing: GLIDE });
    else card.animate([{ opacity: 0, transform: 'translateY(18px)' }, { opacity: 1, transform: 'none' }], { duration: ms(560), easing: GLIDE, delay: ms(Math.min(arriving++, 8) * 55), fill: 'backwards' });
  }
  filtering = false;
});

// 一镜到底：卡片里的图从原位置连续飞到详情大图，关闭时飞回原卡片；上一套、下一套在详情里连续切换。
const stage = document.querySelector('.stage'), veil = stage.querySelector('.veil'), hero = stage.querySelector('.hero img');
const info = stage.querySelector('.info'), bar = stage.querySelector('.stage-bar'), status = stage.querySelector('.status');
let current = null, busy = false;
const field = (name) => stage.querySelector(`[data-field="${name}"]`);
function fill(id) {
  const style = STYLES[id];
  hero.src = style.preview;
  hero.alt = `${style.brand} — ${style.medium}`;
  field('kicker').textContent = `${style.id} · ${zh ? style.group_zh : style.group_en}`;
  field('brand').textContent = style.brand;
  field('medium').textContent = style.medium;
  field('typography').textContent = style.typography;
  field('domains').textContent = style.domains;
  field('palette').replaceChildren(...style.palette.map(color => { const s = document.createElement('span'); const i = document.createElement('i'); i.style.background = color; s.append(i, color); return s; }));
  const list = visible(), index = list.indexOf(byId.get(id));
  stage.querySelector('.counter').textContent = `${String(index + 1).padStart(2, '0')} / ${String(list.length).padStart(2, '0')}`;
  status.textContent = '';
}
function flight(fromRect, toRect) {
  const sx = fromRect.width / toRect.width;
  return `translate(${fromRect.left - toRect.left}px, ${fromRect.top - toRect.top}px) scale(${sx})`;
}
async function open(card) {
  if (busy) return; busy = true;
  current = card;
  const source = card.querySelector('.frame img'), from = source.getBoundingClientRect();
  fill(card.dataset.id);
  document.documentElement.classList.add('locked');
  stage.showModal();
  await hero.decode().catch(() => {});
  const to = hero.getBoundingClientRect();
  source.style.visibility = 'hidden';
  info.classList.remove('in');
  veil.animate([{ opacity: 0 }, { opacity: 1 }], { duration: ms(420), easing: GLIDE, fill: 'both' });
  bar.animate([{ opacity: 0 }, { opacity: 1 }], { duration: ms(360), delay: ms(180), easing: GLIDE, fill: 'both' });
  const flying = hero.animate([{ transform: flight(from, to), borderRadius: `${6 / (from.width / to.width)}px` }, { transform: 'none', borderRadius: '8px' }], { duration: ms(640), easing: GLIDE });
  requestAnimationFrame(() => info.classList.add('in'));
  await flying.finished.catch(() => {});
  stage.querySelector('.choose').focus({ preventScroll: true });
  busy = false;
}
async function close() {
  if (busy || !stage.open) return; busy = true;
  const card = current, source = card.querySelector('.frame img');
  card.scrollIntoView({ block: 'nearest' });
  const to = source.getBoundingClientRect(), from = hero.getBoundingClientRect();
  info.classList.remove('in');
  bar.animate([{ opacity: 1 }, { opacity: 0 }], { duration: ms(200), easing: 'ease-out', fill: 'both' });
  veil.animate([{ opacity: 1 }, { opacity: 0 }], { duration: ms(520), delay: ms(60), easing: GLIDE, fill: 'both' });
  const flying = hero.animate([{ transform: 'none', borderRadius: '8px' }, { transform: flight(to, from), borderRadius: `${6 / (to.width / from.width)}px` }], { duration: ms(560), easing: GLIDE, fill: 'forwards' });
  await flying.finished.catch(() => {});
  source.style.visibility = '';
  stage.close();
  flying.cancel();
  document.documentElement.classList.remove('locked');
  card.focus({ preventScroll: true });
  busy = false;
}
async function step(direction) {
  if (busy || !stage.open) return; busy = true;
  const list = visible(), next = list[(list.indexOf(current) + direction + list.length) % list.length];
  const out = [hero.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: `translateX(${-28 * direction}px)` }], { duration: ms(200), easing: 'ease-in', fill: 'forwards' })];
  info.classList.remove('in');
  await Promise.all(out.map(a => a.finished.catch(() => {})));
  current.querySelector('.frame img').style.visibility = '';
  current = next;
  current.querySelector('.frame img').style.visibility = 'hidden';
  current.scrollIntoView({ block: 'center' });
  fill(next.dataset.id);
  await hero.decode().catch(() => {});
  out.forEach(a => a.cancel());
  hero.animate([{ opacity: 0, transform: `translateX(${36 * direction}px)` }, { opacity: 1, transform: 'none' }], { duration: ms(460), easing: GLIDE });
  requestAnimationFrame(() => info.classList.add('in'));
  busy = false;
}
for (const card of cards) card.addEventListener('click', () => open(card));
stage.addEventListener('cancel', (event) => { event.preventDefault(); close(); });
stage.querySelector('.close').addEventListener('click', close);
stage.querySelector('.prev').addEventListener('click', () => step(-1));
stage.querySelector('.next').addEventListener('click', () => step(1));
stage.addEventListener('keydown', (event) => {
  if (event.key === 'ArrowRight') { event.preventDefault(); step(1); }
  if (event.key === 'ArrowLeft') { event.preventDefault(); step(-1); }
});
stage.querySelector('.choose').addEventListener('click', async () => {
  const style = STYLES[current.dataset.id];
  const text = zh ? `用 oil-art-landing 的 ${style.id}（${style.brand} · ${style.medium}）风格，按我的产品做官网。` : `Use oil-art-landing style ${style.id} (${style.brand} · ${style.medium}) for my product's landing page.`;
  try { await navigator.clipboard.writeText(text); status.textContent = zh ? '已复制，粘贴给 Agent 就会按这套风格出图。' : 'Copied. Paste it to your agent to design with this style.'; }
  catch { status.textContent = zh ? `请把这句发给 Agent：${text}` : `Send this to your agent: ${text}`; }
});
"""

ARROW_LEFT = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 3 5 8l5 5"/></svg>'
ARROW_RIGHT = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg>'
CROSS = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>'


def data_uri(path: Path, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


def brand_of(slug: str) -> str:
    return slug.split("-")[0].capitalize()


def load_styles() -> list[dict]:
    items = json.loads(INDEX.read_text(encoding="utf-8"))
    if not isinstance(items, list) or not items:
        raise SystemExit(f"{INDEX} 应为非空数组")
    seen = set()
    for item in items:
        for key in ("id", "slug", "group", "medium", "domains", "typography", "palette", "preview"):
            if key not in item:
                raise SystemExit(f"{item.get('id', '?')} 缺少字段 {key}")
        if item["group"] not in GROUPS:
            raise SystemExit(f"{item['id']} 的分组 {item['group']} 未在 build_catalog.py 的 GROUPS 中登记")
        if item["id"] in seen:
            raise SystemExit(f"风格编号重复：{item['id']}")
        seen.add(item["id"])
        if not (ROOT / item["preview"]).is_file():
            raise SystemExit(f"{item['id']} 的预览图不存在：{item['preview']}")
    for path in (FONT, LOGO):
        if not path.is_file():
            raise SystemExit(f"缺少总览页外壳素材：{path.relative_to(ROOT)}")
    return items


def render(items: list[dict]) -> str:
    esc = lambda value: html.escape(str(value), quote=True)
    group_order = {group: idx for idx, group in enumerate(GROUPS)}
    ordered = sorted(items, key=lambda item: (group_order[item["group"]], item["id"]))
    counts = Counter(item["group"] for item in items)
    chips = [f'<button type="button" data-group="all" aria-pressed="true"><span data-zh="全部" data-en="All">全部</span><span class="count">{len(items)}</span></button>']
    chips += [f'<button type="button" data-group="{esc(group)}" aria-pressed="false"><span data-zh="{esc(zh)}" data-en="{esc(en)}">{esc(zh)}</span><span class="count">{counts[group]}</span></button>'
              for group, (zh, en) in GROUPS.items() if counts[group]]
    styles, cards = {}, []
    width, height = PREVIEW_SIZE
    for index, item in enumerate(ordered):
        zh, en = GROUPS[item["group"]]
        src, brand = Path(item["preview"]).name, brand_of(item["slug"])
        styles[item["id"]] = {"id": item["id"], "brand": brand, "medium": item["medium"], "domains": item["domains"],
                              "typography": item["typography"], "palette": item["palette"], "preview": src, "group_zh": zh, "group_en": en}
        # 首屏之外的卡片不再错峰入场，避免滚动时还在逐张浮现
        delay = f' style="--i:{index}"' if index < 9 else ' style="--i:0;animation:none"'
        loading = "eager" if index < 6 else "lazy"
        cards.append(
            f'<button type="button" class="card" data-id="{esc(item["id"])}" data-group="{esc(item["group"])}"{delay}>'
            f'<span class="frame"><img src="{esc(src)}" alt="{esc(brand)} — {esc(item["medium"])}" width="{width}" height="{height}" loading="{loading}" decoding="async"></span>'
            f'<span class="caption"><span class="num">{esc(item["id"])}</span><span class="name">{esc(brand)}</span><span class="medium">{esc(item["medium"])}</span></span></button>'
        )
    data = json.dumps(styles, ensure_ascii=False).replace("</", "<\\/")
    css = STYLE.replace("__FONT__", data_uri(FONT, "font/ttf"))
    total = len(items)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Oil UI Pro · Art Landing</title>
<style>{css}</style>
</head>
<body>
<header class="bar">
<span class="brand"><img src="{data_uri(LOGO, "image/png")}" alt=""><span class="wordmark">Oil UI</span><span class="pro-badge">PRO</span></span>
<span class="crumb" data-zh="Art Landing · 风格图鉴" data-en="Art Landing · Style atlas">Art Landing · 风格图鉴</span>
<nav class="seg" aria-label="Group"><span class="seg-thumb" aria-hidden="true"></span>{"".join(chips)}</nav>
</header>
<section class="intro">
<h1 data-zh="{total} 套艺术官网风格" data-en="{total} art-directed landing styles">{total} 套艺术官网风格</h1>
<p data-zh="点开任意一套看大图、字体与配色。选中后复制给 Agent，它会按这套风格结合你的产品出图；说出两套编号可以融合。" data-en="Open any style to see it large with its type and palette. Choose one and paste it to your agent to design your product in that style, or name two IDs to blend them.">点开任意一套看大图、字体与配色。选中后复制给 Agent，它会按这套风格结合你的产品出图；说出两套编号可以融合。</p>
</section>
<main class="grid">
{chr(10).join(cards)}
</main>
<dialog class="stage" aria-labelledby="stage-title">
<div class="veil"></div>
<div class="stage-bar">
<span class="counter"></span><span class="spacer"></span>
<button type="button" class="icon prev" aria-label="Previous">{ARROW_LEFT}</button>
<button type="button" class="icon next" aria-label="Next">{ARROW_RIGHT}</button>
<button type="button" class="icon close" aria-label="Close">{CROSS}</button>
</div>
<div class="stage-body">
<figure class="hero"><img src="{esc(Path(ordered[0]["preview"]).name)}" alt="" width="{width}" height="{height}"></figure>
<div class="info reveal">
<p class="kicker" data-field="kicker" style="--d:0"></p>
<h2 id="stage-title" data-field="brand" style="--d:1"></h2>
<p class="lead" data-field="medium" style="--d:2"></p>
<dl class="facts" style="--d:3">
<div><dt data-zh="字体" data-en="Typography">字体</dt><dd data-field="typography"></dd></div>
<div><dt data-zh="适合的产品" data-en="Suits">适合的产品</dt><dd data-field="domains"></dd></div>
<div><dt data-zh="配色" data-en="Palette">配色</dt><dd class="palette" data-field="palette"></dd></div>
</dl>
<button type="button" class="choose" style="--d:4" data-zh="选这套风格" data-en="Choose this style">选这套风格</button>
<p class="status" aria-live="polite" style="--d:5"></p>
</div>
</div>
</dialog>
<script type="application/json" id="styles">{data}</script>
<script>{SCRIPT}</script>
</body>
</html>
"""


def utf8_output() -> None:
    """管道另一头按 UTF-8 读；控制台的代码页可能连中文都没有。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def main() -> int:
    utf8_output()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="只检查 catalog.html 是否与 index.json 一致")
    parser.add_argument("--compact-index", action="store_true", help="stdout 输出紧凑字段投影（只读，不生成第二份维护文件；完整字段仍在 index.json）")
    args = parser.parse_args()
    if args.compact_index:
        items = json.loads(INDEX.read_text(encoding="utf-8"))
        fields = list(items[0].keys()) if items else []
        rows = [[it.get(f) for f in fields] for it in items]
        json.dump({"fields": fields, "rows": rows}, sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0
    items = load_styles()
    expected = render(items)
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text(encoding="utf-8") != expected:
            print(f"{OUTPUT.relative_to(ROOT)} 与 index.json 不一致，请运行 python3 scripts/build_catalog.py 重新生成", file=sys.stderr)
            return 1
        print("catalog.html 与 index.json 一致")
        return 0
    OUTPUT.write_text(expected, encoding="utf-8")
    print(f"已生成 {OUTPUT.relative_to(ROOT)}（{len(items)} 套风格）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
