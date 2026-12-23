# Executive Self-Contained HTML Specification (oil-ui-pro Refined)

Read before executing Step 3 (together with [report-template-patterns.md](report-template-patterns.md) for reusable CSS tokens, layout modules, and SVG diagram templates). Design the HTML as a calm, high-signal **editorial product brief**—visuals first, minimal chrome, zero card-in-card nesting, and concise executive copy scannable in 30 seconds.

## 1. Anti-Nesting & Visual Hierarchy Rules (Mandatory)

1. **Eliminate container nesting (max 1–2 visual layers)**:
   - Do **not** wrap whole sections in heavy bordered white boxes, then wrap comparisons in a second tinted box, then wrap each screenshot in a third bordered card with a header bar and a fourth gray image mat.
   - Instead, place sections directly on the clean warm canvas (`#faf9f6`) separated by generous vertical whitespace and subtle `1px` hairlines (`#e6e1d6`).
   - Display comparison and iteration screenshots **framelessly on clean surfaces**: a single minimalist caption/tag line above, the crisp screenshot directly beneath (subtle hairline + soft ambient shadow only, no extra gray mat box), and **one concise caption line** below.
2. **Content & visuals above the fold**:
   - In the existing Weekly Overview title, summary and index, make the leading change, its value to users or an internal team, and the spotlight to read next clear before scrolling. For a single item, use its header and first figure instead. Check this in both languages during browser verification. Shorten copy if counts or metadata crowd out the story.
   - Use the approved SVG Bento in template §3A. Lead with two larger linked stories, then arrange supporting topics in compact tiles. Use the actual item count.
   - Give every Tier 1 chapter a distinct full-width header matching its SVG palette. Use a prominent two-digit ordinal, a clear title, a 1–2 sentence value statement and one illustration. Keep the first result close. Omit the eyebrow, metadata row and filler metrics.
