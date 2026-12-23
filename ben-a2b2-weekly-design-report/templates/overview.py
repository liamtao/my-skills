from pathlib import Path
import re

ART = Path(__file__).parent / 'artwork'

def bi(zh, en):
    return f'<span class="t-zh">{zh}</span><span class="t-en">{en}</span>'

def decision(item, title, reason):
    """Render an approved bilingual judgment and its rationale after the evidence."""
    return f'''<section class="decision anchor-target" id="{item['id']}-decision">
            <div class="decision-label">
              <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 1 23 12 12 23 1 12Z" fill="#e8b64e"/>
                <path d="M12 1 23 12 12 23V1Z" fill="#ce8b16"/>
                <path d="M12 5.2 14 10l4.8 2-4.8 2-2 4.8-2-4.8-4.8-2 4.8-2Z" fill="#503306"/>
              </svg>
              {bi("关键决策", "Key decision")}
            </div>
            <h3>{title}</h3>
            <p>{reason}</p>
          </section>'''


def pending(item):
    label = {'pending_sit':('待合入 SIT 分支','Pending merge into the SIT branch'),
             'live_sit_with_pending_patch':('补丁待合入 SIT 分支','Patch pending merge into the SIT branch')}.get(item['status'])
    return f'<span class="pending">{bi(*label)}</span>' if label else ''

def refs(item):
    tickets = ' '.join(item['linear'])
    prs = ' '.join(map(str,item['prs']))
    return f'data-linear="{tickets}" data-pr="{prs}" data-status="{item["status"]}"'

def story_card(name):
    svg = (ART / (name + ".svg")).read_text()
    return re.sub(r' data-zh="([^"]+)">([^<]+)</text>',
                  r'><tspan class="t-zh">\1</tspan><tspan class="t-en">\2</tspan></text>', svg)

def story_header(item, heading, value):
    number = f"{item['order']:02d}"
    return (f'<header class="story-hero" data-theme="{item["theme"]}">'
            f'<span class="story-number">{number}</span>'
            f'<div class="story-copy"><h1 class="feat-title">{heading}{pending(item)}</h1>'
            f'<div class="value-bar">{value}</div></div>'
            f'{story_card(item["id"])}</header>')

def motif(name):
    svg=(ART/(name+'.svg')).read_text()
    drawing=svg[svg.index('<g transform='):svg.rindex('</svg>')]
    return '<svg aria-hidden="true" viewBox="20 49 232 141">'+drawing+'</svg>'

def bento(items, topics, lead_art):
    tiles=[]
    for i,item in enumerate(items):
        name=item['id']
        zh,en,z,e=topics[name]
        art=lead_art[name] if name in lead_art else motif(name)
        slot=i+1 if i<2 else 3+(i-2)%6
        arrow='<svg class="arrow" width="18" height="18" viewBox="0 0 20 20" aria-hidden="true"><path d="M4 16 16 4M5 4h11v11" fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="1.8"/></svg>'
        tiles.append(f'''<a class="tile n{slot}" data-jump="{name}" href="#{name}">
        <div class="tile-copy"><span class="ordinal">{item["order"]:02d}</span>
        <strong>{bi(zh,en)}{pending(item)}</strong>
        <span class="deck">{bi(z,e)}</span></div>
        <div class="motif">{art}</div>{arrow}</a>''')
    return '<div class="bento">'+''.join(tiles)+'</div>'


def comparison(images, before, after, *, mobile=False):
    """Each side takes an image key and the observable difference in ZH and EN."""
    from html import escape

    def side(stage, labels, data):
        key, zh, en = data
        z, e = escape(zh), escape(en)
        title = f'{labels[0]} · {z}'
        english = f'{labels[1]} · {e}'
        return f'''<figure class="fig {stage}">
            <figcaption class="change-label"><b>{bi(*labels)}</b><span>{bi(z,e)}</span></figcaption>
            <div class="fig-media{' mobile-shot' if mobile else ''}" data-zoom-zh="{title}" data-zoom-en="{english}">
              <img src="{images[key]}" alt="{english}">
            </div>
          </figure>'''

    return ('<div class="change-pair">'
            + side('before', ('改版前', 'Before'), before)
            + side('after', ('改版后', 'After'), after)
            + '</div>')


def ink(phrase):
    """Mark a short, non-wrapping part of a decision headline."""
    from html import escape
    return f'<em class="ink-word">{escape(phrase)}</em>'


def design_option(images, key, title, reason, *, outcome, label=None):
    """Render a documented alternative. Text arguments are plain (zh, en) pairs."""
    from html import escape
    labels = {
        'selected': ('选定', 'Selected'), 'rejected': ('弃用', 'Rejected'),
        'partial': ('部分采纳', 'Partly retained'), 'reserve': ('备选', 'Reserve'),
    }
    status = labels[outcome] if label is None else label
    if outcome == 'selected':
        status = tuple('✓ ' + word for word in status)
    frame = ' is-win' if outcome == 'selected' else ''
    chip = {'selected': ' win', 'partial': ' brand'}.get(outcome, '')
    zh, en = map(escape, title)
    why_zh, why_en = map(escape, reason)
    return f'''<figure class="fig{frame}">
      <div class="fig-meta"><span class="fig-title">{bi(zh, en)}</span></div>
      <div class="fig-media" data-zoom-zh="{zh} · {why_zh}" data-zoom-en="{en} · {why_en}">
        <img src="{images[key]}" alt="{en}">
      </div>
      <figcaption class="option-reason"><span class="state-chip{chip}">{bi(*map(escape, status))}</span>
        <span>{bi(why_zh, why_en)}</span></figcaption>
    </figure>'''


