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
    const NodeFilter = win.NodeFilter || { SHOW_ELEMENT: 1, SHOW_TEXT: 4 };

    const stage =
      document.querySelector('.deck-stage') ||
      document.querySelector('[data-stage]') ||
      document.querySelector('#deck-stage') ||
      document.querySelector('.stage') ||
      document.body;

    const isVis = (el) => { try { return !!el && getComputedStyle(el).display !== 'none'; } catch (_e) { return Boolean(el); } };
    const byData = Array.from(document.querySelectorAll('.slide[data-slide], section[data-slide]'));
    const allSlides = byData.length ? byData : Array.from(document.querySelectorAll('section.slide, .slide'));
    const activeSlide = allSlides.find((el) => (el.classList.contains('is-active') || el.classList.contains('active')) && isVis(el)) || null;
    const visSlides = allSlides.filter(isVis);
    const idxNum = Number(slideIdx);
    const orderedSlide = (Number.isInteger(idxNum) && idxNum >= 1 && idxNum <= allSlides.length) ? allSlides[idxNum - 1] : null;
    const attrSlide = document.querySelector(`.slide[data-slide="${slideIdx}"]`) || document.querySelector(`[data-slide="${slideIdx}"]`);
    const slide =
      (activeSlide && visSlides.length <= 1 ? activeSlide : null) ||
      (orderedSlide && isVis(orderedSlide) ? orderedSlide : null) ||
      activeSlide || orderedSlide || attrSlide || stage;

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

    const analyzeRadiusInfo = (cs, w, h) => {
      const rawCorners = [
        cs.borderTopLeftRadius,
        cs.borderTopRightRadius,
        cs.borderBottomRightRadius,
        cs.borderBottomLeftRadius,
      ];
      const rxList = [];
      const ryList = [];
      let isElliptical = false;
      for (const raw of rawCorners) {
        if (!raw) {
          rxList.push(0);
          ryList.push(0);
          continue;
        }
        const toks = String(raw).trim().split(/\s+/).filter(Boolean);
        const t1 = toks[0] || '0';
        const t2 = toks[1] || '';
        const rx = t1.endsWith('%') ? (parseFloat(t1) / 100.0) * w : (parseFloat(t1) || 0);
        let ry;
        if (t2) {
          ry = t2.endsWith('%') ? (parseFloat(t2) / 100.0) * h : (parseFloat(t2) || 0);
        } else if (t1.endsWith('%')) {
          ry = (parseFloat(t1) / 100.0) * h;
        } else {
          ry = rx;
        }
        const crx = Math.max(0, Math.min(rx, w * 0.5));
        const cry = Math.max(0, Math.min(ry, h * 0.5));
        rxList.push(crx);
        ryList.push(cry);
        if (Math.abs(crx - cry) >= 0.5) {
          isElliptical = true;
        }
      }
      const maxRx = Math.max(...rxList);
      const minRx = Math.min(...rxList);
      const maxRy = Math.max(...ryList);
      const minRy = Math.min(...ryList);
      const isNonUniform = (maxRx - minRx) >= 0.5 || (maxRy - minRy) >= 0.5;
      return {
        maxRadius: Math.max(maxRx, maxRy),
        isNonUniform,
        isElliptical,
        needsComplexRadius: isNonUniform || isElliptical,
      };
    };

    const isControlOrIgnored = (el) => {
      if (!el || el.nodeType !== 1) return true;
      const tag = el.tagName.toUpperCase();
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'LINK' || tag === 'META') return true;
      if (el.classList && (el.classList.contains('deck-controls') || el.classList.contains('controls'))) return true;
      if (el.hasAttribute('data-export-ignore')) return true;
      return false;
    };

    // Pre-index element document order for true CSS stacking-context paint sorting
    const elDocOrder = new WeakMap();
    let docOrderSeq = 0;
    const indexDocOrder = (root) => {
      if (!root) return;
      elDocOrder.set(root, ++docOrderSeq);
      const kids = root.children;
      if (!kids) return;
      for (let i = 0; i < kids.length; i++) {
        indexDocOrder(kids[i]);
      }
    };
    indexDocOrder(slide);

    const isRepresentableColor = (col) => {
      if (!col) return false;
      const s = col.trim();
      if (s === 'transparent') return true;
      return /^(?:rgba?\(\s*[\d.]+\s*[,\s]\s*[\d.]+\s*[,\s]\s*[\d.]+\s*(?:[,/]\s*[\d.]+%?\s*)?\)|#[0-9a-f]{3,8})$/i.test(s);
    };

    const parseTransformInfo = (cs) => {
      const t = cs.transform;
      const indRotate = cs.rotate && cs.rotate !== 'none' ? cs.rotate : '';
      const indScale = cs.scale && cs.scale !== 'none' ? cs.scale : '';
      const indTranslate = cs.translate && cs.translate !== 'none' ? cs.translate : '';
      const hasIndividualTransform = Boolean(indRotate || indScale || indTranslate);
      let a = 1, b = 0, c = 0, d = 1;
      if (t && t !== 'none') {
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
      }
      const rotationDeg = Math.atan2(b, a) * (180.0 / Math.PI);
      const dot = Math.abs(a * c + b * d);
      const len1 = Math.hypot(a, b);
      const len2 = Math.hypot(c, d);
      const normDot = (len1 > 1e-6 && len2 > 1e-6) ? (dot / (len1 * len2)) : dot;
      const hasSkew = (dot > 0.02) || (normDot > 0.02);
      const hasIndividualRotScale = Boolean(indRotate || indScale);
      const hasTransform = (Math.abs(rotationDeg) > 0.5) || hasSkew || hasIndividualRotScale;
      const hasAnyCssTransform = Boolean((t && t !== 'none') || hasIndividualTransform);
      const maxLen = Math.max(len1, len2);
      const isUniformScale = !indScale && maxLen > 1e-6 && Math.abs(len1 - len2) <= 0.05 * maxLen;
      return {
        rotationDeg,
        hasSkew,
        hasTransform,
        hasAnyCssTransform,
        hasIndividualTransform,
        len1,
        len2,
        isUniformScale,
      };
    };

    const parseCssAngleDeg = (raw) => {
      if (!raw || raw === 'none') return 0;
      const parts = String(raw).trim().split(/\s+/);
      let sign = 1;
      let angleTok = '';
      if (parts.length === 1) {
        angleTok = parts[0];
      } else if (parts.length === 2 && parts[0].toLowerCase() === 'z') {
        angleTok = parts[1];
      } else if (parts.length === 4) {
        const ax = parseFloat(parts[0]);
        const ay = parseFloat(parts[1]);
        const az = parseFloat(parts[2]);
        if (Math.abs(ax) < 1e-6 && Math.abs(ay) < 1e-6 && Math.abs(az) > 1e-6) {
          sign = az < 0 ? -1 : 1;
          angleTok = parts[3];
        } else {
          return 0;
        }
      } else {
        return 0;
      }
      const m = angleTok.match(/^([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(deg|rad|grad|turn)$/i);
      if (!m) return 0;
      const val = parseFloat(m[1]);
      if (!Number.isFinite(val)) return 0;
      const unit = m[2].toLowerCase();
      let deg = val;
      if (unit === 'rad') deg = val * (180.0 / Math.PI);
      else if (unit === 'grad') deg = val * 0.9;
      else if (unit === 'turn') deg = val * 360.0;
      return sign * deg;
    };

    const getOwnRotationDeg = (cs) => {
      if (!cs || cs.display === 'inline' || cs.display === 'contents') return 0;
      let deg = 0;
      if (cs.rotate && cs.rotate !== 'none') {
        deg += parseCssAngleDeg(cs.rotate);
      }
      const t = cs.transform;
      if (t && t !== 'none') {
        const m2 = t.match(/^matrix\(([^)]+)\)$/);
        if (m2) {
          const p = m2[1].split(',').map(Number);
          if (p.length === 6 && p.every(Number.isFinite)) {
            deg += Math.atan2(p[1], p[0]) * (180.0 / Math.PI);
          }
        } else {
          const m3 = t.match(/^matrix3d\(([^)]+)\)$/);
          if (m3) {
            const p = m3[1].split(',').map(Number);
            if (p.length === 16 && p.every(Number.isFinite)) {
              deg += Math.atan2(p[1], p[0]) * (180.0 / Math.PI);
            }
          }
        }
      }
      return deg;
    };

    const getVisualTextRotationDeg = (el) => {
      let cur = el;
      let total = 0;
      while (cur && cur !== slide) {
        total += getOwnRotationDeg(getComputedStyle(cur));
        cur = cur.parentElement;
      }
      let norm = ((total + 180) % 360 + 360) % 360 - 180;
      if (norm <= -180) norm += 360;
      return Math.abs(norm) > 0.5 ? Math.round(norm * 100) / 100 : 0;
    };

    const hasTransformedAncestor = (el) => {
      let cur = el.parentElement;
      while (cur && cur !== slide) {
        if (parseTransformInfo(getComputedStyle(cur)).hasAnyCssTransform) {
          return true;
        }
        cur = cur.parentElement;
      }
      return false;
    };

    const createsAutoStackingContext = (cs) => {
      if (parseTransformInfo(cs).hasAnyCssTransform) return true;
      if (parseFloat(cs.opacity || '1') < 0.999) return true;
      if (cs.filter && cs.filter !== 'none') return true;
      if (cs.clipPath && cs.clipPath !== 'none') return true;
      if ((cs.maskImage && cs.maskImage !== 'none') || (cs.webkitMaskImage && cs.webkitMaskImage !== 'none')) return true;
      if (cs.isolation === 'isolate') return true;
      if (cs.mixBlendMode && cs.mixBlendMode !== 'normal') return true;
      return false;
    };

    const isFlexOrGridChild = (node) => {
      const parent = node && node.parentElement;
      if (!parent) return false;
      const d = getComputedStyle(parent).display;
      return d === 'flex' || d === 'inline-flex' || d === 'grid' || d === 'inline-grid';
    };

    // Compute CSS stacking context chain, positioned-subtree anchor, and integer stackPath for true paint ordering
    const getStackingInfo = (el) => {
      const scChain = [];
      let cur = el;
      let isSelfSc = false;
      let posAnchorOrder = 0;
      let hitSc = false;
      while (cur && cur !== slide && cur !== document.documentElement) {
        const cs = getComputedStyle(cur);
        const pos = cs.position;
        const zi = cs.zIndex;
        let pushed = false;
        if ((pos !== 'static' || isFlexOrGridChild(cur)) && zi !== 'auto') {
          const z = parseInt(zi, 10);
          if (!Number.isNaN(z)) {
            scChain.push({ z, order: elDocOrder.get(cur) || 0 });
            pushed = true;
          }
        }
        if (!pushed && createsAutoStackingContext(cs)) {
          scChain.push({ z: 0, order: elDocOrder.get(cur) || 0 });
          pushed = true;
        }
        if (pushed) {
          if (cur === el) isSelfSc = true;
          hitSc = true;
        } else if (!hitSc && posAnchorOrder === 0 && pos !== 'static') {
          posAnchorOrder = elDocOrder.get(cur) || 0;
        }
        cur = cur.parentElement;
      }
      scChain.reverse();
      return {
        stackPath: scChain.length ? scChain.map((s) => s.z) : [0],
        scChain,
        elOrder: elDocOrder.get(el) || 0,
        isSelfSc,
        posAnchorOrder,
      };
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

    // Reuse normal image/text extraction. A chrome text box has an explicit
    // canvas anchor, distinct from the glyph range and its font-dependent leading.
    const chromeMeta = (el) => {
      if (el.parentElement !== slide || el.dataset.oilOwned !== 'chrome') return {};
      return { chrome: {
        role: el.dataset.role,
        oid: el.dataset.oid,
        rect: toStageRect(el.getBoundingClientRect()),
      } };
    };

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
        if (tag === 'HEADER' || cur.getAttribute('data-oil-owned') === 'chrome' || (cur.classList && cur.classList.contains('slide-header'))) {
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

    // Assign deterministic capture IDs for elements that need Playwright screenshot capture
    let captureCounter = 0;
    const tagForCapture = (el) => {
      const id = `h2p-${slideIdx}-${++captureCounter}`;
      el.setAttribute('data-h2p-id', id);
      return id;
    };

    const items = [];
    const itemStackInfo = new WeakMap();
    const pushItem = (item, stackInfo) => {
      itemStackInfo.set(item, stackInfo);
      items.push(item);
    };
    const droppedImages = [];
    let domOrder = 0;
    let fullBleedImgCount = 0;

    const parseObjectPosition = (rawPos, boxW, boxH) => {
      const clamp01 = (v) => Math.max(0.0, Math.min(1.0, v));
      const round4 = (v) => Math.round(clamp01(v) * 10000) / 10000;
      const s = String(rawPos || '50% 50%').trim().toLowerCase();
      if (!s) return { posX: 0.5, posY: 0.5 };
      const tokens = s.split(/\s+/).filter(Boolean);
      const parseToken = (tok, dim, axis) => {
        if (tok === 'center') return 0.5;
        if (axis === 'x') {
          if (tok === 'left') return 0.0;
          if (tok === 'right') return 1.0;
        } else {
          if (tok === 'top') return 0.0;
          if (tok === 'bottom') return 1.0;
        }
        if (tok.endsWith('%')) {
          const pct = parseFloat(tok);
          return Number.isFinite(pct) ? clamp01(pct / 100.0) : 0.5;
        }
        if (tok.endsWith('px')) {
          const px = parseFloat(tok);
          if (Number.isFinite(px) && dim > 0) return clamp01(px / dim);
          return 0.5;
        }
        const num = parseFloat(tok);
        return Number.isFinite(num) ? clamp01(num) : 0.5;
      };
      if (tokens.length === 1) {
        const t = tokens[0];
        if (t === 'top' || t === 'bottom') {
          return { posX: 0.5, posY: round4(parseToken(t, boxH, 'y')) };
        }
        return { posX: round4(parseToken(t, boxW, 'x')), posY: 0.5 };
      }
      let tx = tokens[0];
      let ty = tokens[1];
      if ((tx === 'top' || tx === 'bottom') && (ty === 'left' || ty === 'right' || ty === 'center')) {
        const tmp = tx; tx = ty; ty = tmp;
      }
      return {
        posX: round4(parseToken(tx, boxW, 'x')),
        posY: round4(parseToken(ty, boxH, 'y')),
      };
    };

    const parseBoxShadow = (rawShadow, effOpacity) => {
      if (!rawShadow || rawShadow === 'none') return null;
      // Split comma-separated shadow layers without breaking rgba(...)
      const layers = [];
      let depth = 0;
      let start = 0;
      for (let i = 0; i < rawShadow.length; i++) {
        const ch = rawShadow[i];
        if (ch === '(') depth++;
        else if (ch === ')') depth = Math.max(0, depth - 1);
        else if (ch === ',' && depth === 0) {
          layers.push(rawShadow.slice(start, i).trim());
          start = i + 1;
        }
      }
      layers.push(rawShadow.slice(start).trim());

      const colorRe = /rgba?\([^)]+\)|#[0-9a-fA-F]{3,8}/;
      for (const layer of layers) {
        if (!layer || /\binset\b/i.test(layer)) continue;
        const cm = layer.match(colorRe);
        const colorStr = cm ? cm[0] : 'rgba(0, 0, 0, 0.16)';
        const alpha = parseAlpha(colorStr) * (typeof effOpacity === 'number' ? effOpacity : 1.0);
        if (alpha <= 0.005) continue;
        const withoutColor = cm ? layer.replace(cm[0], ' ') : layer;
        const nums = [];
        const numRe = /([+-]?(?:\d+\.?\d*|\.\d+))px\b|(?<!\S)0(?!\S)/g;
        let nm;
        while ((nm = numRe.exec(withoutColor)) !== null) {
          nums.push(nm[1] !== undefined ? parseFloat(nm[1]) : 0.0);
        }
        if (nums.length < 2) continue;
        const offsetX = nums[0] || 0.0;
        const offsetY = nums[1] || 0.0;
        const blur = Math.max(0.0, nums[2] || 0.0);
        const spread = nums[3] || 0.0;
        if (Math.abs(offsetX) < 0.1 && Math.abs(offsetY) < 0.1 && blur < 0.1 && Math.abs(spread) < 0.1) {
          continue;
        }
        return {
          color: colorStr,
          offsetX: Math.round(offsetX * 100) / 100,
          offsetY: Math.round(offsetY * 100) / 100,
          blur: Math.round(blur * 100) / 100,
          spread: Math.round(spread * 100) / 100,
          alpha: Math.round(Math.max(0.0, Math.min(1.0, alpha)) * 10000) / 10000,
        };
      }
      return null;
    };

    const getInheritedSlotMeta = (el, r) => {
      let radiusPx = 0.0;
      let complexRadius = false;
      let slotShadow = null;
      let shadowOwnedByParentBox = false;
      let inMediaSlot = false;
      let cur = el.parentElement;
      while (cur && cur !== slide) {
        const acs = getComputedStyle(cur);
        const isSlot = Boolean(cur.hasAttribute && cur.hasAttribute('data-media-slot'));
        if (isSlot) inMediaSlot = true;
        const clips = (
          acs.overflow === 'hidden' ||
          acs.overflowX === 'hidden' ||
          acs.overflowY === 'hidden' ||
          acs.overflow === 'clip' ||
          acs.overflowX === 'clip' ||
          acs.overflowY === 'clip'
        );
        if ((clips || isSlot) && radiusPx < 0.5) {
          const ap = getAncestorPaddingBoxStage(cur, acs);
          const snugAllFour = (
            Math.abs(r.x - ap.left) <= 4.5 &&
            Math.abs(r.y - ap.top) <= 4.5 &&
            Math.abs((r.x + r.w) - ap.right) <= 4.5 &&
            Math.abs((r.y + r.h) - ap.bottom) <= 4.5
          );
          if (snugAllFour) {
            const prStage = toStageRect(cur.getBoundingClientRect());
            const ancRadInfo = analyzeRadiusInfo(acs, prStage.w, prStage.h);
            const ancRad = parseRadiusPx(acs, prStage.w, prStage.h);
            if (ancRad >= 0.5) {
              const bL = acs.borderLeftStyle !== 'none' ? (parseFloat(acs.borderLeftWidth) || 0) : 0;
              const bR = acs.borderRightStyle !== 'none' ? (parseFloat(acs.borderRightWidth) || 0) : 0;
              const bT = acs.borderTopStyle !== 'none' ? (parseFloat(acs.borderTopWidth) || 0) : 0;
              const bB = acs.borderBottomStyle !== 'none' ? (parseFloat(acs.borderBottomWidth) || 0) : 0;
              const minB = Math.min(bL, bR, bT, bB);
              radiusPx = Math.max(0.0, Math.round((ancRad - minB) * 100) / 100);
              complexRadius = ancRadInfo.needsComplexRadius;
            }
          }
        }
        if (isSlot && !slotShadow) {
          const ancEffOp = getEffectiveOpacity(cur);
          const parsedSh = parseBoxShadow(acs.boxShadow, ancEffOp);
          if (parsedSh) {
            slotShadow = parsedSh;
            const ancBgAlpha = parseAlpha(acs.backgroundColor) * ancEffOp;
            const ancHasBorder = (
              (acs.borderTopStyle !== 'none' && (parseFloat(acs.borderTopWidth) || 0) > 0.1 && parseAlpha(acs.borderTopColor) * ancEffOp > 0.01) ||
              (acs.borderRightStyle !== 'none' && (parseFloat(acs.borderRightWidth) || 0) > 0.1 && parseAlpha(acs.borderRightColor) * ancEffOp > 0.01) ||
              (acs.borderBottomStyle !== 'none' && (parseFloat(acs.borderBottomWidth) || 0) > 0.1 && parseAlpha(acs.borderBottomColor) * ancEffOp > 0.01) ||
              (acs.borderLeftStyle !== 'none' && (parseFloat(acs.borderLeftWidth) || 0) > 0.1 && parseAlpha(acs.borderLeftColor) * ancEffOp > 0.01)
            );
            shadowOwnedByParentBox = Boolean(ancBgAlpha > 0.01 || ancHasBorder);
          }
        }
        cur = cur.parentElement;
      }
      return { radiusPx, complexRadius, slotShadow, shadowOwnedByParentBox, inMediaSlot };
    };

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
            const ap = getAncestorPaddingBoxStage(cur, cs);
            const snugAllFour = (
              Math.abs(r.x - ap.left) <= 4.5 &&
              Math.abs(r.y - ap.top) <= 4.5 &&
              Math.abs((r.x + r.w) - ap.right) <= 4.5 &&
              Math.abs((r.y + r.h) - ap.bottom) <= 4.5
            );
            if (!snugAllFour) {
              // Partial rounded-corner clip (e.g. top-half card header image) still needs capture
              if (Math.abs(r.x - pr.x) < 4 || Math.abs(r.y - pr.y) < 4 || Math.abs((r.x + r.w) - (pr.x + pr.w)) < 4 || Math.abs((r.y + r.h) - (pr.y + pr.h)) < 4) {
                return true;
              }
            }
          }
        }
        cur = cur.parentElement;
      }
      return false;
    };

    const isOverflowClipVal = (v) => v === 'hidden' || v === 'clip' || v === 'scroll' || v === 'auto';

    const getAncestorPaddingBoxStage = (anc, acs) => {
      const prStage = toStageRect(anc.getBoundingClientRect());
      if (parseTransformInfo(acs).hasTransform) {
        return {
          left: prStage.x,
          right: prStage.x + prStage.w,
          top: prStage.y,
          bottom: prStage.y + prStage.h,
          w: prStage.w,
          h: prStage.h,
        };
      }
      const bL = acs.borderLeftStyle !== 'none' ? (parseFloat(acs.borderLeftWidth) || 0) : 0;
      const bR = acs.borderRightStyle !== 'none' ? (parseFloat(acs.borderRightWidth) || 0) : 0;
      const bT = acs.borderTopStyle !== 'none' ? (parseFloat(acs.borderTopWidth) || 0) : 0;
      const bB = acs.borderBottomStyle !== 'none' ? (parseFloat(acs.borderBottomWidth) || 0) : 0;
      return {
        left: prStage.x + bL,
        right: prStage.x + prStage.w - bR,
        top: prStage.y + bT,
        bottom: prStage.y + prStage.h - bB,
        w: prStage.w,
        h: prStage.h,
      };
    };

    const isDiamondClippedByAncestor = (el, rawRect) => {
      const dStage = toStageRect(rawRect);
      let cur = el.parentElement;
      while (cur && cur !== slide) {
        const acs = getComputedStyle(cur);
        if (
          (acs.clipPath && acs.clipPath !== 'none') ||
          (acs.maskImage && acs.maskImage !== 'none') ||
          (acs.webkitMaskImage && acs.webkitMaskImage !== 'none')
        ) {
          return true;
        }
        const clipsX = isOverflowClipVal(acs.overflowX) || isOverflowClipVal(acs.overflow);
        const clipsY = isOverflowClipVal(acs.overflowY) || isOverflowClipVal(acs.overflow);
        if (clipsX || clipsY) {
          const pb = getAncestorPaddingBoxStage(cur, acs);
          if (
            (clipsX && (dStage.x < pb.left - 0.5 || dStage.x + dStage.w > pb.right + 0.5)) ||
            (clipsY && (dStage.y < pb.top - 0.5 || dStage.y + dStage.h > pb.bottom + 0.5))
          ) {
            return true;
          }
          if (parseRadiusPx(acs, pb.w, pb.h) >= 2.0) {
            return true;
          }
        }
        cur = cur.parentElement;
      }
      return false;
    };

    const establishesFixedCB = (acs) => (
      parseTransformInfo(acs).hasAnyCssTransform ||
      (acs.filter && acs.filter !== 'none') ||
      (acs.backdropFilter && acs.backdropFilter !== 'none') ||
      (acs.webkitBackdropFilter && acs.webkitBackdropFilter !== 'none') ||
      (acs.perspective && acs.perspective !== 'none')
    );

    const establishesAbsCB = (acs) => acs.position !== 'static' || establishesFixedCB(acs);

    const computeAtomicCaptureRect = (el, baseRect) => {
      const ecs = getComputedStyle(el);
      const elClipsX = isOverflowClipVal(ecs.overflowX) || isOverflowClipVal(ecs.overflow);
      const elClipsY = isOverflowClipVal(ecs.overflowY) || isOverflowClipVal(ecs.overflow);
      if (elClipsX && elClipsY) {
        return { rect: baseRect, captureClip: false };
      }
      let minX = baseRect.x;
      let minY = baseRect.y;
      let maxX = baseRect.x + baseRect.w;
      let maxY = baseRect.y + baseRect.h;
      for (const desc of Array.from(el.querySelectorAll('*'))) {
        if (isControlOrIgnored(desc)) continue;
        const dcs = getComputedStyle(desc);
        if (dcs.display === 'none' || dcs.visibility === 'hidden') continue;
        if (getEffectiveOpacity(desc) <= 0.01) continue;
        const dr = toStageRect(desc.getBoundingClientRect());
        if (dr.w <= 0.5 || dr.h <= 0.5) continue;
        let x1 = dr.x;
        let y1 = dr.y;
        let x2 = dr.x + dr.w;
        let y2 = dr.y + dr.h;
        let curPos = dcs.position;
        let anc = desc.parentElement;
        while (anc) {
          const acs = getComputedStyle(anc);
          let skipsAnc = false;
          if (curPos === 'fixed') {
            if (!establishesFixedCB(acs)) skipsAnc = true;
          } else if (curPos === 'absolute') {
            if (!establishesAbsCB(acs)) skipsAnc = true;
          }
          if (!skipsAnc) {
            const cX = isOverflowClipVal(acs.overflowX) || isOverflowClipVal(acs.overflow);
            const cY = isOverflowClipVal(acs.overflowY) || isOverflowClipVal(acs.overflow);
            if (cX || cY) {
              const pb = getAncestorPaddingBoxStage(anc, acs);
              if (cX) {
                x1 = Math.max(x1, pb.left);
                x2 = Math.min(x2, pb.right);
              }
              if (cY) {
                y1 = Math.max(y1, pb.top);
                y2 = Math.min(y2, pb.bottom);
              }
            }
            curPos = acs.position;
          }
          if (anc === el) break;
          anc = anc.parentElement;
        }
        if (x2 - x1 > 0.5 && y2 - y1 > 0.5) {
          minX = Math.min(minX, x1);
          minY = Math.min(minY, y1);
          maxX = Math.max(maxX, x2);
          maxY = Math.max(maxY, y2);
        }
      }
      const captureClip = (
        minX < baseRect.x - 0.5 ||
        minY < baseRect.y - 0.5 ||
        maxX > baseRect.x + baseRect.w + 0.5 ||
        maxY > baseRect.y + baseRect.h + 0.5
      );
      return {
        rect: { x: minX, y: minY, w: maxX - minX, h: maxY - minY },
        captureClip,
      };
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
        const stackInfo = getStackingInfo(el);
        const stackPath = stackInfo.stackPath;
        const motion = getMotionMeta(el);

        if (tag === 'SVG') {
          if (isVisibleRect(r)) {
            const cid = tagForCapture(el);
            pushItem({
              kind: 'svg',
              captureId: cid,
              rect: r,
              stackPath,
              domOrder: ++domOrder,
              motion,
            }, stackInfo);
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
              pushItem({
                kind: 'table',
                rect: r,
                nRows: gridRows.length,
                nCols: maxCols,
                rows: gridRows,
                stackPath,
                domOrder: ++domOrder,
                motion,
              }, stackInfo);
              continue;
            }
          }
        }

        if (tag === 'IMG') {
          if (isVisibleRect(r)) {
            if (el.complete && el.naturalWidth > 0) {
              const tf = parseTransformInfo(cs);
              const ownRadInfo = analyzeRadiusInfo(cs, r.w, r.h);
              const ownRadiusPx = parseRadiusPx(cs, r.w, r.h);
              const slotMeta = getInheritedSlotMeta(el, r);
              const radiusPx = ownRadiusPx >= 0.5 ? Math.round(ownRadiusPx * 100) / 100 : slotMeta.radiusPx;
              const hasComplexRadius = (ownRadiusPx >= 0.5 && ownRadInfo.needsComplexRadius) || (ownRadiusPx < 0.5 && slotMeta.complexRadius);
              const rawObjectFit = (cs.objectFit || 'fill').trim().toLowerCase();
              const objectFit = (
                rawObjectFit === 'cover' ||
                rawObjectFit === 'contain' ||
                rawObjectFit === 'fill' ||
                rawObjectFit === 'none' ||
                rawObjectFit === 'scale-down'
              ) ? rawObjectFit : 'fill';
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
              const contentW = Math.max(1, r.w - bl - br);
              const contentH = Math.max(1, r.h - bt - bb);
              const { posX, posY } = parseObjectPosition(cs.objectPosition, contentW, contentH);
              const ownShadow = parseBoxShadow(cs.boxShadow, effOpacity);
              const slotShadow = ownShadow || slotMeta.slotShadow || null;
              const shadowOwnedByParentBox = ownShadow ? false : slotMeta.shadowOwnedByParentBox;
              const rawSrc = el.currentSrc || el.getAttribute('src') || '';
              const attrSrc = el.getAttribute('src') || '';
              const isSvgUrl = (u) => {
                const s = String(u || '').trim();
                if (!s) return false;
                if (/^data:image\/svg\+xml\b/i.test(s)) return true;
                const clean = s.split(/[?#]/, 1)[0];
                return /\.svgz?$/i.test(clean);
              };
              const isSvg = isSvgUrl(rawSrc) || isSvgUrl(attrSrc);
              const isRemoteHttp = /^https?:\/\//i.test(rawSrc) && !/^http:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?\//i.test(rawSrc);
              const hasFilter = cs.filter && cs.filter !== 'none';
              const hasClip = (cs.clipPath && cs.clipPath !== 'none') || isClippedByAncestor(el, r);
              const hasOwnRoundedBorder = hasAnyBorder && ownRadiusPx >= 1.5;
              // Ink alignment may put the transparent padding of a logo outside
              // the slide. Native pictures can retain those negative coordinates.
              const meta = chromeMeta(el);
              const outside = r.x < -1 || r.y < -1 || r.x + r.w > canvasW + 1 || r.y + r.h > canvasH + 1;
              const needsCapture = Boolean(
                isSvg ||
                isRemoteHttp ||
                tf.hasTransform ||
                hasTransformedAncestor(el) ||
                hasFilter ||
                hasClip ||
                hasComplexRadius ||
                hasOwnRoundedBorder ||
                effOpacity < 0.99 ||
                (outside && meta.chrome?.role !== 'logo')
              );
              const isFullBleedImg = (
                r.x <= 2 && r.y <= 2 && r.w >= canvasW - 4 && r.h >= canvasH - 4
              );
              if (isFullBleedImg) fullBleedImgCount++;
              const cid = (needsCapture || isFullBleedImg) ? tagForCapture(el) : null;
              const imgItem = {
                ...meta,
                kind: 'img',
                captureId: cid,
                src: rawSrc,
                naturalWidth: el.naturalWidth,
                naturalHeight: el.naturalHeight,
                opacity: effOpacity,
                objectFit,
                posX,
                posY,
                radiusPx,
                rect: r,
                needsCapture,
                stackPath,
                domOrder: ++domOrder,
                motion,
              };
              if (slotMeta.inMediaSlot) {
                imgItem.inMediaSlot = true;
              }
              if (slotShadow) {
                imgItem.slotShadow = slotShadow;
                if (shadowOwnedByParentBox) {
                  imgItem.shadowOwnedByParentBox = true;
                }
              }
              if (isSvg) {
                imgItem.isSvg = true;
              }
              if (hasAnyBorder) {
                imgItem.borders = {
                  top: [bt, btc],
                  right: [br, brc],
                  bottom: [bb, bbc],
                  left: [bl, blc],
                };
                imgItem.borderStyles = {
                  top: cs.borderTopStyle || 'solid',
                  right: cs.borderRightStyle || 'solid',
                  bottom: cs.borderBottomStyle || 'solid',
                  left: cs.borderLeftStyle || 'solid',
                };
              }
              pushItem(imgItem, stackInfo);
            } else {
              droppedImages.push({
                src: el.currentSrc || el.getAttribute('src') || '',
                complete: Boolean(el.complete),
                naturalWidth: Number(el.naturalWidth || 0),
                naturalHeight: Number(el.naturalHeight || 0),
                rect: r,
              });
            }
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
              pushItem({
                kind: 'transformed_visual',
                captureId: cid,
                rect: r,
                rotationDeg: tf.rotationDeg,
                hasSkew: tf.hasSkew,
                hideChildren: false,
                stackPath,
                domOrder: ++domOrder,
                motion,
              }, stackInfo);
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
              pushItem({
                kind: 'transformed_visual',
                captureId: cid,
                rect: r,
                rotationDeg: tf.rotationDeg,
                hasSkew: tf.hasSkew,
                hideChildren: false,
                stackPath,
                domOrder: ++domOrder,
                motion,
              }, stackInfo);
              continue;
            }
          }

          if (tf.hasTransform && (hasBgImage || bgAlpha > 0.01 || hasAnyBorder)) {
            const rotMod90 = ((tf.rotationDeg % 90) + 90) % 90;
            const layoutW = el.offsetWidth || 0;
            const layoutH = el.offsetHeight || 0;
            const minLayout = Math.min(layoutW, layoutH);
            const hasClipOrMask = (
              (cs.clipPath && cs.clipPath !== 'none') ||
              (cs.maskImage && cs.maskImage !== 'none') ||
              (cs.webkitMaskImage && cs.webkitMaskImage !== 'none')
            );
            const hasShadowOrFilter = (
              (cs.boxShadow && cs.boxShadow !== 'none') ||
              (cs.filter && cs.filter !== 'none')
            );
            const bgColorRepresentable = (bgAlpha <= 0.01) || isRepresentableColor(cs.backgroundColor);
            const isSmallDiamond = (
              !hasInnerText &&
              el.children.length === 0 &&
              cs.display !== 'inline' &&
              !hasBgImage &&
              bgColorRepresentable &&
              !tf.hasSkew &&
              !tf.hasIndividualTransform &&
              tf.isUniformScale &&
              !hasClipOrMask &&
              !isDiamondClippedByAncestor(el, rawRect) &&
              !hasShadowOrFilter &&
              !hasTransformedAncestor(el) &&
              radiusPx < 1.5 &&
              layoutW > 0 &&
              layoutH > 0 &&
              Math.abs(layoutW - layoutH) <= Math.max(0.5, 0.05 * minLayout) &&
              Math.abs(r.w - r.h) <= 2.0 &&
              Math.max(r.w, r.h) <= 80 &&
              Math.abs(rotMod90 - 45) <= 2.5
            );
            const borderStyleSupported = (
              cs.borderTopStyle === 'solid' ||
              cs.borderTopStyle === 'dashed' ||
              cs.borderTopStyle === 'dotted'
            );
            const isUnscaledForBorder = (
              Math.abs(tf.len1 - 1.0) <= 0.05 && Math.abs(tf.len2 - 1.0) <= 0.05
            );
            const hasUniformOrNoBorder = (
              !hasAnyBorder ||
              (
                isUnscaledForBorder &&
                borderStyleSupported &&
                isRepresentableColor(btc) &&
                bt > 0.1 && br > 0.1 && bb > 0.1 && bl > 0.1 &&
                Math.abs(bt - br) < 0.2 && Math.abs(bt - bb) < 0.2 && Math.abs(bt - bl) < 0.2 &&
                btc === brc && btc === bbc && btc === blc &&
                cs.borderTopStyle === cs.borderRightStyle &&
                cs.borderTopStyle === cs.borderBottomStyle &&
                cs.borderTopStyle === cs.borderLeftStyle
              )
            );
            if (isSmallDiamond && hasUniformOrNoBorder) {
              pushItem({
                kind: 'box',
                shape: 'diamond',
                rect: r,
                backgroundColor: cs.backgroundColor,
                bgAlpha,
                opacity: effOpacity,
                radiusPx: 0,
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
              }, stackInfo);
              continue;
            }
            const hasNestedImg = Boolean(el.querySelector('img'));
            const splitForNestedImg = hasNestedImg && effOpacity >= 0.999;
            const isAtomicCapture = !hasInnerText && !splitForNestedImg;
            const atomicBounds = isAtomicCapture ? computeAtomicCaptureRect(el, r) : { rect: r, captureClip: false };
            const cid = tagForCapture(el);
            const tfItem = {
              kind: 'transformed_visual',
              captureId: cid,
              rect: atomicBounds.rect,
              rotationDeg: tf.rotationDeg,
              hasSkew: tf.hasSkew,
              hideChildren: hasInnerText || splitForNestedImg,
              stackPath,
              domOrder: ++domOrder,
              motion,
            };
            if (atomicBounds.captureClip) {
              tfItem.captureClip = true;
            }
            pushItem(tfItem, stackInfo);
            // Visual-only decorative transformed element (or opacity<1 group without inner text) is captured atomically as 2x transparent PNG
            if (isAtomicCapture) {
              continue;
            }
          } else if (hasBgImage) {
            const isThinLine = Math.min(r.w, r.h) <= 4.5;
            if (isThinLine) {
              // Extract first color in gradient for crisp native thin rule
              const cm = cs.backgroundImage.match(/rgba?\([^)]+\)|#[0-9a-fA-F]{3,8}/);
              pushItem({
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
              }, stackInfo);
            } else {
              const cid = tagForCapture(el);
              pushItem({
                kind: 'gradient_box',
                captureId: cid,
                rect: r,
                hasChildren: el.childNodes.length > 0,
                stackPath,
                domOrder: ++domOrder,
                motion,
              }, stackInfo);
            }
          } else if (bgAlpha > 0.01 || hasAnyBorder) {
            const isMediaSlotBox = Boolean(el.hasAttribute && el.hasAttribute('data-media-slot'));
            const boxItem = {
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
            };
            if (isMediaSlotBox) {
              boxItem.isMediaSlot = true;
              const parsedShadow = parseBoxShadow(cs.boxShadow, effOpacity);
              if (parsedShadow) {
                boxItem.boxShadow = parsedShadow;
              }
            }
            pushItem(boxItem, stackInfo);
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
                pushItem({
                  kind: 'box',
                  rect: pr,
                  backgroundColor: pcs.backgroundColor,
                  bgAlpha: pBgAlpha,
                  opacity: effOpacity * parseFloat(pcs.opacity || '1'),
                  radiusPx: parseRadiusPx(pcs, pr.w, pr.h),
                  borders: { top: [0, ''], right: [0, ''], bottom: [0, ''], left: [0, ''] },
                  stackPath,
                  domOrder: ++domOrder,
                }, stackInfo);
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
        if (Math.abs(getOwnRotationDeg(cs)) > 0.5) return cur;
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
    const slideCssToStageX = slide.offsetWidth > 0 ? (canvasW / slide.offsetWidth) : 1.0;
    const slideCssToStageY = slide.offsetHeight > 0 ? (canvasH / slide.offsetHeight) : slideCssToStageX;

    const isPreservingSpaces = (ws) => (
      ws === 'pre' || ws === 'pre-wrap' || ws === 'break-spaces'
    );
    const isPreservingNewlines = (ws) => (
      ws === 'pre' || ws === 'pre-wrap' || ws === 'pre-line' || ws === 'break-spaces'
    );
    // Collapsible HTML ASCII whitespace only (excludes NBSP \u00A0, \u202F, \u2007, \u3000)
    const isPureCollapsibleAsciiWs = (s) => /^[ \t\r\n\f]+$/.test(s);
    const hasCollapsibleAsciiWs = (s) => /[ \t\r\n\f]/.test(s);

    const parseScaleToken = (tok) => {
      if (!tok) return NaN;
      const v = parseFloat(tok);
      if (!Number.isFinite(v)) return NaN;
      return tok.endsWith('%') ? (v / 100.0) : v;
    };
    const getVisualTextScale = (el) => {
      let cur = el;
      let sx = slideCssToStageX;
      let sy = slideCssToStageY;
      while (cur && cur !== slide) {
        const cs = getComputedStyle(cur);
        // Per CSS Transforms spec, non-replaced inline / display:contents boxes are not transformable.
        const isTransformable = cs.display !== 'inline' && cs.display !== 'contents';
        if (isTransformable) {
          const sc = (cs.scale || '').trim();
          if (sc && sc !== 'none') {
            const parts = sc.split(/\s+/);
            const fx = Math.abs(parseScaleToken(parts[0]));
            const fy = parts.length >= 2 ? Math.abs(parseScaleToken(parts[1])) : fx;
            if (Number.isFinite(fx) && fx > 0) sx *= fx;
            if (Number.isFinite(fy) && fy > 0) sy *= fy;
          }
          const t = cs.transform;
          if (t && t !== 'none') {
            const m2 = t.match(/^matrix\(([^)]+)\)$/);
            if (m2) {
              const p = m2[1].split(',').map((v) => parseFloat(v.trim()));
              if (p.length === 6 && p.every(Number.isFinite)) {
                const fx = Math.hypot(p[0], p[1]);
                const fy = Math.hypot(p[2], p[3]);
                if (fx > 0) sx *= fx;
                if (fy > 0) sy *= fy;
              }
            } else {
              const m3 = t.match(/^matrix3d\(([^)]+)\)$/);
              if (m3) {
                const p = m3[1].split(',').map((v) => parseFloat(v.trim()));
                if (p.length === 16 && p.every(Number.isFinite)) {
                  const fx = Math.hypot(p[0], p[1], p[2]);
                  const fy = Math.hypot(p[4], p[5], p[6]);
                  if (fx > 0) sx *= fx;
                  if (fy > 0) sy *= fy;
                }
              }
            }
          }
        }
        cur = cur.parentElement;
      }
      return { sx, sy };
    };

    const getBlockContentWidth = (blockEl, bcs, isRotated = false) => {
      const padL = parseFloat(bcs.paddingLeft) || 0;
      const padR = parseFloat(bcs.paddingRight) || 0;
      const bL = parseFloat(bcs.borderLeftWidth) || 0;
      const bR = parseFloat(bcs.borderRightWidth) || 0;
      if (isRotated) {
        if (blockEl && blockEl.clientWidth > 0) {
          const vs = getVisualTextScale(blockEl);
          return Math.max(0, (blockEl.clientWidth - padL - padR) * vs.sx);
        }
        return 0;
      }
      if (blockEl && typeof blockEl.getBoundingClientRect === 'function') {
        const br = toStageRect(blockEl.getBoundingClientRect());
        if (br.w > 0) {
          const visualScaleX = blockEl.offsetWidth > 0 ? (br.w / blockEl.offsetWidth) : slideCssToStageX;
          return Math.max(0, br.w - (padL + padR + bL + bR) * visualScaleX);
        }
      }
      if (blockEl && blockEl.clientWidth > 0) {
        return Math.max(0, (blockEl.clientWidth - padL - padR) * slideCssToStageX);
      }
      return 0;
    };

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
      const preservesSpaces = isPreservingSpaces(pcs.whiteSpace);
      const preservesNewlines = isPreservingNewlines(pcs.whiteSpace);
      if (rawVal.length === 0) continue;

      const isCollapsibleAsciiOnly = !preservesSpaces && isPureCollapsibleAsciiWs(rawVal);
      let wsProbeRect = null;
      if (isCollapsibleAsciiOnly) {
        if (preservesNewlines && /[\r\n]/.test(rawVal)) {
          // Pure newline/space node in pre-line: breaks lines via seam scan, no visible glyph
          continue;
        }
        const probeRange = document.createRange();
        probeRange.setStart(textNode, 0);
        probeRange.setEnd(textNode, rawVal.length);
        const probeRects = probeRange.getClientRects();
        if (!probeRects || probeRects.length === 0 || probeRects[0].width <= 0.2) continue;
        const pr = toStageRect(probeRects[0]);
        if (!(pr.w > 0.2 && pr.h > 0.2 && isVisibleRect(pr))) continue;
        wsProbeRect = pr;
      }

      const parentRect = toStageRect(parentEl.getBoundingClientRect());
      if (isVisibleRect(parentRect) && rawVal.trim().length > 0) {
        hasVisibleText = true;
      }

      const blockEl = getBlockContainer(parentEl);
      if (!blockGroups.has(blockEl)) {
        const bcs = getComputedStyle(blockEl);
        const direction = (bcs.direction || 'ltr').toLowerCase() === 'rtl' ? 'rtl' : 'ltr';
        let align = (bcs.textAlign || 'start').toLowerCase();
        if (align === 'start') align = direction === 'rtl' ? 'right' : 'left';
        if (align === 'end') align = direction === 'rtl' ? 'left' : 'right';
        // Check flex centering when textAlign is start/left inside centered flex pill/button
        if ((bcs.display === 'flex' || bcs.display === 'inline-flex') && bcs.justifyContent === 'center' && blockEl.children.length === 0) {
          align = 'center';
        }
        const blockStackInfo = getStackingInfo(blockEl);
        const rotationDeg = getVisualTextRotationDeg(blockEl);
        const slotAnc = (parentEl.closest && parentEl.closest('[data-media-slot]')) || (blockEl.closest && blockEl.closest('[data-media-slot]'));
        const isSlotPlaceholder = Boolean(
          slotAnc && (
            (parentEl.closest && parentEl.closest('.media-slot-placeholder')) ||
            (blockEl.matches && blockEl.matches('.media-slot-placeholder')) ||
            (parentEl.closest && parentEl.closest('[class*="slot-hint"]')) ||
            (blockEl.matches && blockEl.matches('[class*="slot-hint"]')) ||
            (!slotAnc.querySelector('img') && align === 'center')
          )
        );
        blockGroups.set(blockEl, {
          blockEl,
          align,
          direction,
          rotationDeg,
          isSlotPlaceholder,
          blockWidth: getBlockContentWidth(blockEl, bcs, Math.abs(rotationDeg) > 0.5),
          stackPath: blockStackInfo.stackPath,
          stackInfo: blockStackInfo,
          domOrder: 100000 + (++blockSeq),
          motion: getMotionMeta(blockEl),
          charItems: [],
        });
      }
      const group = blockGroups.get(blockEl);
      const visualScale = getVisualTextScale(parentEl);
      const fontSize = (parseFloat(pcs.fontSize) || 24.0) * visualScale.sy;
      const parsedLh = parseFloat(pcs.lineHeight);
      const lineHeightPx = Number.isFinite(parsedLh) && parsedLh > 0 ? parsedLh * visualScale.sy : (fontSize * 1.2);
      let fontWeight = parseInt(pcs.fontWeight, 10);
      if (Number.isNaN(fontWeight)) {
        fontWeight = pcs.fontWeight === 'bold' ? 700 : 400;
      }
      const lsPx = pcs.letterSpacing === 'normal' ? 0.0 : ((parseFloat(pcs.letterSpacing) || 0.0) * visualScale.sx);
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
        lineHeightPx,
        fontWeight,
        fontStyle: pcs.fontStyle,
        color: pcs.color,
        opacity: getEffectiveOpacity(parentEl),
        letterSpacingPx: lsPx,
        styleKey,
      };

      if (isCollapsibleAsciiOnly) {
        group.charItems.push({
          ch: ' ',
          rect: wsProbeRect,
          style: styleObj,
          node: textNode,
          offset: 0,
          endOffset: rawVal.length,
          preservesSpaces: false,
          preservesNewlines,
        });
        continue;
      }

      // Measure every character's rendered client rect so we split exact visual lines!
      const range = document.createRange();
      const len = rawVal.length;
      for (let i = 0; i < len; i++) {
        const ch = rawVal[i];
        if (!preservesNewlines && (ch === '\n' || ch === '\r' || ch === '\t' || ch === '\f')) {
          // Collapsible whitespace in HTML becomes single space if it occupies width
          range.setStart(textNode, i);
          range.setEnd(textNode, i + 1);
          const rects = range.getClientRects();
          if (rects.length > 0 && rects[0].width > 0.2) {
            const cr = toStageRect(rects[0]);
            if (isVisibleRect(cr)) {
              group.charItems.push({
                ch: ' ',
                rect: cr,
                style: styleObj,
                node: textNode,
                offset: i,
                endOffset: i + 1,
                preservesSpaces: false,
                preservesNewlines: false,
              });
            }
          }
          continue;
        }
        if (preservesNewlines && (ch === '\n' || ch === '\r')) continue;

        range.setStart(textNode, i);
        range.setEnd(textNode, i + 1);
        const rects = range.getClientRects();
        if (!rects || rects.length === 0) continue;
        const cr = toStageRect(rects[0]);
        if (!preservesSpaces && cr.w <= 0.05 && ch === ' ') continue;
        if (cr.h <= 0.2) continue;
        const outCh = applyTextTransform(ch, pcs.textTransform);
        group.charItems.push({
          ch: outCh,
          rect: cr,
          style: styleObj,
          node: textNode,
          offset: i,
          endOffset: i + 1,
          preservesSpaces,
          preservesNewlines,
        });
      }
    }

    const computeJoinFromPrev = (prevLast, currFirst, prevTrimmedTrail, currTrimmedLead, blockRoot) => {
      if (!prevLast || !currFirst || !prevLast.node || !currFirst.node) {
        return (prevTrimmedTrail || currTrimmedLead) ? 'space' : 'direct';
      }
      try {
        const prevLen = (prevLast.node.nodeValue || '').length;
        const currLen = (currFirst.node.nodeValue || '').length;
        const startOff = Math.max(0, Math.min(prevLast.endOffset != null ? prevLast.endOffset : (prevLast.offset + 1), prevLen));
        const endOff = Math.max(0, Math.min(currFirst.offset, currLen));

        if (prevLast.node === currFirst.node) {
          if (startOff > endOff) return 'hard';
          const gapText = (prevLast.node.nodeValue || '').slice(startOff, endOff);
          const pEl = prevLast.node.parentElement;
          const pWs = pEl ? getComputedStyle(pEl).whiteSpace : 'normal';
          if (isPreservingNewlines(pWs) && /[\r\n]/.test(gapText)) {
            return 'hard';
          }
          if (prevTrimmedTrail || currTrimmedLead || hasCollapsibleAsciiWs(gapText)) {
            return 'space';
          }
          return 'direct';
        }

        if (typeof prevLast.node.compareDocumentPosition === 'function') {
          const relPos = prevLast.node.compareDocumentPosition(currFirst.node);
          // 2 = DOCUMENT_POSITION_PRECEDING (visual order reversed relative to DOM)
          if (relPos & 2) return 'hard';
        }

        const prevParent = prevLast.node.parentElement;
        const currParent = currFirst.node.parentElement;
        if (prevParent && currParent && getBlockContainer(prevParent) !== getBlockContainer(currParent)) {
          return 'hard';
        }

        let sawVisibleWhitespace = false;

        // 1. Check tail of prevLast.node
        const tailText = (prevLast.node.nodeValue || '').slice(startOff);
        if (tailText && prevParent && !isControlOrIgnored(prevParent) && !isHiddenTree(prevParent)) {
          const prevWs = getComputedStyle(prevParent).whiteSpace;
          if (isPreservingNewlines(prevWs) && /[\r\n]/.test(tailText)) {
            return 'hard';
          }
          if (hasCollapsibleAsciiWs(tailText)) {
            sawVisibleWhitespace = true;
          }
        }

        // 2. Walk live DOM nodes strictly between prevLast.node and currFirst.node
        const walkRoot = (blockRoot && blockRoot.contains(prevLast.node) && blockRoot.contains(currFirst.node))
          ? blockRoot
          : slide;
        const seamWalker = document.createTreeWalker(
          walkRoot,
          (NodeFilter.SHOW_ELEMENT || 1) | (NodeFilter.SHOW_TEXT || 4)
        );
        seamWalker.currentNode = prevLast.node;
        let curNode;
        while ((curNode = seamWalker.nextNode()) && curNode !== currFirst.node) {
          if (curNode.nodeType === 1) {
            if (isControlOrIgnored(curNode) || isHiddenTree(curNode)) continue;
            const tag = (curNode.tagName || '').toUpperCase();
            if (tag === 'BR' || tag === 'HR') {
              return 'hard';
            }
            const nDisp = getComputedStyle(curNode).display;
            if (isBlockDisplay(nDisp)) {
              return 'hard';
            }
          } else if (curNode.nodeType === 3) {
            const np = curNode.parentElement;
            if (!np || isControlOrIgnored(np) || isHiddenTree(np)) continue;
            const nVal = curNode.nodeValue || '';
            if (!nVal) continue;
            const nWs = getComputedStyle(np).whiteSpace;
            if (isPreservingNewlines(nWs) && /[\r\n]/.test(nVal)) {
              return 'hard';
            }
            if (hasCollapsibleAsciiWs(nVal)) {
              sawVisibleWhitespace = true;
            }
          }
        }

        // 3. Check head of currFirst.node
        const headText = (currFirst.node.nodeValue || '').slice(0, endOff);
        if (headText && currParent && !isControlOrIgnored(currParent) && !isHiddenTree(currParent)) {
          const currWs = getComputedStyle(currParent).whiteSpace;
          if (isPreservingNewlines(currWs) && /[\r\n]/.test(headText)) {
            return 'hard';
          }
          if (hasCollapsibleAsciiWs(headText)) {
            sawVisibleWhitespace = true;
          }
        }

        if (prevTrimmedTrail || currTrimmedLead || sawVisibleWhitespace) {
          return 'space';
        }
        return 'direct';
      } catch (_) {
        return (prevTrimmedTrail || currTrimmedLead) ? 'space' : 'direct';
      }
    };

    // Group characters in each block into visual lines (by vertical center proximity) & inline runs
    for (const [, group] of blockGroups.entries()) {
      const chars = group.charItems;
      if (!chars.length) continue;

      const rotDeg = Number(group.rotationDeg) || 0;
      const isRotated = Math.abs(rotDeg) > 0.5;
      const outLines = [];

      if (isRotated) {
        const theta = rotDeg * (Math.PI / 180.0);
        const cosT = Math.cos(theta);
        const sinT = Math.sin(theta);
        const absCos = Math.abs(cosT);
        const absSin = Math.abs(sinT);
        const det = cosT * cosT - sinT * sinT;

        const visualLines = [];
        for (const ci of chars) {
          const cx = ci.rect.x + ci.rect.w * 0.5;
          const cy = ci.rect.y + ci.rect.h * 0.5;
          const u = cx * cosT + cy * sinT;
          const v = -cx * sinT + cy * cosT;
          let locW;
          let locH;
          if (Math.abs(det) >= 0.25) {
            locW = (ci.rect.w * absCos - ci.rect.h * absSin) / det;
            locH = (ci.rect.h * absCos - ci.rect.w * absSin) / det;
          } else {
            const sumWH = (ci.rect.w + ci.rect.h) / Math.max(1e-6, absCos + absSin);
            locH = Math.min(sumWH * 0.85, Math.max(ci.style.fontSize * 1.15, ci.style.lineHeightPx || ci.style.fontSize * 1.2));
            locW = Math.max(ci.style.fontSize * 0.2, sumWH - locH);
          }
          if (!Number.isFinite(locW) || locW <= 0.5) locW = Math.max(1.0, ci.style.fontSize * 0.6);
          if (!Number.isFinite(locH) || locH <= 0.5) locH = Math.max(1.0, ci.style.fontSize * 1.15);
          const wrapped = { ci, u, v, locW, locH };

          let targetLine = null;
          for (const ln of visualLines) {
            const tol = Math.max(ln.maxFs * 0.48, ci.style.fontSize * 0.48, 8.0);
            if (Math.abs(v - ln.centerV) <= tol) {
              targetLine = ln;
              break;
            }
          }
          if (!targetLine) {
            targetLine = {
              centerV: v,
              maxFs: ci.style.fontSize,
              items: [],
            };
            visualLines.push(targetLine);
          }
          targetLine.items.push(wrapped);
          targetLine.maxFs = Math.max(targetLine.maxFs, ci.style.fontSize);
          targetLine.centerV = (targetLine.centerV * (targetLine.items.length - 1) + v) / targetLine.items.length;
        }

        visualLines.sort((a, b) => a.centerV - b.centerV);

        const rawRotLines = [];
        let prevLineMeta = null;
        let blockMinU = Infinity, blockMinV = Infinity, blockMaxU = -Infinity, blockMaxV = -Infinity;
        for (const ln of visualLines) {
          const arr = ln.items.slice();
          arr.sort((a, b) => (group.direction === 'rtl' ? (b.u - a.u) : (a.u - b.u)));
          let trimmedLead = false;
          let trimmedTrail = false;
          while (arr.length && arr[0].ci.ch === ' ' && !arr[0].ci.preservesSpaces) {
            arr.shift();
            trimmedLead = true;
          }
          while (arr.length && arr[arr.length - 1].ci.ch === ' ' && !arr[arr.length - 1].ci.preservesSpaces) {
            arr.pop();
            trimmedTrail = true;
          }
          if (!arr.length) continue;

          const firstChar = arr[0].ci;
          const lastChar = arr[arr.length - 1].ci;
          const runs = [];
          let curRun = null;
          let minU = Infinity, minV = Infinity, maxU = -Infinity, maxV = -Infinity;
          let screenMinX = Infinity, screenMinY = Infinity, screenMaxX = -Infinity, screenMaxY = -Infinity;
          for (const itemW of arr) {
            const ci = itemW.ci;
            minU = Math.min(minU, itemW.u - itemW.locW * 0.5);
            maxU = Math.max(maxU, itemW.u + itemW.locW * 0.5);
            minV = Math.min(minV, itemW.v - itemW.locH * 0.5);
            maxV = Math.max(maxV, itemW.v + itemW.locH * 0.5);
            screenMinX = Math.min(screenMinX, ci.rect.x);
            screenMinY = Math.min(screenMinY, ci.rect.y);
            screenMaxX = Math.max(screenMaxX, ci.rect.x + ci.rect.w);
            screenMaxY = Math.max(screenMaxY, ci.rect.y + ci.rect.h);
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
          const screenRect = {
            x: screenMinX,
            y: screenMinY,
            w: Math.max(1, screenMaxX - screenMinX),
            h: Math.max(1, screenMaxY - screenMinY),
          };
          if (!isVisibleRect(screenRect)) continue;
          blockMinU = Math.min(blockMinU, minU);
          blockMaxU = Math.max(blockMaxU, maxU);
          blockMinV = Math.min(blockMinV, minV);
          blockMaxV = Math.max(blockMaxV, maxV);
          const rotLineEntry = { minU, maxU, minV, maxV, runs };
          if (rawRotLines.length > 0 && prevLineMeta) {
            rotLineEntry.joinFromPrev = computeJoinFromPrev(
              prevLineMeta.lastChar,
              firstChar,
              prevLineMeta.trimmedTrail,
              trimmedLead,
              group.blockEl
            );
          }
          rawRotLines.push(rotLineEntry);
          prevLineMeta = { lastChar, trimmedTrail };
        }

        if (rawRotLines.length) {
          const blockMidU = (blockMinU + blockMaxU) * 0.5;
          const blockMidV = (blockMinV + blockMaxV) * 0.5;
          const blockStageCx = blockMidU * cosT - blockMidV * sinT;
          const blockStageCy = blockMidU * sinT + blockMidV * cosT;
          for (const rl of rawRotLines) {
            const lineObj = {
              x: Math.round((blockStageCx + (rl.minU - blockMidU)) * 100) / 100,
              y: Math.round((blockStageCy + (rl.minV - blockMidV)) * 100) / 100,
              w: Math.round(Math.max(1, rl.maxU - rl.minU) * 100) / 100,
              h: Math.round(Math.max(1, rl.maxV - rl.minV) * 100) / 100,
              runs: rl.runs,
            };
            if (rl.joinFromPrev !== undefined) {
              lineObj.joinFromPrev = rl.joinFromPrev;
            }
            outLines.push(lineObj);
          }
        }
      } else {
        // 0° text path: preserve original visual line grouping & geometry unchanged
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

        let prevLineMeta = null;
        for (const ln of visualLines) {
          // Trim leading/trailing collapsible ASCII spaces unless whitespace is preserved
          const arr = ln.chars.slice();
          let trimmedLead = false;
          let trimmedTrail = false;
          while (arr.length && arr[0].ch === ' ' && !arr[0].preservesSpaces) {
            arr.shift();
            trimmedLead = true;
          }
          while (arr.length && arr[arr.length - 1].ch === ' ' && !arr[arr.length - 1].preservesSpaces) {
            arr.pop();
            trimmedTrail = true;
          }
          if (!arr.length) continue;

          const firstChar = arr[0];
          const lastChar = arr[arr.length - 1];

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
          const lineObj = {
            x: lineRect.x,
            y: lineRect.y,
            w: lineRect.w,
            h: lineRect.h,
            runs,
          };
          if (outLines.length > 0 && prevLineMeta) {
            lineObj.joinFromPrev = computeJoinFromPrev(
              prevLineMeta.lastChar,
              firstChar,
              prevLineMeta.trimmedTrail,
              trimmedLead,
              group.blockEl
            );
          }
          outLines.push(lineObj);
          prevLineMeta = { lastChar, trimmedTrail };
        }
      }

      if (outLines.length) {
        const textItem = {
          ...chromeMeta(group.blockEl),
          kind: 'text',
          align: group.align,
          direction: group.direction,
          lines: outLines,
          stackPath: group.stackPath,
          domOrder: group.domOrder,
          motion: group.motion,
        };
        if (group.blockWidth > 0) {
          textItem.blockWidth = Math.round(group.blockWidth * 100) / 100;
        }
        if (group.isSlotPlaceholder) {
          textItem.isSlotPlaceholder = true;
        }
        if (isRotated) {
          textItem.rotationDeg = rotDeg;
        }
        pushItem(textItem, group.stackInfo);
      }
    }

    // Sort all items in exact CSS stacking-context paint order (CSS 2.1 Appendix E phases:
    // 0: SC own background | 1: negative z-index | 2: non-positioned blocks | 3: non-positioned text |
    // 4: positioned z-index:auto & z=0 SCs | 5: positive z-index)
    const buildSortKey = (item) => {
      const info = itemStackInfo.get(item);
      const key = [];
      const chain = (info && info.scChain) || [];
      for (let i = 0; i < chain.length; i++) {
        const sc = chain[i];
        const grp = sc.z < 0 ? 1 : (sc.z === 0 ? 4 : 5);
        key.push(grp, sc.z, sc.order);
      }
      if (info && info.isSelfSc && item.kind !== 'text') {
        key.push(0, 0, item.domOrder);
      } else if (info && info.posAnchorOrder > 0) {
        key.push(4, 0, info.posAnchorOrder, item.kind === 'text' ? 1 : 0, info.elOrder, item.domOrder);
      } else if (item.kind === 'text') {
        key.push(3, 0, (info && info.elOrder) || 0, item.domOrder);
      } else {
        key.push(2, 0, (info && info.elOrder) || 0, item.domOrder);
      }
      return key;
    };
    const sortKeyCache = new WeakMap();
    for (const item of items) {
      sortKeyCache.set(item, buildSortKey(item));
    }
    const cmpStack = (a, b) => {
      const ka = sortKeyCache.get(a) || [2, 0, 0, a.domOrder];
      const kb = sortKeyCache.get(b) || [2, 0, 0, b.domOrder];
      const n = Math.min(ka.length, kb.length);
      for (let i = 0; i < n; i++) {
        if (ka[i] !== kb[i]) return ka[i] - kb[i];
      }
      if (ka.length !== kb.length) return ka.length - kb.length;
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
        const capReq = {
          captureId: item.captureId,
          kind: 'transformed_visual',
          slideIdx,
          rect: item.rect,
          hideChildren: Boolean(item.hideChildren),
        };
        if (item.captureClip) {
          capReq.captureClip = true;
        }
        captureRequests.push(capReq);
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
              const capReq = {
                captureId: item.captureId,
                kind: hasBgPic ? 'slide_bg_with_bottom_img' : 'img',
                slideIdx,
                rect: item.rect,
                hideChildren: false,
              };
              if (item.isSvg) capReq.isSvg = true;
              captureRequests.push(capReq);
            }
          }
          hasBgPic = true;
        } else {
          if (item.needsCapture && item.captureId) {
            const capReq = {
              captureId: item.captureId,
              kind: 'img',
              slideIdx,
              rect: item.rect,
              hideChildren: false,
            };
            if (item.isSvg) capReq.isSvg = true;
            captureRequests.push(capReq);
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
      droppedImages,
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
