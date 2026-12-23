(() => {
  const htmlEl = document.documentElement;
  const langButtons = document.querySelectorAll('[data-set-lang]');
  const toolbar = document.querySelector('.topbar');
  // ─── #6 Key metric count-up on first appearance ───
  const countNodes = Array.from(document.querySelectorAll('[data-count]'));
  function runCountUp(el) {
    if (el.dataset.counted) return;
    el.dataset.counted = '1';
    const target = parseInt(el.dataset.count, 10);
    if (!Number.isFinite(target) || target <= 0) return;
    const duration = target > 100 ? 620 : 420;
    const start = performance.now();
    const tick = now => {
      const p = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      el.textContent = String(Math.round(target * eased));
      if (p < 1) requestAnimationFrame(tick);
      else el.textContent = String(target);
    };
    requestAnimationFrame(tick);
  }
  if ('IntersectionObserver' in window && countNodes.length) {
    const countIO = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          runCountUp(entry.target);
          countIO.unobserve(entry.target);
        }
      });
    }, { threshold: 0.35 });
    countNodes.forEach(el => countIO.observe(el));
  }

  // ─── #6 Interactive 3-layer Design Token architecture diagram ───
  const archWrap = document.querySelector('[data-arch-interactive]');
  if (archWrap) {
    const archSvg = archWrap.querySelector('.arch-svg');
    const archRows = Array.from(archSvg.querySelectorAll('.arch-row'));
    const themeBtns = Array.from(archWrap.querySelectorAll('[data-arch-theme]'));
    const inspectorChain = archWrap.querySelector('[data-arch-chain]');
    const inspectorNote = archWrap.querySelector('[data-arch-note]');
    let currentTheme = 'light';
    let pinnedRow = archRows[0]?.dataset.row || 'primary';

    const ROW_DATA = {
      primary: {
        l3: 'bg-primary (Run scan)',
        l2: '--primary',
        light: { label: 'gold.600 #b8860b', swatch: '#b8860b', bg: '#b8860b', fg: '#ffffff', stroke: '#b8860b' },
        dark:  { label: 'gold.400 #e8b44f', swatch: '#e8b44f', bg: '#e8b44f', fg: '#141827', stroke: '#e8b44f' },
        zh: '组件只引用语义角色 --primary；切深色主题时按钮自动切到更明亮的 gold.400 保持高对比。',
        en: 'Components reference --primary; switching to dark mode automatically maps it to brighter gold.400.'
      },
      card: {
        l3: 'bg-card (Card surface)',
        l2: '--card',
        light: { label: 'white #ffffff', swatch: '#ffffff', bg: '#ffffff', fg: '#171614', stroke: '#d2cbbd' },
        dark:  { label: 'neut.950 #111520', swatch: '#111520', bg: '#111520', fg: '#eef1f7', stroke: '#2c3650' },
        zh: '卡片背景沿五表面层级定义，亮暗主题统一承托浮层而不必逐页覆写。',
        en: 'Card surfaces follow the 5-surface elevation scale across both light and dark themes.'
      },
      bubble: {
        l3: 'chat-bubble-user',
        l2: '--bubble-user-bg',
        light: { label: 'warm.150 #ecebe5', swatch: '#ecebe5', bg: '#ecebe5', fg: '#1a1a2e', stroke: '#dcd9ce' },
        dark:  { label: 'blue.800 #2c4170', swatch: '#2c4170', bg: '#2c4170', fg: '#f4f7ff', stroke: '#3c548a' },
        zh: '用户气泡在浅色用暖灰、深色用深海蓝，所有对话入口共用同一语义 Token。',
        en: 'User bubbles map to warm gray in light mode and deep navy in dark mode across every chat surface.'
      },
      radius: {
        l3: 'rounded-panel · Mobile C',
        l2: '--radius-panel / --type',
        light: { label: '12px · 17/26px', swatch: '#f3f0e8', bg: '#f3f0e8', fg: '#4b4842', stroke: '#b8860b' },
        dark:  { label: '12px · 17/26px', swatch: '#1c2438', bg: '#1c2438', fg: '#e2e8f5', stroke: '#e8b44f' },
        zh: '圆角与移动端字号档位跨亮暗主题保持几何一致，保证阅读密度与触控尺寸稳定。',
        en: 'Panel radius and Mobile C type scale stay geometrically consistent across themes.'
      }
    };

    function renderArchState(activeKey) {
      const key = activeKey || pinnedRow;
      archSvg.classList.toggle('has-focus', Boolean(key));
      archSvg.setAttribute('data-theme-mode', currentTheme);
      archRows.forEach(r => {
        const k = r.dataset.row;
        r.classList.toggle('is-active', k === key);
        const info = ROW_DATA[k];
        if (!info) return;
        const t = info[currentTheme];
        const bgEl = r.querySelector('.l3-preview-bg');
        const fgEl = r.querySelector('.l3-preview-fg');
        if (bgEl) {
          bgEl.setAttribute('fill', t.bg);
          if (bgEl.hasAttribute('stroke') || k === 'card' || k === 'radius') bgEl.setAttribute('stroke', t.stroke);
        }
        if (fgEl) fgEl.setAttribute('fill', t.fg);
      });
      const info = ROW_DATA[key];
      if (info && inspectorChain && inspectorNote) {
        const t = info[currentTheme];
        const lang = htmlEl.getAttribute('data-lang') || 'zh';
        const modeTag = currentTheme === 'light' ? '☀ Light' : '☾ Dark';
        inspectorChain.innerHTML =
          `<span class="arch-chip">${info.l3}</span>` +
          `<span class="arch-arrow-sep">→</span>` +
          `<span class="arch-chip">${info.l2}</span>` +
          `<span class="arch-arrow-sep">→</span>` +
          `<span class="arch-chip"><i class="arch-swatch" style="background:${t.swatch}"></i>${modeTag} · ${t.label}</span>`;
        inspectorNote.textContent = info[lang] || info.zh;
      }
    }

    archRows.forEach(row => {
      row.setAttribute('tabindex', '0');
      row.setAttribute('role', 'button');
      row.addEventListener('mouseenter', () => renderArchState(row.dataset.row));
      row.addEventListener('click', () => { pinnedRow = row.dataset.row; renderArchState(pinnedRow); });
      row.addEventListener('keydown', e => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          pinnedRow = row.dataset.row;
          renderArchState(pinnedRow);
        }
      });
    });
    archSvg.addEventListener('mouseleave', () => renderArchState(pinnedRow));

    themeBtns.forEach(btn => {
      btn.addEventListener('click', () => {
        currentTheme = btn.dataset.archTheme === 'dark' ? 'dark' : 'light';
        themeBtns.forEach(b => b.classList.toggle('active', b === btn));
        renderArchState(pinnedRow);
      });
    });

    langButtons.forEach(b => b.addEventListener('click', () => renderArchState(pinnedRow)));
    renderArchState(pinnedRow);
  }

  // ─── #5 Gallery Lightbox (Prev/Next + Counter + In-place Before/After toggle) ───
  const lb = document.getElementById('lightbox');
  const lbImg = document.getElementById('lightbox-img');
  const lbCap = document.getElementById('lightbox-cap');
  const lbCount = document.getElementById('lightbox-count');
  const lbGroup = document.getElementById('lightbox-group');
  const closeBtn = document.getElementById('lightbox-close');
  const prevBtn = document.getElementById('lb-prev');
  const nextBtn = document.getElementById('lb-next');
  const cmpWrap = document.getElementById('lb-compare-switch');
  const cmpBtns = Array.from(document.querySelectorAll('.lb-cmp-btn'));

  if (lb && lbImg && lbCap && closeBtn) {
    let gallery = [];
    let gIndex = 0;
    let touchStartX = null;

    function getCaption(box) {
      const lang = htmlEl.getAttribute('data-lang') || 'zh';
      const im = box.querySelector('img:not(.vid-print-poster)');
      const vid = box.querySelector('video.fig-video');
      return box.getAttribute('data-zoom-' + lang)
        || box.closest('figure')?.querySelector('.fig-title .t-' + lang)?.textContent
        || (im && im.alt)
        || (vid && vid.getAttribute('aria-label')) || '';
    }

    function getGroupName(box) {
      const lang = htmlEl.getAttribute('data-lang') || 'zh';
      const article = box.closest('article.feature-article');
      if (article) {
        const num = article.querySelector('.story-number')?.textContent?.trim() || '';
        const heading = article.querySelector('.feat-title .t-' + lang)?.textContent?.trim() || '';
        return num ? `${num} · ${heading}` : heading;
      }
      const t2 = box.closest('.t2-group');
      if (t2) return t2.querySelector('.t2-group-title .t-' + lang)?.textContent?.trim() || '';
      return lang === 'en' ? 'Gallery' : '图片画廊';
    }

    function getPairSiblings(box) {
      const pair = box.closest('.change-pair');
      if (!pair) return null;
      const beforeBox = pair.querySelector('.fig.before .fig-media');
      const afterBox = pair.querySelector('.fig.after .fig-media');
      if (!beforeBox || !afterBox) return null;
      return { before: beforeBox, after: afterBox };
    }

    let lbVideo = document.getElementById('lightbox-video');
    if (!lbVideo) {
      lbVideo = document.createElement('video');
      lbVideo.id = 'lightbox-video';
      lbVideo.className = 'lb-video';
      lbVideo.controls = true;
      lbVideo.muted = true;
      lbVideo.loop = true;
      lbVideo.playsInline = true;
      lbImg.insertAdjacentElement('afterend', lbVideo);
    }
    let lbRateBtn = document.getElementById('lb-rate-btn');
    if (!lbRateBtn) {
      lbRateBtn = document.createElement('button');
      lbRateBtn.id = 'lb-rate-btn';
      lbRateBtn.type = 'button';
      lbRateBtn.className = 'lb-rate-btn';
      lbRateBtn.textContent = '1×';
      lbRateBtn.dataset.rate = '1';
      closeBtn.parentElement?.insertBefore(lbRateBtn, closeBtn);
      lbRateBtn.addEventListener('click', e => {
        e.stopPropagation();
        const next = lbRateBtn.dataset.rate === '1' ? '0.5' : '1';
        lbRateBtn.dataset.rate = next;
        lbRateBtn.textContent = next === '0.5' ? '0.5×' : '1×';
        lbRateBtn.classList.toggle('is-slow', next === '0.5');
        lbVideo.playbackRate = Number(next);
      });
    }

    function stopLbVideo() {
      lbVideo.pause();
      lbVideo.removeAttribute('src');
      lbVideo.load();
      lb.classList.remove('is-video-mode');
    }

    function showGalleryItem(idx) {
      if (!gallery.length) return;
      gIndex = (idx + gallery.length) % gallery.length;
      const box = gallery[gIndex];
      const isVideo = box.dataset.mediaType === 'video' || Boolean(box.querySelector('video.fig-video'));

      if (isVideo) {
        const inlineVid = box.querySelector('video.fig-video');
        const src = box.dataset.videoSrc || inlineVid?.currentSrc || inlineVid?.querySelector('source')?.src || '';
        const poster = box.dataset.poster || inlineVid?.poster || '';
        const rate = inlineVid ? inlineVid.playbackRate : 1;
        lb.classList.add('is-video-mode');
        lbImg.removeAttribute('src');
        if (poster) lbVideo.poster = poster;
        else lbVideo.removeAttribute('poster');
        lbVideo.src = src;
        lbVideo.currentTime = 0;
        lbVideo.playbackRate = rate;
        lbRateBtn.dataset.rate = rate < 0.75 ? '0.5' : '1';
        lbRateBtn.textContent = rate < 0.75 ? '0.5×' : '1×';
        lbRateBtn.classList.toggle('is-slow', rate < 0.75);
        lbVideo.play().catch(() => {});
      } else {
        const im = box.querySelector('img:not(.vid-print-poster)');
        if (!im) return;
        stopLbVideo();
        lbImg.classList.add('is-swapping');
        setTimeout(() => {
          lbImg.src = im.src;
          lbImg.alt = im.alt;
          lbImg.classList.remove('is-swapping');
        }, 80);
      }

      lbCap.textContent = getCaption(box);
      if (lbCount) lbCount.textContent = `${gIndex + 1} / ${gallery.length}`;
      if (lbGroup) lbGroup.textContent = getGroupName(box);
      if (prevBtn) prevBtn.disabled = gallery.length <= 1;
      if (nextBtn) nextBtn.disabled = gallery.length <= 1;

      const pair = getPairSiblings(box);
      if (cmpWrap) {
        if (pair) {
          cmpWrap.classList.add('visible');
          const activeStage = box === pair.before ? 'before' : 'after';
          cmpBtns.forEach(b => b.classList.toggle('active', b.dataset.stage === activeStage));
        } else {
          cmpWrap.classList.remove('visible');
        }
      }
    }

    function openBoxInLightbox(box) {
      const scope = box.closest('article.feature-article, .t2-group') || document;
      gallery = Array.from(scope.querySelectorAll('.fig-media')).filter(
        el => el.querySelector('img:not(.vid-print-poster)') || el.querySelector('video.fig-video')
      );
      const idx = gallery.indexOf(box);
      lb.classList.add('open');
      showGalleryItem(idx >= 0 ? idx : 0);
    }

    document.querySelectorAll('.fig-media').forEach(box => {
      box.tabIndex = 0;
      box.setAttribute('role', 'button');
      box.addEventListener('keydown', e => {
        if (e.target.closest('.vid-hud')) return;
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openBoxInLightbox(box); }
      });
      box.addEventListener('click', e => {
        if (e.target.closest('.vid-hud') && !e.target.closest('.vid-zoom')) return;
        openBoxInLightbox(box);
      });
    });

    const closeLb = () => {
      lb.classList.remove('open');
      lbImg.removeAttribute('src');
      stopLbVideo();
    };
    closeBtn.addEventListener('click', closeLb);
    if (prevBtn) prevBtn.addEventListener('click', e => { e.stopPropagation(); showGalleryItem(gIndex - 1); });
    if (nextBtn) nextBtn.addEventListener('click', e => { e.stopPropagation(); showGalleryItem(gIndex + 1); });

    cmpBtns.forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        const box = gallery[gIndex];
        const pair = box && getPairSiblings(box);
        if (!pair) return;
        const targetBox = btn.dataset.stage === 'before' ? pair.before : pair.after;
        const targetIdx = gallery.indexOf(targetBox);
        if (targetIdx >= 0) showGalleryItem(targetIdx);
      });
    });

    lb.addEventListener('click', e => { if (e.target === lb) closeLb(); });
    lb.addEventListener('touchstart', e => { touchStartX = e.touches[0].clientX; }, { passive: true });
    lb.addEventListener('touchend', e => {
      if (touchStartX === null) return;
      const dx = e.changedTouches[0].clientX - touchStartX;
      touchStartX = null;
      if (Math.abs(dx) > 42 && gallery.length > 1) {
        showGalleryItem(dx < 0 ? gIndex + 1 : gIndex - 1);
      }
    }, { passive: true });

    document.addEventListener('keydown', e => {
      if (!lb.classList.contains('open')) return;
      if (e.key === 'Escape') closeLb();
      else if (e.key === 'ArrowLeft' && gallery.length > 1) { e.preventDefault(); showGalleryItem(gIndex - 1); }
      else if (e.key === 'ArrowRight' && gallery.length > 1) { e.preventDefault(); showGalleryItem(gIndex + 1); }
      else if (e.key === ' ') {
        const box = gallery[gIndex];
        const pair = box && getPairSiblings(box);
        if (pair) {
          e.preventDefault();
          const nextBox = box === pair.before ? pair.after : pair.before;
          const nextIdx = gallery.indexOf(nextBox);
          if (nextIdx >= 0) showGalleryItem(nextIdx);
        }
      }
    });
    langButtons.forEach(b => b.addEventListener('click', () => {
      if (lb.classList.contains('open')) showGalleryItem(gIndex);
    }));

  }

  // ─── #7 Viewport-driven Short Video Clips & Synced Video Pairs ───
  const videoBoxes = Array.from(document.querySelectorAll('.fig-media.is-video'));
  if (videoBoxes.length) {
    const PLAY_ICON = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 1.8 10.2 6 3 10.2Z" fill="currentColor"/></svg>';
    const PAUSE_ICON = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect x="2" y="1.5" width="3" height="9" rx="1" fill="currentColor"/><rect x="7" y="1.5" width="3" height="9" rx="1" fill="currentColor"/></svg>';

    function formatDur(sec) {
      if (!Number.isFinite(sec) || sec <= 0) return '';
      const total = Math.round(sec);
      return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
    }

    function updateToggleUI(box, playing) {
      const btn = box.querySelector('.vid-toggle');
      if (!btn) return;
      btn.dataset.state = playing ? 'playing' : 'paused';
      btn.innerHTML = playing ? PAUSE_ICON : PLAY_ICON;
      const isEn = htmlEl.getAttribute('data-lang') === 'en';
      btn.setAttribute('aria-label', playing ? (isEn ? 'Pause' : '暂停') : (isEn ? 'Play' : '播放'));
    }

    function setBoxRate(box, rate) {
      const vid = box.querySelector('video.fig-video');
      const btn = box.querySelector('.vid-rate');
      if (vid) vid.playbackRate = rate;
      if (btn) {
        btn.dataset.rate = String(rate);
        btn.textContent = rate < 0.75 ? '0.5×' : '1×';
        btn.classList.toggle('is-slow', rate < 0.75);
      }
    }

    videoBoxes.forEach(box => {
      const vid = box.querySelector('video.fig-video');
      const bar = box.querySelector('.vid-progress-bar');
      const durEl = box.querySelector('.vid-dur');
      const toggleBtn = box.querySelector('.vid-toggle');
      const rateBtn = box.querySelector('.vid-rate');
      if (!vid) return;

      vid.addEventListener('loadedmetadata', () => {
        if (durEl && !durEl.textContent.trim()) {
          const text = formatDur(vid.duration);
          if (text) durEl.textContent = text;
        }
      });
      vid.addEventListener('play', () => updateToggleUI(box, true));
      vid.addEventListener('pause', () => updateToggleUI(box, false));
      vid.addEventListener('timeupdate', () => {
        if (bar && vid.duration) bar.style.width = `${Math.min(100, (vid.currentTime / vid.duration) * 100)}%`;
      });

      toggleBtn?.addEventListener('click', e => {
        e.stopPropagation();
        if (vid.paused) {
          box.dataset.userPaused = '';
          if (vid.ended) vid.currentTime = 0;
          vid.play().catch(() => {});
        } else {
          box.dataset.userPaused = '1';
          vid.pause();
        }
      });

      rateBtn?.addEventListener('click', e => {
        e.stopPropagation();
        const next = rateBtn.dataset.rate === '1' ? 0.5 : 1;
        const pair = box.closest('.change-pair.is-video-pair');
        if (pair) {
          pair.querySelectorAll('.fig-media.is-video').forEach(b => setBoxRate(b, next));
        } else {
          setBoxRate(box, next);
        }
      });
    });

    // Coordinate synced Before/After video pairs: shorter side waits on its last frame before looping together.
    const videoPairs = Array.from(document.querySelectorAll('.change-pair.is-video-pair'));
    videoPairs.forEach(pair => {
      const vids = Array.from(pair.querySelectorAll('video.fig-video'));
      const boxes = Array.from(pair.querySelectorAll('.fig-media.is-video'));
      const syncBtn = pair.querySelector('.pair-sync-replay');
      const restartPair = () => {
        boxes.forEach(b => { b.dataset.userPaused = ''; });
        vids.forEach(v => { v.currentTime = 0; v.play().catch(() => {}); });
      };
      syncBtn?.addEventListener('click', e => {
        e.stopPropagation();
        restartPair();
      });
      vids.forEach(v => {
        v.addEventListener('ended', () => {
          const allEnded = vids.every(item => item.ended || item.paused);
          const anyPausedByUser = boxes.some(b => b.dataset.userPaused === '1');
          const visible = pair.dataset.inView === '1';
          if (allEnded && !anyPausedByUser && visible && !lb?.classList.contains('open')) {
            setTimeout(() => {
              if (pair.dataset.inView === '1' && !boxes.some(b => b.dataset.userPaused === '1')) {
                restartPair();
              }
            }, 120);
          }
        });
      });
    });

    function syncVideoLabels() {
      const isEn = htmlEl.getAttribute('data-lang') === 'en';
      document.querySelectorAll('.pair-sync-replay').forEach(btn => {
        const label = isEn ? 'Replay both in sync' : '同步重播对比';
        btn.title = label;
        btn.setAttribute('aria-label', label);
      });
      videoBoxes.forEach(box => {
        const vid = box.querySelector('video.fig-video');
        if (vid) updateToggleUI(box, !vid.paused);
      });
    }
    langButtons.forEach(b => b.addEventListener('click', syncVideoLabels));
    syncVideoLabels();

    if ('IntersectionObserver' in window) {
      const vidIO = new IntersectionObserver(entries => {
        entries.forEach(entry => {
          const box = entry.target;
          const vid = box.querySelector('video.fig-video');
          if (!vid) return;
          const pair = box.closest('.change-pair.is-video-pair');
          if (entry.isIntersecting) {
            if (pair) pair.dataset.inView = '1';
            if (box.dataset.userPaused !== '1' && !lb?.classList.contains('open')) {
              if (vid.ended) vid.currentTime = 0;
              vid.play().catch(() => {});
            }
          } else {
            if (pair) pair.dataset.inView = '0';
            vid.pause();
          }
        });
      }, { threshold: 0.35 });
      videoBoxes.forEach(box => vidIO.observe(box));
    }
  }

  // Keep the natural flow and gallery targets intact throughout each entrance.
  if ('IntersectionObserver' in window && 'ResizeObserver' in window && Element.prototype.animate) {
    htmlEl.classList.add('motion-ready');
    const waiting = new Set(document.querySelectorAll('.story-hero,.bento .tile'));
    for (const node of waiting) {
      if (node.matches('.tile')) node.classList.add('rise-pending','arriving');
    }

    for (const fig of document.querySelectorAll('.fig')) {
      if (!fig.querySelector('.fig-media img:not(.vid-print-poster), .fig-media video.fig-video')
          || fig.closest('.feature-article .change-pair:not(.is-video-pair)')) continue;
      waiting.add(fig);
      fig.classList.add('rise-pending');
      if (fig.querySelector('.option-reason')) fig.classList.add('verdict-pending');
    }

    function showRow(figures) {
      const leads = figures.filter(el => el.matches('.tile.n1,.tile.n2')).length;
      const fades = figures.map((fig,index) => {
        waiting.delete(fig);
        fig.classList.remove('rise-pending');
        if (fig.matches('.tile')) {
          const lead = fig.matches('.n1,.n2');
          const delay = lead ? index*85 : (leads ? 240+(index-leads)*58 : index*58);
          return fig.animate([
            {opacity:0,translate:'0 20px',scale:.975}, {opacity:1,translate:'0 0',scale:1}
          ], {duration:lead ? 530 : 420,delay,easing:'cubic-bezier(.16,1,.3,1)',fill:'backwards'}).finished;
        }
        return fig.animate([{opacity:0,transform:'translateY(16px)'},{opacity:1,transform:'none'}],
          {duration:500,delay:75*index,fill:'backwards',easing:'cubic-bezier(.16,1,.3,1)'}).finished;
      });
      // On phones each row gets its own reveal, even if the next option is far below the fold.
      Promise.allSettled(fades).then(() => figures.forEach(fig => {
        fig.classList.remove('arriving');
        fig.classList.replace('verdict-pending','verdict-shown');
      }));
    }

    // Use vertical viewport pixels. Percentage root margins depend on the root width.
    let rise;
    function observeRows() {
      rise?.disconnect();
      rise = new IntersectionObserver(entries => {
        const groups = new Map();
        for (const entry of entries) {
          const fig = entry.target;
          if (!entry.isIntersecting || !waiting.has(fig)) continue;
          rise.unobserve(fig);
          if (fig.matches('.story-hero')) {
            waiting.delete(fig);
            fig.classList.add('in-view');
            continue;
          }
          const row = fig.parentElement;
          if (!groups.has(row)) groups.set(row,[]);
          groups.get(row).push(fig);
        }
        groups.forEach(showRow);
      },{rootMargin:`0px 0px -${Math.round(innerHeight*.2)}px 0px`});
      waiting.forEach(fig => rise.observe(fig));
    }
    observeRows();
    window.addEventListener('resize',observeRows);
    document.addEventListener('focusin',e=>{
      const fig = e.target.closest('.rise-pending');
      if (fig) { rise.unobserve(fig); showRow([fig]); }
    });

    const decisions = [...document.querySelectorAll('.decision')];
    // Draw in CSS pixels so a long English phrase and a short Chinese term
    // both get a complete stroke at the same pen width.
    const inkSize = new ResizeObserver(entries => {
      for (const {target, contentRect: {width:w, height:h}} of entries) {
        if (!w || !h) continue;
        const bend = Number(target.dataset.bend);
        target.firstElementChild.setAttribute('d',
          `M ${w*.79} 3 C ${w*.45} ${-2+bend}, 1 3, 1 ${h*.52}
           S ${w*.42} ${h+1}, ${w*.73} ${h-2}
           C ${w*1.08} ${h*.85}, ${w*1.1} ${5-bend}, ${w*.74} 2 Q ${w*.63} 0, ${w*.5} 3`);
      }
    });
    decisions.forEach((card,i) => {
      const bend = [0, 1.4, -1, .7, -1.5, 1, -.6][i % 7];
      for (const word of card.querySelectorAll('.ink-word')) {
        word.insertAdjacentHTML('beforeend', `<svg aria-hidden="true" data-bend="${bend}"><path pathLength="1"/></svg>`);
        inkSize.observe(word.lastElementChild);
      }
    });

    const pairs = [...document.querySelectorAll('.feature-article .change-pair:not(.is-video-pair)')];
    const playing = new Map();
    function settle(pair) {
      const current = playing.get(pair);
      if (current) {
        playing.delete(pair);
        current.animations.forEach(a => a.cancel());
        current.line.remove();
      }
      pair.classList.remove('is-staged','is-playing','is-landing');
    }

    function present(pair) {
      if (playing.has(pair)) return;
      pair.classList.add('is-staged','is-playing');
      const before = pair.querySelector('.before');
      const after = pair.querySelector('.after');
      const stacked = getComputedStyle(pair).display === 'flex';
      const width = before.offsetWidth;
      const height = Math.max(before.offsetHeight,after.offsetHeight);
      const scale = stacked ? 1.025 : 1 + Math.min(.2, 14 / height);
      const y = stacked ? Math.min(innerHeight * .16, before.offsetHeight * .5 + 16) : 0;
      const x = (pair.clientWidth - width) / 2;
      const line = document.createElement('span');
      line.className = 'sweep-line';
      line.setAttribute('aria-hidden','true');
      pair.append(line);
      const distance = width * scale;
      line.style.cssText = `height:${height*scale}px;top:${y}px;left:calc(50% - 1px)`;
      const animations = [];
      playing.set(pair, {line, animations});
      const play = (node, frames, timing) => {
        const a = node.animate(frames, {fill:'both', ...timing});
        animations.push(a);
        return a;
      };

      const wipe = {delay:0,duration:800,easing:'cubic-bezier(.64,0,.26,1)'};
      const landing = {delay:wipe.delay + wipe.duration + 500,duration:720,easing:'cubic-bezier(.22,.8,.22,1)'};
      const move = (fig,dx,dy) => play(fig, [
        {transform:`translate(${dx}px,${dy}px) scale(${scale})`},
        {transform:`translate(${dx*.18}px,${dy*.18}px) scale(.965)`,offset:.72},
        {transform:'translate(0,0) scale(1)'}
      ],landing);
      move(before,x,y);
      const end = move(after,-x,y - (stacked ? after.offsetTop - before.offsetTop : 0));
      const reveal = play(after,[{clipPath:'inset(0 0 0 100%)'},{clipPath:'inset(0 0 0 0%)'}],wipe);
      const hidden = 'inset(0 100% 0 0)';
      const mask = play(before,[
        {clipPath:'inset(0 0% 0 0)',easing:wipe.easing},
        {clipPath:hidden,offset:wipe.duration/(landing.delay-wipe.delay)},
        {clipPath:hidden}
      ],{delay:wipe.delay,duration:landing.delay-wipe.delay});
      play(line,[
        {transform:`translateX(${distance/2}px)`,opacity:0},
        {opacity:1,offset:.035},{opacity:1,offset:.965},
        {transform:`translateX(${-distance/2}px)`,opacity:0}
      ],wipe);
      mask.onfinish = () => {
        if (playing.get(pair)?.line !== line) return;
        mask.cancel();
        reveal.cancel();
        pair.classList.add('is-landing');
        pair.classList.remove('is-staged','is-playing');
        play(before,[{opacity:0},{opacity:1}],{duration:245});
      };
      end.onfinish = () => {
        if (playing.get(pair)?.line !== line) return;
        settle(pair);
      };
    }

    for (const pair of pairs) {
      pair.classList.add('is-staged');
      const replay = document.createElement('button');
      replay.type = 'button';
      replay.className = 'pair-replay';
      replay.innerHTML = '<svg width="28" height="28" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11a9 9 0 1 1 2.7 7.5M3 4v7h7"/></svg>';
      replay.addEventListener('click', () => present(pair));
      pair.querySelector('.after .change-label').prepend(replay);
      pair.addEventListener('focusin', () => settle(pair));
      pair.addEventListener('click', e => {
        if (e.target.closest('.fig-media')) settle(pair);
      });
    }

    function resetPresentation() {
      for (const pair of playing.keys()) settle(pair);
      document.querySelectorAll('.pair-replay').forEach(button => {
        button.title = htmlEl.dataset.lang === 'en' ? 'Replay comparison' : '重播对比';
        button.setAttribute('aria-label',button.title);
      });
      schedule();
    }
    let frame = 0;
    function schedule() {
      if (!frame) frame = requestAnimationFrame(checkViewport);
    }
    function checkViewport() {
      frame = 0;
      if (lb?.classList.contains('open') || document.hidden) return;
      const topbarH = toolbar?.offsetHeight || 0;
      for (const card of decisions) {
        if (card.classList.contains('inked')) continue;
        const r = card.querySelector('h3').getBoundingClientRect();
        if (r.top <= innerHeight * .6 && r.bottom > topbarH) card.classList.add('inked');
      }
      for (const pair of pairs) {
        const running = playing.has(pair);
        if (!running && !pair.classList.contains('is-staged')) continue;
        const rect = pair.getBoundingClientRect();
        if (rect.bottom < topbarH || rect.top > innerHeight) {
          if (running) settle(pair);
          continue;
        }
        if (running) continue;
        if (rect.top < topbarH - 24) {settle(pair);continue;}
        if (rect.top <= innerHeight * .6) present(pair);
      }
    }
    window.addEventListener('scroll',schedule,{passive:true});
    window.addEventListener('resize',resetPresentation);
    document.addEventListener('visibilitychange',resetPresentation);
    document.querySelectorAll('[data-set-lang],#sidebar-toggle,#sidebar-close-btn,#sidebar-backdrop')
      .forEach(el => el.addEventListener('click',resetPresentation));
    if (lb) new MutationObserver(schedule).observe(lb,{attributes:true,attributeFilter:['class']});
    resetPresentation();
  }
})();