def _video_mime(src):
    low = src.lower()
    if low.startswith('data:video/webm') or low.endswith('.webm'):
        return 'video/webm'
    return 'video/mp4'


def _video_media_box(src, poster, *, duration='', zoom_zh='', zoom_en='',
                     alt='', mobile=False, panel=False, synced=False):
    from html import escape
    s, p = escape(src, quote=True), escape(poster, quote=True)
    zz, ze = escape(zoom_zh, quote=True), escape(zoom_en, quote=True)
    alt_e = escape(alt, quote=True)
    mime = _video_mime(src)
    classes = ['fig-media', 'is-video']
    if mobile:
        classes.append('mobile-shot')
    if panel:
        classes.append('panel-shot')
    loop_attr = '' if synced else ' loop'
    sync_attr = ' data-sync-video="1"' if synced else ''
    dur_chip = f'<span class="vid-dur">{escape(duration)}</span>' if duration else ''
    pause_svg = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect x="2" y="1.5" width="3" height="9" rx="1" fill="currentColor"/><rect x="7" y="1.5" width="3" height="9" rx="1" fill="currentColor"/></svg>'
    zoom_svg = '<svg width="12" height="12" viewBox="0 0 14 14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M9 2h3v3M5 12H2V9M12 2 8.2 5.8M2 12l3.8-3.8"/></svg>'
    return f'''<div class="{' '.join(classes)}" data-media-type="video" data-video-src="{s}" data-video-mime="{mime}" data-poster="{p}" data-zoom-zh="{zz}" data-zoom-en="{ze}">
        <video class="fig-video"{sync_attr} muted{loop_attr} playsinline preload="metadata" poster="{p}" aria-label="{alt_e}">
          <source src="{s}" type="{mime}">
        </video>
        <img class="vid-print-poster" src="{p}" alt="{alt_e}" aria-hidden="true">
        <div class="vid-progress" aria-hidden="true"><span class="vid-progress-bar"></span></div>
        <div class="vid-hud">
          {dur_chip}
          <button type="button" class="vid-btn vid-toggle" data-state="paused" aria-label="Play / Pause">{pause_svg}</button>
          <button type="button" class="vid-btn vid-rate" data-rate="1" aria-label="Toggle playback speed">1×</button>
          <button type="button" class="vid-btn vid-zoom" aria-label="Expand video">{zoom_svg}</button>
        </div>
      </div>'''


def video_figure(src, poster, caption, *, duration='', title=None, mobile=False, panel=False):
    """Render a frameless looping muted video clip with WebP poster fallback.
    caption is a (zh, en) tuple; optional title is also a (zh, en) tuple."""
    from html import escape
    zh, en = map(escape, caption)
    meta = ''
    zoom_zh, zoom_en = zh, en
    if title is not None:
        tz, te = map(escape, title)
        meta = f'<div class="fig-meta"><span class="fig-title">{bi(tz, te)}</span></div>'
        zoom_zh, zoom_en = f'{tz} · {zh}', f'{te} · {en}'
    box = _video_media_box(src, poster, duration=duration, zoom_zh=zoom_zh, zoom_en=zoom_en,
                           alt=en, mobile=mobile, panel=panel, synced=False)
    cap = f'<figcaption class="fig-cap">{bi(zh, en)}</figcaption>' if (zh or en) else ''
    return f'<figure class="fig fig-video-wrap">{meta}{box}{cap}</figure>'


def video_comparison(before, after, *, mobile=False):
    """Side-by-side Before/After looping video pair with synced replay (no static wipe).
    Each side is a 5-tuple: (src, poster, duration, zh_observation, en_observation)."""
    from html import escape
    sync_svg = '<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11a9 9 0 1 1 2.7 7.5M3 4v7h7"/></svg>'

    def side(stage, labels, data):
        src, poster, duration, zh, en = data
        z, e = escape(zh), escape(en)
        title = f'{labels[0]} · {z}'
        english = f'{labels[1]} · {e}'
        sync_btn = (f'<button type="button" class="pair-sync-replay" title="同步重播" aria-label="同步重播">{sync_svg}</button>'
                    if stage == 'after' else '')
        box = _video_media_box(src, poster, duration=duration, zoom_zh=title, zoom_en=english,
                               alt=english, mobile=mobile, synced=True)
        return f'''<figure class="fig {stage} fig-video-wrap">
            <figcaption class="change-label">{sync_btn}<b>{bi(*labels)}</b><span>{bi(z, e)}</span></figcaption>
            {box}
          </figure>'''

    return ('<div class="change-pair is-video-pair">'
            + side('before', ('改版前', 'Before'), before)
            + side('after', ('改版后', 'After'), after)
            + '</div>')