3. **Restrained status accents (no rainbow pill noise)**:
   - Reserve green screenshot frames and their stronger shadows for an explicitly chosen alternative. Pair each with a checked label in both languages. Never apply green to After, a gallery, a standalone result, a platform, a theme, a release state, an interaction sequence or Tier 2. Use scale and order for prominence. Keep non-selected captions neutral.
   - Use the shared `comparison()` layout for screenshot pairs in both tiers. A gray Before bar and a navy After bar are connected by a gold arrow. On phones stack Before above After and point the arrow down. Keep the actual screenshots full color, aligned, independently zoomable and framed neutrally.
   - Show a small bilingual tag after the title only for pending SIT or a pending patch. Keep identifiers in the embedded JSON and item attributes only, including Tier 2. Omit live badges and ticket numbers from navigation, figures, captions and lightboxes.
   - Follow the [entrance timing and option layout](report-template-patterns.md#entrance-motion). Ordinary screenshots and Tier 2 pairs fade at the 80% line. Only Tier 1 pairs wipe independently. Show selection and rejection reasons inline after the images appear.
4. **Typography & Polish**:
   - Serif display headings (`Georgia, "Newsreader", "Songti SC", serif`), clean sans body (`-apple-system, BlinkMacSystemFont, "Inter", "PingFang SC", sans-serif`), Chinese spacing/punctuation clean and consistent.
   - Single-line badges (`white-space: nowrap`), concentric radii, click-to-zoom lightbox on every screenshot.

## 2. Copy Conciseness & De-Duplication Budget (oil-tone Aligned)

- **Show each point once.** Use the visual selection test in template §3C for both tiers, including single images, comparison pairs and sequences. A shared behavior can be shown on one representative device. Name other verified surfaces once. Continue testing both desktop and mobile report layouts.
- **Say each point once**: Never repeat the same pain point or outcome across Hero subtitle, KPI tiles, Executive Value, Problem bullets, and Before/After captions.
- **Scannable text limits**:
  - Executive Value: **≤ 2 sentences** (what changed + what users or an internal team can do as a result).
  - Omit filler section lead-in paragraphs when the heading and visual already speak clearly.
  - Omit redundant in-page steppers when the left sidebar already provides navigation.
  - Screenshot captions: **1 crisp line** (≤ 16 English words / ≤ 22 Chinese characters) naming the exact visual takeaway.
  - Iteration rounds: **1–2 short lines per round** stating the decision and why alternatives were rejected—let the side-by-side screenshots do the explaining.
- **Natural tone**: Direct, factual, plain language; avoid marketing fluff, empty transitions, or technical code jargon. Keep exact UI literals (`Adopt`, `Directional`, `View result`, `Final Read`, etc.) intact in both languages.

## 3. Bilingual Switching & Collapsible Left Two-Level Navigation

- **Top Utility Bar (single compact row, 54px)**:
  - Left: Sidebar expand/collapse toggle (`目录` / `Contents`) + report brand title.
  - Right: Segmented **`中文 | EN`** language toggle (**default `zh`**, supports `?lang=en|zh`, instant zero-reload switching across all prose, navigation labels, captions, and lightbox descriptions via `html[data-lang="zh"|"en"]`).
- **Collapsible Left Anchor Sidebar**:
  - Continuous main canvas renders every feature sequentially so scrolling straight down covers the entire report.
  - **Level 1**: Weekly Overview (multi-feature weeks), each Spotlight Feature (`01 · Title`), and Quick Fixes & Polish (if present).
  - **Level 2 (dynamic per feature)**: Lists **only the subsections that feature actually contains** (never empty placeholders).
  - **Animated smooth scroll + ScrollSpy**: Smoothly animates to clicked anchors with subtle target cue; auto-highlights active section while scrolling; collapses cleanly on desktop and becomes a slide-over drawer on mobile (`<= 1080px`).

## 4. Tier 1 (Spotlight Iteration) Flexible Structure

Include only the subsections warranted by actual design effort:

1. **Overview & Value**: Numbered color header with the value of the change to the reader. Use template §3B.
2. **Primary evidence**: Show the result before explaining the process. Choose the figure by the question it answers (template patterns §3C). For Before/After:
   - Match each Before and After by platform, state and sample. Keep one complete pair per meaningful change. Include a separate expanded-state pair when it shows an additional change. Show another device or theme only when it adds information or Ben requests coverage.
   - Label the exact visible change on each side. Put the shared platform or state above the pair once. Keep extra states such as a popover outside the pair. Verify composite source layouts and split by actual state boundaries as described in template §3C.
   - If Before/After samples differ (Level 3 fallback), add one quiet footnote line.
3. **Key decision & context**. Use the [Option A editorial highlight](report-template-patterns.md#key-decision) immediately below the evidence, before the iteration timeline or follow-up explanation. Use one full-width pale-gold panel for a confirmed trade-off, with the diamond SVG, bilingual label, a short stand-alone judgment and one or two sentences of reasoning. Keep the panel flat and separate from screenshots. Avoid repeating the feature summary or adding a decision to a self-evident fix.
4. **Design Iterations (Fully Expanded by Default — Never Collapsed)**:
   - Clean vertical editorial timeline (left rail + round title, no heavy outer boxes).
   - Show real `v1..vN` screenshots covering both default and expanded-state trade-offs, paired with concise 1-line decision takeaways.
5. **System Value** *(only when reusable tokens/components were created)*:
   - Visual swatch proof (Light & Dark rendered swatches with WCAG AA contrast) + 2-sentence plain business analogy explaining long-term leverage.
6. **System / Platform Foundation Special Format** *(for foundational architecture work such as Design Token + Component Library rebuilds where simple Before/After cannot convey scale)*:
   - Render **visual SVG architecture diagrams**: (1) a 3-layer wiring diagram (`Component Styles → Semantic Design Tokens → Base CSS Tokens` with miniature UI controls & Light/Dark swatches), and (2) a Before vs. After structural impact diagram (`Scattered Hardcoding` vs. `Central Semantic Hub`). State analogies naturally in prose—never print meta-headings like "管理层直觉类比".
   - Render a **full component library showcase** focusing on complete atomic controls (all 5 surfaces × Light/Dark) and core component suites (e.g., `ChatBubble` variants, `ChatInput`, `Attachments`, `CrossCheckLanes`), paired with a compact proportional domain coverage bar rather than sprawling domain-page grids.

For **small, self-evident Tier 1 items**: show **Overview**, **Before vs. After**, and 1–2 lines on solution direction; skip empty sections.

## 5. Tier 2 (Quick Fixes & Polish — Inline Visuals)

- Group items by experience theme (*Home & Chat*, *Research & Ask*, *Mobile & PWA*, *Visual Polish*) in clean hairline-separated blocks.
- Give each item a one-line benefit, platform where useful and an optional pending tag.
- Open the entire Tier 2 section with one responsive multi-card SVG composition featuring selected meaningful fixes. Keep all items in their groups below.
- When an item has a supporting screenshot (Before/After or After), render the frameless image **directly inline underneath that item** (click-to-zoom lightbox)—never push Tier 2 screenshots into a separate Appendix at the bottom.

## 6. Self-Contained Packaging (WebP Compression)

- Follow the [approved Ego Lite capture and crop procedure](/Users/ben/.skills-manager/skills/ben-a2b2-submit-pr/references/screenshots.md#组件特写与同尺寸预览). Use native 2× PNGs and compare the same scene at report width and original layout width. Check the final encoded image again. Use a prototype only for its documented design iteration, never as a replacement for shipped product evidence.
- Start with the clean, highest-resolution capture of the correct revision. Keep the original in `assets/`. Check all four edges for leftover annotations and clipped content. Use an annotated copy only to locate a small change in a wider scene. Never outline the whole screenshot in red.
- Measure the widest inline image across desktop, collapsed navigation and phone layouts. Aim for **2 image pixels per displayed CSS pixel** after cropping. A 520 CSS px column needs 1040 px. Size from the crop, including when reusing an earlier builder. Avoid a fixed width cap across the entire report. If the source is short, recapture or constrain the displayed width while keeping a pair at the same scale. Never enlarge the bitmap to pass the check.
- Crop before resizing. Rebuild WebP once from each original, starting at quality 88. For small text, thin lines or color fringing, compare with lossless WebP and retain the clearest economical version. Embed as `data:image/webp;base64,...`. Remove redundant views before sacrificing detail.
- Check the final HTML at 100% zoom on desktop and phone, including the lightbox. Review images below 2× using the diagnostic below after decoding. For letterboxed images measure the actual painted area. A density warning calls for inspection. Even with enough pixels, move dense desktop evidence out of narrow grids or show a focused crop if readers cannot identify the change without zooming.

```js
// Run in the rendered report with the lightbox closed.
[...document.images].filter(i => i.currentSrc.startsWith("data:image/webp") && i.clientWidth)
  .filter(i => i.naturalWidth < 2 * i.clientWidth)
  .map(i => ({ label: i.alt, pixels: i.naturalWidth, css: i.clientWidth }))
```

- Zero external CDN dependencies; clean `@media print` rules hiding topbar/sidebar.

## 7. Short Video Clips for Motion & Interaction Evidence

Use video **only when static images or ordered stills cannot convey the design effect or solution** (e.g., motion/transitions, solving an issue by improving interaction hierarchy, streaming rendering, gesture/scroll choreography, flicker/jank fixes). Keep static layout, typography and color work as high-density PNG/WebP stills.

- **Frameless live-clip presentation**: Render single clips with `video_figure()` and Before/After clips with `video_comparison()` from `overview.py`. Keep the same single-layer frameless chrome as screenshots (`1px` hairline, soft shadow, concise 1-line caption), never heavy bordered player boxes or permanently visible dark native controls.
- **Clear loop boundaries**: Every clip must include a brief start hold (~0.6–0.8 s) and end hold (~1.0–1.2 s) so readers immediately recognize the start, end and loop reset. Autoplay muted and loop only while in the viewport (`IntersectionObserver` pauses offscreen clips); expose compact corner controls for duration badge, pause/replay, `0.5× / 1×` slow-motion toggle and Lightbox zoom.
- **No wipe on video pairs**: Never apply the Tier 1 static wipe animation to `video_comparison()`. Place Before and After side by side (stacked on `≤740px`) and turn the center gold control into a **Sync Replay** button that restarts both clips together. If durations differ, hold the shorter side on its final frame until both loop together, showing each duration badge.
- **Format, poster and packaging**:
  - Encode as silent **H.264 MP4** (`yuv420p`, `-movflags +faststart`, `-an`, 30 fps or 60 fps for fine spring motion, 3–10 s, typically 200 KB – 1.2 MB). Never use GIF as primary evidence.
  - Always attach an embedded high-density WebP `poster` frame (`data:image/webp;base64,...`) from the clean start or settled key frame so loading never flashes black and `@media print` degrades cleanly to a crisp still.
  - **Same-origin `media/` default**: Keep raw captures in `assets/videos/` (not published) and write web-encoded clips to `media/<id>.mp4`, referenced via relative `src="media/<id>.mp4"`. Local folder preview works offline and `deliver.py --publish` uploads `index.html` together with `media/` to Cloudflare Pages for lazy loading and HTTP Range seeking. Only inline `data:video/mp4;base64,...` when the entire report has 1–2 ultra-short clips totaling `≤ 1.5 MB` and `report.html` stays `≤ 8 MB`.
- **Tier 2, Lightbox, email and Markdown**:
  - Tier 2 allows a compact inline muted clip (`≤ 6 s`) only when the fix itself is dynamic.
  - Clicking a clip (or its zoom button) opens the upgraded `#lightbox` with native timeline scrubbing, `0.5× / 1×` toggle and in-place Before/After switching; closing pauses the lightbox video.
  - Never put videos or large GIFs in Gmail covers or email HTML. In `report.md`, note `[Video demo in visual report]` with the section anchor URL when published.
