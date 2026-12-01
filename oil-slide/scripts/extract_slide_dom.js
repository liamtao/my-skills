/**
 * Universal Slide DOM & Geometry Extractor for Oil Slide HTML -> PPTX compilation.
 *
 * Single source of truth used by both:
 *   1. Playwright headless measurement in `oil-slide/scripts/html_to_pptx.py`
 *   2. In-browser iframe measurement in the Oil Slide Studio editor
 *
 * Accepts `[slideIdx, canvasW, canvasH, optionalDocument]` or `{ slideIdx, canvasW, canvasH, document }`
 * or a plain `slideIdx` number, and returns a single slide manifest entry with paint-ordered
 * `items` (`box`, `table`, `transformed_visual`, `gradient_box`, `svg`, `img`, `text`) and
 * `captureRequests`.
 */
(function () {
  function extractSlideDom(arg) {
    const isObjArg = Boolean(arg && typeof arg === 'object' && !Array.isArray(arg));
    const slideIdx = Array.isArray(arg) ? arg[0] : (isObjArg ? arg.slideIdx : arg);
    const customDoc =
      (Array.isArray(arg) && arg[3] && arg[3].nodeType === 9)
        ? arg[3]
        : (isObjArg && arg.document && arg.document.nodeType === 9 ? arg.document : null);
    const document = customDoc || globalThis.document;
    const win = (document && document.defaultView) || globalThis;
    const getComputedStyle = (el, pseudo) => win.getComputedStyle(el, pseudo);
    const NodeFilter = win.NodeFilter || { SHOW_TEXT: 4 };

    const stage =
      document.querySelector('.deck-stage') ||
      document.querySelector('[data-stage]') ||
      document.querySelector('#deck-stage') ||
      document.querySelector('.stage') ||
      document.body;

    const slide =
      document.querySelector(`.slide[data-slide="${slideIdx}"]`) ||
      document.querySelector(`[data-slide="${slideIdx}"]`) ||
      document.querySelector('.slide.is-active, .slide.active') ||
      stage;

    const stageRect = slide.getBoundingClientRect();
    const rawW = Array.isArray(arg) ? arg[1] : (isObjArg ? arg.canvasW : 0);
    const rawH = Array.isArray(arg) ? arg[2] : (isObjArg ? arg.canvasH : 0);
    const canvasW = (rawW > 0) ? Number(rawW) : (slide.offsetWidth || stage.offsetWidth || 1920.0);
    const canvasH = (rawH > 0) ? Number(rawH) : (slide.offsetHeight || stage.offsetHeight || 1080.0);
    const scaleX = stageRect.width > 0 ? (canvasW / stageRect.width) : 1.0;
    const scaleY = stageRect.height > 0 ? (canvasH / stageRect.height) : 1.0;

    const toStageRect = (r) => ({
      x: (r.left - stageRect.left) * scaleX,
      y: (r.top - stageRect.top) * scaleY,
      w: r.width * scaleX,
      h: r.height * scaleY,
    });

    const isVisibleRect = (r) => {
      if (r.w <= 0.25 || r.h <= 0.25) return false;
      // Allow elements bleeding off-edge as long as they intersect [0..canvasW, 0..canvasH]
      if (r.x + r.w <= 0.5 || r.x >= canvasW - 0.5 || r.y + r.h <= 0.5 || r.y >= canvasH - 0.5) return false;
      return true;
    };

    const parseAlpha = (col) => {
      if (!col || col === 'transparent') return 0;
      const m = col.match(/rgba?\(\s*[\d.]+\s*[,\s]\s*[\d.]+\s*[,\s]\s*[\d.]+\s*(?:[,/]\s*([\d.]+%?)\s*)?\)/i);
      if (!m) return 1;
      if (m[1] === undefined) return 1;
      if (m[1].endsWith('%')) return parseFloat(m[1]) / 100.0;
      return parseFloat(m[1]);
    };

    const parseRadiusPx = (cs, w, h) => {
      const vals = [
        cs.borderTopLeftRadius,
        cs.borderTopRightRadius,
        cs.borderBottomRightRadius,
        cs.borderBottomLeftRadius,
      ].map(v => {
        if (!v) return 0;
        const token = v.split(/\s+/)[0];
        if (token.endsWith('%')) {
          return (parseFloat(token) / 100.0) * Math.min(w, h);
        }
        return parseFloat(token) || 0;
      });
      return Math.max(...vals);
    };

    const isControlOrIgnored = (el) => {
      if (!el || el.nodeType !== 1) return true;
      const tag = el.tagName.toUpperCase();
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'LINK' || tag === 'META') return true;
      if (el.classList && (el.classList.contains('deck-controls') || el.classList.contains('controls'))) return true;
      if (el.hasAttribute('data-export-ignore')) return true;
      return false;
    };

    // Compute CSS stacking path for true paint ordering
    const getStackingPath = (el) => {
      const chain = [];
      let cur = el;
      while (cur && cur !== slide && cur !== document.documentElement) {
        const cs = getComputedStyle(cur);
        const pos = cs.position;
        const zi = cs.zIndex;
        if (pos !== 'static' && zi !== 'auto') {
          const z = parseInt(zi, 10);
          if (!Number.isNaN(z)) chain.push(z);
        }
        cur = cur.parentElement;
      }
      chain.reverse();
      return chain.length ? chain : [0];
    };

    const getEffectiveOpacity = (el) => {
      let op = 1.0;
      let cur = el;
      while (cur && cur !== slide.parentElement) {
        const cs = getComputedStyle(cur);
        op *= parseFloat(cs.opacity || '1');
        if (cur === slide) break;
        cur = cur.parentElement;
      }
      return op;
    };

    const isHiddenTree = (el) => {
      let cur = el;
      while (cur && cur !== slide.parentElement) {
        const cs = getComputedStyle(cur);
        if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0.01) {
          return true;
        }
        if (cur === slide) break;
        cur = cur.parentElement;
      }
      return false;
    };

    const slideCs = getComputedStyle(slide);
    const bodyCs = getComputedStyle(document.body);
    const slideBgColor = parseAlpha(slideCs.backgroundColor) > 0.01
      ? slideCs.backgroundColor
      : (parseAlpha(bodyCs.backgroundColor) > 0.01 ? bodyCs.backgroundColor : 'rgb(255, 255, 255)');
    const slideBgImageCss = (slideCs.backgroundImage && slideCs.backgroundImage !== 'none') ? slideCs.backgroundImage : '';
    const slideHasBgImage = Boolean(slideBgImageCss);

    const motionPreset = ((document.body.getAttribute('data-motion') || 'none').trim().toLowerCase());
    const slideTransition = ((slide.getAttribute('data-transition') || 'auto').trim().toLowerCase());
    const rawSlideTransDur = parseInt(slide.getAttribute('data-transition-dur') || '', 10);
    const slideTransitionDur = Number.isFinite(rawSlideTransDur) ? Math.max(150, Math.min(2000, rawSlideTransDur)) : null;

    const getMotionMeta = (el) => {
      if (!el || el.nodeType !== 1) return null;
      let morphId = '';
      let morphOwn = false;
      let anim = '';
      let animOrder = null;
      let animDelay = null;
      let animDur = null;
      let animTrigger = 'auto';
      let isHeader = false;
      let cur = el;
      while (cur && cur !== slide) {
        const tag = (cur.tagName || '').toUpperCase();
        if (tag === 'HEADER' || (cur.classList && cur.classList.contains('slide-header'))) {
          isHeader = true;
        }
        if (!morphId && cur.hasAttribute && cur.hasAttribute('data-morph-id')) {
          const mid = (cur.getAttribute('data-morph-id') || '').trim();
          if (mid) {
            morphId = mid;
            morphOwn = (cur === el);
          }
        }
        if (!anim && cur.hasAttribute && cur.hasAttribute('data-anim')) {
          const a = (cur.getAttribute('data-anim') || '').trim().toLowerCase();
          if (a) {
            anim = a;
            const ord = parseInt(cur.getAttribute('data-anim-order') || '', 10);
            if (Number.isNaN(ord) === false) animOrder = Math.max(1, ord);
            const dly = parseInt(cur.getAttribute('data-anim-delay') || '', 10);
            if (Number.isNaN(dly) === false) animDelay = Math.max(0, dly);
            const dur = parseInt(cur.getAttribute('data-anim-dur') || '', 10);
            if (Number.isNaN(dur) === false) animDur = Math.max(120, Math.min(1800, dur));
            const trig = (cur.getAttribute('data-anim-trigger') || 'auto').trim().toLowerCase();
            if (trig === 'click') animTrigger = 'click';
          }
        }
        cur = cur.parentElement;
      }
      if (!morphId && !anim && !isHeader) return null;
      return { morphId, morphOwn, anim, animOrder, animDelay, animDur, animTrigger, isHeader };
    };

    const parseTransformInfo = (cs) => {
      const t = cs.transform;
      if (!t || t === 'none') {
        return { rotationDeg: 0, hasSkew: false, hasTransform: false };
      }
      let a = 1, b = 0, c = 0, d = 1;
      const m2 = t.match(/^matrix\(([^)]+)\)$/);
      if (m2) {
        const p = m2[1].split(',').map(Number);
        if (p.length === 6 && p.every(Number.isFinite)) {
          [a, b, c, d] = p;
        }
      } else {
        const m3 = t.match(/^matrix3d\(([^)]+)\)$/);
        if (m3) {
          const p = m3[1].split(',').map(Number);
          if (p.length === 16 && p.every(Number.isFinite)) {
            a = p[0]; b = p[1]; c = p[4]; d = p[5];
          }
        }
      }
      const rotationDeg = Math.atan2(b, a) * (180.0 / Math.PI);
      const dot = Math.abs(a * c + b * d);
      const len1 = Math.hypot(a, b);
      const len2 = Math.hypot(c, d);
      const normDot = (len1 > 1e-6 && len2 > 1e-6) ? (dot / (len1 * len2)) : dot;
      const hasSkew = (dot > 0.02) || (normDot > 0.02);
      const hasTransform = (Math.abs(rotationDeg) > 0.5) || hasSkew;
      return { rotationDeg, hasSkew, hasTransform };
    };

    // Assign deterministic capture IDs for elements that need Playwright screenshot capture
    let captureCounter = 0;
    const tagForCapture = (el) => {
      const id = `h2p-${slideIdx}-${++captureCounter}`;
      el.setAttribute('data-h2p-id', id);
      return id;
    };

    const items = [];
    let domOrder = 0;
    let fullBleedImgCount = 0;

    const isClippedByAncestor = (el, r) => {
      let cur = el.parentElement;
      while (cur && cur !== slide) {
        const cs = getComputedStyle(cur);
        if (cs.overflow === 'hidden' || cs.overflowX === 'hidden' || cs.overflowY === 'hidden' || cs.overflow === 'clip') {
          const pr = toStageRect(cur.getBoundingClientRect());
          if (r.x < pr.x - 1 || r.y < pr.y - 1 || r.x + r.w > pr.x + pr.w + 1 || r.y + r.h > pr.y + pr.h + 1) {
            return true;
          }
          if (parseRadiusPx(cs, pr.w, pr.h) >= 2.0) {
            // Rounded parent with overflow:hidden may clip image corners
            if (Math.abs(r.x - pr.x) < 4 || Math.abs(r.y - pr.y) < 4 || Math.abs((r.x + r.w) - (pr.x + pr.w)) < 4 || Math.abs((r.y + r.h) - (pr.y + pr.h)) < 4) {
              return true;
            }
          }
        }
        cur = cur.parentElement;
      }
      return false;
    };

    // Walk elements for shapes, images, svgs, gradients, pseudo-elements
    const walkElements = (root) => {
      const children = Array.from(root.children || []);
      for (const el of children) {
        if (isControlOrIgnored(el)) continue;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') continue;
        const effOpacity = getEffectiveOpacity(el);
        if (effOpacity <= 0.01) continue;

        const tag = el.tagName.toUpperCase();
        const rawRect = el.getBoundingClientRect();
        const r = toStageRect(rawRect);
        const stackPath = getStackingPath(el);
        const motion = getMotionMeta(el);

        if (tag === 'SVG') {
          if (isVisibleRect(r)) {
            const cid = tagForCapture(el);
            items.push({
              kind: 'svg',
              captureId: cid,
              rect: r,
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
          }
          // Do not descend into SVG internals
          continue;
        }

        if (tag === 'TABLE' && isVisibleRect(r)) {
          const hasNestedMedia = Boolean(el.querySelector('table, svg, img, canvas'));
          const rowEls = Array.from(el.rows || []).filter((tr) => {
            const trcs = getComputedStyle(tr);
            const trr = toStageRect(tr.getBoundingClientRect());
            return trcs.display !== 'none' && trcs.visibility !== 'hidden' && trr.h > 1;
          });
          if (!hasNestedMedia && rowEls.length >= 2) {
            const gridRows = [];
            let maxCols = 0;
            for (const tr of rowEls) {
              const trr = toStageRect(tr.getBoundingClientRect());
              const trcs = getComputedStyle(tr);
              const trBgAlpha = parseAlpha(trcs.backgroundColor) * effOpacity;
              const cells = [];
              let colSum = 0;
              for (const td of Array.from(tr.cells || [])) {
                const tdcs = getComputedStyle(td);
                if (tdcs.display === 'none' || tdcs.visibility === 'hidden') continue;
                const tdr = toStageRect(td.getBoundingClientRect());
                const cSpan = Math.max(1, parseInt(td.getAttribute('colspan') || '1', 10) || 1);
                const rSpan = Math.max(1, parseInt(td.getAttribute('rowspan') || '1', 10) || 1);
                colSum += cSpan;
                const tdEffOp = getEffectiveOpacity(td);
                const tdBgAlpha = parseAlpha(tdcs.backgroundColor) * tdEffOp;
                const useBgColor = tdBgAlpha > 0.01 ? tdcs.backgroundColor : (trBgAlpha > 0.01 ? trcs.backgroundColor : '');
                const useBgAlpha = tdBgAlpha > 0.01 ? tdBgAlpha : trBgAlpha;
                let fw = parseInt(tdcs.fontWeight, 10);
                if (Number.isNaN(fw)) fw = tdcs.fontWeight === 'bold' ? 700 : 400;
                let align = (tdcs.textAlign || 'left').toLowerCase();
                if (align === 'start') align = 'left';
                if (align === 'end') align = 'right';
                cells.push({
                  text: (td.innerText || '').trim(),
                  isHeader: td.tagName.toUpperCase() === 'TH',
                  colSpan: cSpan,
                  rowSpan: rSpan,
                  rect: tdr,
                  backgroundColor: useBgColor,
                  bgAlpha: useBgAlpha,
                  color: tdcs.color,
                  opacity: tdEffOp,
                  fontFamily: tdcs.fontFamily,
                  fontSize: parseFloat(tdcs.fontSize) || 18,
                  fontWeight: fw,
                  fontStyle: tdcs.fontStyle,
                  letterSpacingPx: tdcs.letterSpacing === 'normal' ? 0.0 : (parseFloat(tdcs.letterSpacing) || 0.0),
                  textAlign: align,
                  verticalAlign: (tdcs.verticalAlign || 'middle').toLowerCase(),
                  padTop: parseFloat(tdcs.paddingTop) || 0,
                  padRight: parseFloat(tdcs.paddingRight) || 0,
                  padBottom: parseFloat(tdcs.paddingBottom) || 0,
                  padLeft: parseFloat(tdcs.paddingLeft) || 0,
                  borders: {
                    top: [tdcs.borderTopStyle !== 'none' ? (parseFloat(tdcs.borderTopWidth) || 0) : 0, tdcs.borderTopColor, tdcs.borderTopStyle],
                    right: [tdcs.borderRightStyle !== 'none' ? (parseFloat(tdcs.borderRightWidth) || 0) : 0, tdcs.borderRightColor, tdcs.borderRightStyle],
                    bottom: [tdcs.borderBottomStyle !== 'none' ? (parseFloat(tdcs.borderBottomWidth) || 0) : 0, tdcs.borderBottomColor, tdcs.borderBottomStyle],
                    left: [tdcs.borderLeftStyle !== 'none' ? (parseFloat(tdcs.borderLeftWidth) || 0) : 0, tdcs.borderLeftColor, tdcs.borderLeftStyle],
                  },
                });
              }
              if (cells.length > 0) {
                maxCols = Math.max(maxCols, colSum);
                gridRows.push({ heightPx: trr.h, cells });
              }
            }
            if (gridRows.length >= 2 && maxCols >= 2) {
              el.setAttribute('data-h2p-native-table', '1');
              items.push({
                kind: 'table',
                rect: r,
                nRows: gridRows.length,
                nCols: maxCols,
                rows: gridRows,
                stackPath,
                domOrder: ++domOrder,
                motion,
              });
              continue;
            }
          }
        }

        if (tag === 'IMG') {
          if (isVisibleRect(r) && el.complete && el.naturalWidth > 0) {
            const tf = parseTransformInfo(cs);
            const radiusPx = parseRadiusPx(cs, r.w, r.h);
            const natRatio = el.naturalWidth / Math.max(1, el.naturalHeight);
            const boxRatio = r.w / Math.max(1, r.h);
            const ratioMismatch = Math.abs(natRatio - boxRatio) / Math.max(natRatio, boxRatio) > 0.025;
            const hasFilter = cs.filter && cs.filter !== 'none';
            const hasClip = (cs.clipPath && cs.clipPath !== 'none') || isClippedByAncestor(el, r);
            const needsCapture = Boolean(
              tf.hasTransform ||
              radiusPx >= 1.5 ||
              ratioMismatch ||
              hasFilter ||
              hasClip ||
              effOpacity < 0.99 ||
              (cs.objectFit === 'cover' && ratioMismatch) ||
              (r.x < -1 || r.y < -1 || r.x + r.w > canvasW + 1 || r.y + r.h > canvasH + 1)
            );
            const isFullBleedImg = (
              r.x <= 2 && r.y <= 2 && r.w >= canvasW - 4 && r.h >= canvasH - 4
            );
            if (isFullBleedImg) fullBleedImgCount++;
            const cid = (needsCapture || isFullBleedImg) ? tagForCapture(el) : null;
            items.push({
              kind: 'img',
              captureId: cid,
              src: el.currentSrc || el.getAttribute('src') || '',
              naturalWidth: el.naturalWidth,
              naturalHeight: el.naturalHeight,
              opacity: effOpacity,
              rect: r,
              needsCapture,
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
          }
          continue;
        }

        // Check visual box: background-image, background-color, borders, and CSS transforms
        if (isVisibleRect(r)) {
          const tf = parseTransformInfo(cs);
          const bgAlpha = parseAlpha(cs.backgroundColor) * effOpacity;
          const hasBgImage = Boolean(cs.backgroundImage && cs.backgroundImage !== 'none');
          const bt = cs.borderTopStyle !== 'none' ? (parseFloat(cs.borderTopWidth) || 0) : 0;
          const br = cs.borderRightStyle !== 'none' ? (parseFloat(cs.borderRightWidth) || 0) : 0;
          const bb = cs.borderBottomStyle !== 'none' ? (parseFloat(cs.borderBottomWidth) || 0) : 0;
          const bl = cs.borderLeftStyle !== 'none' ? (parseFloat(cs.borderLeftWidth) || 0) : 0;
          const btc = cs.borderTopColor;
          const brc = cs.borderRightColor;
          const bbc = cs.borderBottomColor;
          const blc = cs.borderLeftColor;
          const hasAnyBorder = (
            (bt > 0.1 && parseAlpha(btc) * effOpacity > 0.01) ||
            (br > 0.1 && parseAlpha(brc) * effOpacity > 0.01) ||
            (bb > 0.1 && parseAlpha(bbc) * effOpacity > 0.01) ||
            (bl > 0.1 && parseAlpha(blc) * effOpacity > 0.01)
          );
          const radiusPx = parseRadiusPx(cs, r.w, r.h);
          const hasInnerText = (el.textContent || '').trim().length > 0;

          // Dense pure-decorative non-text visual clusters (e.g. waveforms, equalizers, dot grids, sparkline strips):
          // collapse >= 6 visual-only leaf children into 1 crisp 2x transparent PNG instead of 40+ tiny shapes/PNGs.
          if (!hasInnerText && el.children.length >= 6 && r.w < canvasW * (1600 / 1920) && r.h < canvasH * (900 / 1080) && !el.querySelector('img')) {
            const leaves = Array.from(el.querySelectorAll('*')).filter((d) => d.children.length === 0);
            let styledLeaves = 0;
            for (const lf of leaves) {
              const lcs = getComputedStyle(lf);
              if (lcs.display === 'none' || lcs.visibility === 'hidden') continue;
              const lBg = parseAlpha(lcs.backgroundColor) > 0.01 || (lcs.backgroundImage && lcs.backgroundImage !== 'none');
              const lBorder = (
                (lcs.borderTopStyle !== 'none' && (parseFloat(lcs.borderTopWidth) || 0) > 0.1) ||
                (lcs.borderLeftStyle !== 'none' && (parseFloat(lcs.borderLeftWidth) || 0) > 0.1)
              );
              if (lBg || lBorder || lf.tagName.toUpperCase() === 'SVG') styledLeaves++;
            }
            if (styledLeaves >= 6) {
              const cid = tagForCapture(el);
              items.push({
                kind: 'transformed_visual',
                captureId: cid,
                rect: r,
                rotationDeg: tf.rotationDeg,
                hasSkew: tf.hasSkew,
                hideChildren: false,
                stackPath,
                domOrder: ++domOrder,
                motion,
              });
              continue;
            }
          }

          // Pure-CSS leaf icons drawn with ::before/::after borders, gradients, transforms, or glyph content
          // (e.g. CSS mic/camera/arrow/crosshair icons): capture whole leaf as 1 crisp 2x transparent PNG.
          if (!hasInnerText && el.children.length === 0 && r.w <= 160 && r.h <= 160) {
            let hasRichPseudo = false;
            for (const pseudo of ['::before', '::after']) {
              const pcs = getComputedStyle(el, pseudo);
              const content = pcs.content;
              if (!content || content === 'none' || content === 'normal') continue;
              const pOp = effOpacity * parseFloat(pcs.opacity || '1');
              if (pOp <= 0.01) continue;
              const pHasTextGlyph = content !== '""' && content !== "''" && content.replace(/^["']|["']$/g, '').trim().length > 0;
              const pHasBgImg = Boolean(pcs.backgroundImage && pcs.backgroundImage !== 'none');
              const pHasBorder = (
                (pcs.borderTopStyle !== 'none' && (parseFloat(pcs.borderTopWidth) || 0) > 0.1 && parseAlpha(pcs.borderTopColor) * pOp > 0.01) ||
                (pcs.borderRightStyle !== 'none' && (parseFloat(pcs.borderRightWidth) || 0) > 0.1 && parseAlpha(pcs.borderRightColor) * pOp > 0.01) ||
                (pcs.borderBottomStyle !== 'none' && (parseFloat(pcs.borderBottomWidth) || 0) > 0.1 && parseAlpha(pcs.borderBottomColor) * pOp > 0.01) ||
                (pcs.borderLeftStyle !== 'none' && (parseFloat(pcs.borderLeftWidth) || 0) > 0.1 && parseAlpha(pcs.borderLeftColor) * pOp > 0.01)
              );
              const pHasTransform = Boolean(pcs.transform && pcs.transform !== 'none');
              if (pHasTextGlyph || pHasBgImg || pHasBorder || pHasTransform) {
                hasRichPseudo = true;
                break;
              }
            }
            if (hasRichPseudo) {
              const cid = tagForCapture(el);
              items.push({
                kind: 'transformed_visual',
                captureId: cid,
                rect: r,
                rotationDeg: tf.rotationDeg,
                hasSkew: tf.hasSkew,
                hideChildren: false,
                stackPath,
                domOrder: ++domOrder,
                motion,
              });
              continue;
            }
          }

          if (tf.hasTransform && (hasBgImage || bgAlpha > 0.01 || hasAnyBorder)) {
            const cid = tagForCapture(el);
            items.push({
              kind: 'transformed_visual',
              captureId: cid,
              rect: r,
              rotationDeg: tf.rotationDeg,
              hasSkew: tf.hasSkew,
              hideChildren: hasInnerText,
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
            // Visual-only decorative transformed element (no inner text) is captured completely as 2x transparent PNG
            if (!hasInnerText) {
              continue;
            }
          } else if (hasBgImage) {
            const isThinLine = Math.min(r.w, r.h) <= 4.5;
            if (isThinLine) {
              // Extract first color in gradient for crisp native thin rule
              const cm = cs.backgroundImage.match(/rgba?\([^)]+\)|#[0-9a-fA-F]{3,8}/);
              items.push({
                kind: 'box',
                rect: r,
                backgroundColor: cm ? cm[0] : cs.backgroundColor,
                bgAlpha: cm ? parseAlpha(cm[0]) * effOpacity : bgAlpha,
                opacity: effOpacity,
                radiusPx,
                borders: { top: [0, ''], right: [0, ''], bottom: [0, ''], left: [0, ''] },
                stackPath,
                domOrder: ++domOrder,
                motion,
              });
            } else {
              const cid = tagForCapture(el);
              items.push({
                kind: 'gradient_box',
                captureId: cid,
                rect: r,
                hasChildren: el.childNodes.length > 0,
                stackPath,
                domOrder: ++domOrder,
                motion,
              });
            }
          } else if (bgAlpha > 0.01 || hasAnyBorder) {
            items.push({
              kind: 'box',
              rect: r,
              backgroundColor: cs.backgroundColor,
              bgAlpha,
              opacity: effOpacity,
              radiusPx,
              borders: {
                top: [bt, btc],
                right: [br, brc],
                bottom: [bb, bbc],
                left: [bl, blc],
              },
              borderStyles: {
                top: cs.borderTopStyle || 'solid',
                right: cs.borderRightStyle || 'solid',
                bottom: cs.borderBottomStyle || 'solid',
                left: cs.borderLeftStyle || 'solid',
              },
              stackPath,
              domOrder: ++domOrder,
              motion,
            });
          }

          // Check ::before and ::after decorative bars/dots
          for (const pseudo of ['::before', '::after']) {
            const pcs = getComputedStyle(el, pseudo);
            const content = pcs.content;
            if (!content || content === 'none' || content === 'normal') continue;
            const pBgAlpha = parseAlpha(pcs.backgroundColor) * effOpacity * parseFloat(pcs.opacity || '1');
            const pw = parseFloat(pcs.width) || 0;
            const ph = parseFloat(pcs.height) || 0;
            if (pBgAlpha > 0.01 && pw > 0.2 && ph > 0.2) {
              // Compute pseudo box position relative to el
              let px = r.x;
              let py = r.y;
              const leftVal = pcs.left;
              const topVal = pcs.top;
              if (leftVal && leftVal !== 'auto') px = r.x + (parseFloat(leftVal) || 0) * scaleX;
              if (topVal && topVal !== 'auto') py = r.y + (parseFloat(topVal) || 0) * scaleY;
              // Handle common translateX(-50%) / translateY(-50%) centering
              if (pcs.transform && pcs.transform !== 'none') {
                const m = pcs.transform.match(/matrix\(([^)]+)\)/);
                if (m) {
                  const parts = m[1].split(',').map(Number);
                  if (parts.length === 6) {
                    px += (parts[4] || 0) * scaleX;
                    py += (parts[5] || 0) * scaleY;
                  }
                }
              }
              const pr = { x: px, y: py, w: pw * scaleX, h: ph * scaleY };
              if (isVisibleRect(pr)) {
                items.push({
                  kind: 'box',
                  rect: pr,
                  backgroundColor: pcs.backgroundColor,
                  bgAlpha: pBgAlpha,
                  opacity: effOpacity * parseFloat(pcs.opacity || '1'),
                  radiusPx: parseRadiusPx(pcs, pr.w, pr.h),
                  borders: { top: [0, ''], right: [0, ''], bottom: [0, ''], left: [0, ''] },
                  stackPath,
                  domOrder: ++domOrder,
                });
              }
            }
          }
        }

        walkElements(el);
      }
    };

    walkElements(slide);

    // Extract native editable text via TreeWalker(SHOW_TEXT) + Range.getClientRects()
    const isBlockDisplay = (disp) => (
      disp === 'block' || disp === 'flex' || disp === 'inline-flex' ||
      disp === 'grid' || disp === 'inline-grid' || disp === 'table-cell' ||
      disp === 'list-item' || disp === 'flow-root'
    );

    const getBlockContainer = (el) => {
      let cur = el;
      while (cur && cur !== slide) {
        const cs = getComputedStyle(cur);
        if (isBlockDisplay(cs.display)) return cur;
        cur = cur.parentElement;
      }
      return el;
    };

    const applyTextTransform = (txt, transform) => {
      if (transform === 'uppercase') return txt.toUpperCase();
      if (transform === 'lowercase') return txt.toLowerCase();
      return txt;
    };

    const blockGroups = new Map();
    let blockSeq = 0;
    let hasVisibleText = false;

    const walker = document.createTreeWalker(slide, NodeFilter.SHOW_TEXT);
    let textNode;
    while ((textNode = walker.nextNode())) {
      const parentEl = textNode.parentElement;
      if (!parentEl || isControlOrIgnored(parentEl)) continue;
      if (parentEl.closest('svg')) continue;
      if (parentEl.closest('table[data-h2p-native-table="1"]')) continue;
      if (isHiddenTree(parentEl)) continue;

      const pcs = getComputedStyle(parentEl);
      const rawVal = textNode.nodeValue || '';
      const isPre = pcs.whiteSpace === 'pre' || pcs.whiteSpace === 'pre-wrap' || pcs.whiteSpace === 'pre-line';
      if (!isPre && !rawVal.trim()) continue;
      if (isPre && rawVal.length === 0) continue;

      const parentRect = toStageRect(parentEl.getBoundingClientRect());
      if (isVisibleRect(parentRect) && rawVal.trim().length > 0) {
        hasVisibleText = true;
      }

      const blockEl = getBlockContainer(parentEl);
      if (!blockGroups.has(blockEl)) {
        const bcs = getComputedStyle(blockEl);
        let align = (bcs.textAlign || 'left').toLowerCase();
        if (align === 'start') align = 'left';
        if (align === 'end') align = 'right';
        // Check flex centering when textAlign is start/left inside centered flex pill/button
        if ((bcs.display === 'flex' || bcs.display === 'inline-flex') && bcs.justifyContent === 'center' && blockEl.children.length === 0) {
          align = 'center';
        }
        blockGroups.set(blockEl, {
          blockEl,
          align,
          stackPath: getStackingPath(blockEl),
          domOrder: 100000 + (++blockSeq),
          motion: getMotionMeta(blockEl),
          charItems: [],
        });
      }
      const group = blockGroups.get(blockEl);

      const fontSize = parseFloat(pcs.fontSize) || 24.0;
      let fontWeight = parseInt(pcs.fontWeight, 10);
      if (Number.isNaN(fontWeight)) {
        fontWeight = pcs.fontWeight === 'bold' ? 700 : 400;
      }
      const lsPx = pcs.letterSpacing === 'normal' ? 0.0 : (parseFloat(pcs.letterSpacing) || 0.0);
      const styleKey = JSON.stringify([
        pcs.fontFamily,
        Math.round(fontSize * 10) / 10,
        fontWeight,
        pcs.fontStyle,
        pcs.color,
        Math.round(getEffectiveOpacity(parentEl) * 100) / 100,
        Math.round(lsPx * 10) / 10,
      ]);
      const styleObj = {
        fontFamily: pcs.fontFamily,
        fontSize,
        fontWeight,
        fontStyle: pcs.fontStyle,
        color: pcs.color,
        opacity: getEffectiveOpacity(parentEl),
        letterSpacingPx: lsPx,
        styleKey,
      };

      // Measure every character's rendered client rect so we split exact visual lines!
      const range = document.createRange();
      const len = rawVal.length;
      for (let i = 0; i < len; i++) {
        const ch = rawVal[i];
        if (!isPre && (ch === '\n' || ch === '\r' || ch === '\t')) {
          // Collapsible whitespace in HTML becomes single space if it occupies width
          range.setStart(textNode, i);
          range.setEnd(textNode, i + 1);
          const rects = range.getClientRects();
          if (rects.length > 0 && rects[0].width > 0.2) {
            const cr = toStageRect(rects[0]);
            if (isVisibleRect(cr)) {
              group.charItems.push({ ch: ' ', rect: cr, style: styleObj });
            }
          }
          continue;
        }
        if (isPre && (ch === '\n' || ch === '\r')) continue;

        range.setStart(textNode, i);
        range.setEnd(textNode, i + 1);
        const rects = range.getClientRects();
        if (!rects || rects.length === 0) continue;
        const cr = toStageRect(rects[0]);
        if (cr.w <= 0.05 && ch === ' ') continue;
        if (cr.h <= 0.2) continue;
        const outCh = applyTextTransform(ch, pcs.textTransform);
        group.charItems.push({ ch: outCh, rect: cr, style: styleObj });
      }
    }

    // Group characters in each block into visual lines (by vertical center proximity) & inline runs
    for (const [, group] of blockGroups.entries()) {
      const chars = group.charItems;
      if (!chars.length) continue;

      // Sort only minimally: preserve visual line grouping by Y
      const visualLines = [];
      for (const ci of chars) {
        const cy = ci.rect.y + ci.rect.h * 0.5;
        let targetLine = null;
        for (const ln of visualLines) {
          const tol = Math.max(ln.maxFs * 0.48, ci.style.fontSize * 0.48, 8.0);
          if (Math.abs(cy - ln.centerY) <= tol) {
            targetLine = ln;
            break;
          }
        }
        if (!targetLine) {
          targetLine = {
            centerY: cy,
            maxFs: ci.style.fontSize,
            chars: [],
          };
          visualLines.push(targetLine);
        }
        targetLine.chars.push(ci);
        targetLine.maxFs = Math.max(targetLine.maxFs, ci.style.fontSize);
        // Update running centerY slightly
        targetLine.centerY = (targetLine.centerY * (targetLine.chars.length - 1) + cy) / targetLine.chars.length;
      }

      visualLines.sort((a, b) => a.centerY - b.centerY);

      const outLines = [];
      for (const ln of visualLines) {
        // Trim leading/trailing spaces unless pre-formatted
        let arr = ln.chars;
        while (arr.length && arr[0].ch === ' ') arr.shift();
        while (arr.length && arr[arr.length - 1].ch === ' ') arr.pop();
        if (!arr.length) continue;

        // Merge contiguous characters sharing styleKey into runs
        const runs = [];
        let curRun = null;
        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        for (const ci of arr) {
          minX = Math.min(minX, ci.rect.x);
          minY = Math.min(minY, ci.rect.y);
          maxX = Math.max(maxX, ci.rect.x + ci.rect.w);
          maxY = Math.max(maxY, ci.rect.y + ci.rect.h);
          if (curRun && curRun._key === ci.style.styleKey) {
            curRun.text += ci.ch;
          } else {
            curRun = {
              _key: ci.style.styleKey,
              text: ci.ch,
              fontFamily: ci.style.fontFamily,
              fontSize: ci.style.fontSize,
              fontWeight: ci.style.fontWeight,
              fontStyle: ci.style.fontStyle,
              color: ci.style.color,
              opacity: ci.style.opacity,
              letterSpacingPx: ci.style.letterSpacingPx,
            };
            runs.push(curRun);
          }
        }
        for (const r of runs) delete r._key;
        const lineRect = { x: minX, y: minY, w: Math.max(1, maxX - minX), h: Math.max(1, maxY - minY) };
        if (!isVisibleRect(lineRect)) continue;
        outLines.push({
          x: lineRect.x,
          y: lineRect.y,
          w: lineRect.w,
          h: lineRect.h,
          runs,
        });
      }

      if (outLines.length) {
        items.push({
          kind: 'text',
          align: group.align,
          lines: outLines,
          stackPath: group.stackPath,
          domOrder: group.domOrder,
          motion: group.motion,
        });
      }
    }

    // Sort all items in exact CSS stacking-context paint order
    const cmpStack = (a, b) => {
      const pa = a.stackPath || [0];
      const pb = b.stackPath || [0];
      const n = Math.max(pa.length, pb.length);
      for (let i = 0; i < n; i++) {
        const va = i < pa.length ? pa[i] : 0;
        const vb = i < pb.length ? pb[i] : 0;
        if (va !== vb) return va - vb;
      }
      return a.domOrder - b.domOrder;
    };
    items.sort(cmpStack);

    // Build explicit captureRequests list for elements/backgrounds requiring screenshot rasterization
    const captureRequests = [];
    const isSingleBgUrl = Boolean(
      slideBgImageCss && /^\s*url\(\s*(['"]?)([^'")]+)\1\s*\)\s*$/i.test(slideBgImageCss.trim())
    );
    if (slideHasBgImage && !isSingleBgUrl) {
      captureRequests.push({
        captureId: `s${slideIdx}-bg`,
        kind: 'slide_bg',
        slideIdx,
        hideChildren: true,
      });
    }
    let fgCount = 0;
    let hasBgPic = slideHasBgImage;
    for (const item of items) {
      if (item.kind === 'transformed_visual') {
        captureRequests.push({
          captureId: item.captureId,
          kind: 'transformed_visual',
          slideIdx,
          rect: item.rect,
          hideChildren: Boolean(item.hideChildren),
        });
        fgCount++;
      } else if (item.kind === 'gradient_box') {
        captureRequests.push({
          captureId: item.captureId,
          kind: 'gradient_box',
          slideIdx,
          rect: item.rect,
          hideChildren: Boolean(item.hasChildren),
        });
        fgCount++;
      } else if (item.kind === 'svg') {
        captureRequests.push({
          captureId: item.captureId,
          kind: 'svg',
          slideIdx,
          rect: item.rect,
          hideChildren: false,
        });
        fgCount++;
      } else if (item.kind === 'img') {
        const r = item.rect || { x: 0, y: 0, w: 0, h: 0 };
        const isFullBleedBottom = (
          fgCount === 0 &&
          r.x <= 2.0 &&
          r.y <= 2.0 &&
          r.w >= canvasW - 4.0 &&
          r.h >= canvasH - 4.0
        );
        if (isFullBleedBottom) {
          const imgOpacity = typeof item.opacity === 'number' ? item.opacity : 1.0;
          if (item.needsCapture || imgOpacity < 0.99 || hasBgPic) {
            if (item.captureId) {
              captureRequests.push({
                captureId: item.captureId,
                kind: hasBgPic ? 'slide_bg_with_bottom_img' : 'img',
                slideIdx,
                rect: item.rect,
                hideChildren: false,
              });
            }
          }
          hasBgPic = true;
        } else {
          if (item.needsCapture && item.captureId) {
            captureRequests.push({
              captureId: item.captureId,
              kind: 'img',
              slideIdx,
              rect: item.rect,
              hideChildren: false,
            });
          }
          fgCount++;
        }
      } else {
        fgCount++;
      }
    }

    return {
      slideIdx,
      backgroundColor: slideBgColor,
      hasBackgroundImage: slideHasBgImage,
      backgroundImageCss: slideBgImageCss,
      motionPreset,
      transition: slideTransition,
      transitionDur: slideTransitionDur,
      hasVisibleText,
      items,
      captureRequests,
    };
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = extractSlideDom;
    module.exports.extractSlideDom = extractSlideDom;
  }
  if (typeof globalThis !== 'undefined') {
    globalThis.extractSlideDom = extractSlideDom;
  }
  return extractSlideDom;
})()
