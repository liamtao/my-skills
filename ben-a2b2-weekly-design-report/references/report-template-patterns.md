# Reusable Report Template Patterns & Visual Modules

Use the approved `2026-12-18-bento/report.html` as the visual reference for new reports and incremental updates. The portable modules in [overview.py](../templates/overview.py) and [overview.css](../templates/overview.css) implement the overview, chapter openers and status treatment.

---

## 1. Visual Design Tokens (Editorial Warm Paper Palette)

```css
:root {
  --bg: #faf9f6;              /* Warm off-white editorial canvas */
  --surface: #ffffff;         /* Clean figure & index card surface */
  --surface-subtle: #f3f0e8;  /* Pills, switcher track, subtle backgrounds */
  --line: #e6e1d6;            /* Hairline section & item dividers */
  --line-strong: #d2cbbd;     /* Feature dividers & timeline rail */
  --ink: #171614;             /* Primary headings & emphasized text */
  --ink-2: #4b4842;           /* Body copy */
  --ink-3: #787369;           /* Meta tags, captions, secondary labels */
  --brand: #9a6f0c;           /* A2B2 editorial gold accent */
  --brand-soft: #f8f2e1;      /* Active nav / subtle callout tint */
  --brand-line: #e2cfa0;      /* Highlighted card border */
  --ok: #1d753d;              /* Positive proof text */
  --ok-bg: #eef8f1;
  --amber: #a85e06;           /* Pending SIT / Merged to main */
  --amber-bg: #fef4e6;
  --danger: #b8213e;          /* Legacy problem / Contrast fail */
  --danger-bg: #fdf1f3;
  --topbar-h: 54px;
  --sidebar-w: 272px;
  --img-shadow: 0 1px 2px rgba(23, 22, 20, 0.05), 0 6px 20px rgba(23, 22, 20, 0.05);
}
```

- **Typography**: Display headings in `Georgia, "Newsreader", "Songti SC", "PingFang SC", serif`; body in `-apple-system, BlinkMacSystemFont, "Inter", "PingFang SC", "Hiragino Sans GB", "Segoe UI", sans-serif`.
- **Bilingual Switch Mechanism**: Default `<html lang="zh-CN" data-lang="zh">`. Wrap every bilingual string with `bi(zh, en)` → `<span class="t-zh">...</span><span class="t-en">...</span>`. CSS hides inactive spans (`html[data-lang="zh"] .t-en { display: none !important; }`). Honor `?lang=en` / `?lang=zh` URL params.

---

## 2. Shell & Navigation Layout

1. **Sticky Top Utility Bar (`.topbar`, 54px)**:
   - Left: `.sidebar-toggle-btn` (`目录` / `Contents`) + `.brand-mark` (gold dot + report title).
   - Right: `.lang-switch` segmented pill (`中文` active by default | `EN`).
2. **Collapsible Left Two-Level Anchor Sidebar (`.sidebar`, 272px)**:
   - Desktop: smooth CSS width/flex-basis collapse (`body.sidebar-collapsed .sidebar`), supports `?sidebar=collapsed`.
   - Narrow screens (`<= 1080px`): slides over canvas with translucent `.sidebar-backdrop`.
   - **Level 1** (`.toc-feat-link`) shows the shared number (`00`, `01` …, `T2`) and bilingual title only.
   - **Level 2 (`.toc-sub-list > .toc-sub-link`)**: Dynamically populated with **only** the subsections that feature contains.
   - **Behavior**: Cubic ease-in-out animated scroll (`animatedScrollTo`) with `.anchor-pulse` heading highlight + `scroll` ScrollSpy (`[data-spy-section]` + `[data-spy-feature]`).
3. **Continuous Main Editorial Canvas (`.main-canvas > .container`, max-width `1060px`)**:
   - No tab-hiding; scrolling straight down reads the full report top-to-bottom.

---

## 3. Reusable Content Modules

### A. SVG Bento overview (`#sec-weekly`)

- In the first viewport show the sprint dates, spotlight count and a small link to the grouped fixes when present. Write one headline about the leading change and its beneficiary. Example from Sprint 20 — “让研究用户看清分歧，让团队复用设计”. The first two illustrations show how to compare model verdicts and how a shared token feeds multiple controls. Use this week's actual evidence and align the English cover and summary with it.
- In a 12-column grid use a navy 7-column lead and gold 5-column second story. Each gets a bespoke wide diagram. Supporting stories take four columns each, with small interface drawings. Eight stories yield two leads and two rows of three. Use real counts, keep reading order, omit empty slots and use the chapter opening alone for a single story.
- At ≤820px use two columns. At ≤680px stack the leads at full width and retain two compact tiles per row. On >680px viewports, keep supporting tiles' right-side `.motif` SVGs permanently vertically centered via `top: 50%; bottom: auto; transform: translateY(-50%)` (never percentage `bottom` offsets that shift vertically with page width) with room from the top-right arrow. Each tile is one focusable anchor with its two-digit number, short outcome title, one concrete line, an SVG and arrow. Link to the corresponding stable article ID. Keep all essential meaning in text.

### B. Numbered Tier 1 opening and reading order

- Set `order` from the final Tier 1 reading order starting at 1. Format it as at least two digits for the sidebar, Bento and large `.story-number`. Preserve stable IDs and the story's theme when reordering. Tier 2 has one shared opening.
- Fill the entire rounded `.story-hero` with an illustration-related surface distinct from warm paper. Use `navy`, `gold`, `lilac`, `coral`, `peach`, `indigo`, `mint` or `sky` as the item's `theme`. Vary adjacent hues and intersperse darker panels. Use the theme's text and number colors. Keep the faint grid toward the tilted SVG. Verify legibility on both light and dark backgrounds.
- Desktop places a 62–86px ordinal at left, title and short value in the middle, and one SVG at right. At ≤740px put the 54–68px number and SVG on the first row, with full-width copy below. No eyebrow. Only `pending_sit` and `live_sit_with_pending_patch` get a small tag directly after the title, including in the Bento. Omit shipped badges.
- Name what the beneficiary can do. Show the result first. Place the approved key decision immediately below its evidence. Then show actual alternatives and trade-offs in order. Close with reuse when supported. A simple fix can end at its evidence. Separate scope and delivery facts, intended benefits and observed effects in both languages. Only measured or attributed results justify claims of improvement.

#### Key decision

Use the approved **Option A editorial highlight** across new and incremental reports. A reader scanning just the headlines should understand the judgment behind each change.

- Place one `.decision` after the evidence for the central choice and before the options or supporting analysis. Keep it in the article's reading order. Do not add a second entry to the sidebar. Leave straightforward state descriptions and Tier 2 fixes in their existing form.
- Import `decision` and `ink` from the local copy of `overview.py`. Pass the same manifest item as the chapter header, a bilingual headline and bilingual rationale. The helper builds a stable `<item-id>-decision` anchor, decorative SVG, visible “关键决策 / Key decision” label and semantic heading. Reuse the provided CSS with the report shell.

```python
decision(item,
    bi("<span>先让用户" + ink("看见分歧") + "，</span><span>再决定是否深入阅读。</span>",
       "Show " + ink("disagreements") + " first. Let readers choose what to explore."),
    bi("摘要并排列出模型评分，读者可以展开有疑问的判断，查看核查依据。",
       "Ratings appear side by side. Readers can open the reasoning for any verdict they want to check."))
```

- Write one short headline that expresses a design priority or trade-off. Follow with 1–2 sentences identifying the concrete choice and explaining why. Keep product labels exact. Avoid repeating the feature title or detailing every rejected option here. Route unverified reasons through Gate 2.
- Use a full-width `#F8EBCB` background, gold diamond SVG, 24px bold serif judgment and 16px body. Keep the surface free of borders, shadows and nested cards. At ≤680px use 21px and 15px respectively. Optionally wrap each short Chinese clause in its own inline span to keep phrases together when they fit.
- Verify the label, title and rationale switch together in both languages. Inspect narrow screens for broken phrases, clipping and excessive length. Check that direct links land below the sticky bar and that ScrollSpy stays on the parent feature. Keep screenshot winner styles exclusive to selected alternatives.

### C. Frameless Figures & Comparison Grids (1 Visual Layer Max)
Give each visual one job. The email cover previews the week's themes, the opening SVG explains the behavior, real captures document the result, iteration images explain trade-offs, and swatches demonstrate how a rule applies. Reuse approved artwork across formats. Within a story, keep each additional figure focused on a distinct question.

#### Visual selection test

- Ask what would be lost if the next view were removed. A different viewport, device frame, theme or sample alone rarely changes the conclusion. Prefer the clearest readable example with the best matched states. Keep a sequence or comparison together on one platform.
- When only one state differs, show just the additional state or its matched comparison. For example, a phone-specific drawer, a different gesture or a truncation constraint may deserve its own figure. Keep distinct decision rounds and requested coverage such as a full theme matrix.
- In Sprint 20 Recent, desktop and mobile use the same status signals. Show one desktop sequence for working, unread and read, plus one matched pair to show the old icon slot being reused. Mention mobile parity in the copy. If other captures add no evidence, leave them in the source archive and omit them from the embedded image list.
- Recheck new and reused images during rendering, including Tier 2. Only claim parity for surfaces backed by evidence. Screenshot selection does not reduce acceptance testing.

Choose the composition that fits the evidence, using the existing figures, captions and grids:

| Reader's question | Composition |
|---|---|
| What changed? | Compare Before/After in the same state and sample. Preserve required pairs and disclose mismatches. |
| How broad is the work? | Group representative outputs in a gallery, retaining full coverage for the component library. |
| How does reuse work? | Map a shared source to the components that consume it using the architecture SVGs below. |
| Which small detail matters? | Enlarge a real crop and mark the relevant detail with a short bilingual annotation. Keep the full capture available in the lightbox. |
| How does the interaction unfold? | Arrange verified states in order with a short trigger or state label per frame. Keep the order on mobile. Distinguish steps in one flow from design versions in the timeline. |
| Why does the motion, transition or interaction hierarchy feel better? | Use a short looping muted MP4 clip (`video_figure()` or `video_comparison()`) **only when stills cannot convey the effect or solution** (motion/transitions, solving an issue via interaction hierarchy, streaming render, gesture/scroll). Include ~0.6–0.8 s start hold and ~1.0–1.2 s end hold so readers perceive the loop boundary clearly. |

Use crops and sequences where they clarify the evidence. For missing states, capture the matching product version and disclose any local fixture. For example, show Recent while working, after completion with an unread dot, then after opening. Label missing evidence when it cannot be reproduced. Never invent intermediate states or use an illustration as proof of delivery.

- Grids: `.grid-2` (peer views or two alternative designs), `.grid-3` (3-option comparison / 5-surface gallery / ChatBubble suite), `.grid-4` (4-concept / 4-pose visual grids).
- `.fig`: `.fig-meta` (title and optional context) → `.fig-media` (1px hairline + ambient shadow + `cursor: zoom-in`, carrying `data-zoom-zh` & `data-zoom-en`) → optional 1-line `.fig-cap`. For judged options, put the outcome chip and reason in `.option-reason` below the image.
- Special aspect containers: `.fig-media.mobile-shot` (centers 240px phone frame on `#f5f3ee`) and `.fig-media.panel-shot` (centers 340px narrow side panel).
#### Entrance motion

Use these defaults for new and incremental reports. Copy the current three template files into the new report directory. Keep revision-specific crop widths, image keys and layout overrides in the report. Inline the CSS after the shell styles and the JS once after the report markup. No external animation library or network request is needed.

- Use the top edge of the target as the trigger. A bottom inset of 20% means 80% of the **viewport height**, regardless of width. Observe fresh rows after resize, unobserve revealed elements and keep all content visible when scripts are disabled or on paper.
- Bento tiles enter in reading order. The first two start 85 ms apart. Supporting tiles follow at 58 ms intervals. Wait until below-fold tiles reach the same 80% line. Start their idle SVG motion only after the entrance. On each chapter, reveal the colored panel from the left, lift the masked number, fade in the title and value, then settle the illustration. The sequence ends at 650 ms.
- Ordinary screenshot figures and **all Tier 2** comparisons rise 16 px and fade in over 500 ms, staggered by 75 ms within their visible group. The gold arrow in Tier 2 is decorative. Keep gallery comparison controls available there.
- Put each Tier 1 comparison inside `article.feature-article`. Keep `.tier2-section` outside those articles. Each Tier 1 **static image** pair starts its **own** wipe when its top reaches 60% of viewport height (video comparisons `.change-pair.is-video-pair` skip the wipe and use ordinary fade-in plus synced playback). Show the centered Before title and image, then sweep the gold divider right to left with zero delay for 800 ms. Hold After for 500 ms, then move and scale both original figures to their final grid over 720 ms. End side by side on desktop or vertically at ≤740 px. Keep the same document height. Replaying via the arrow, focusing or zooming a pair must not cancel or queue other pairs.
- In decision headlines, use `ink()` around one short meaningful phrase per language. The hand-drawn SVG circle takes 700 ms when the heading top reaches 60% of viewport height. Keep text as text. Check that both language versions fit on phones.
- For a documented comparison of alternatives, keep the initial prompt neutral. Use `.grid-2.options`, `.grid-3.options` or `.grid-4.options`. Wait for the visible group’s last fade to finish before revealing the winner’s green edge, shadow and checked label together with the reasons under every option. Keep declined options quiet. On a phone reveal visible options without waiting for off-screen rows. Reserve room for the captions. Keep explanations visible at rest and in print, including when the gallery is closed.

Use plain (Chinese, English) text tuples for the title and reason. Supply outcomes from the decision record. Use `partial` with a contribution label for blended options, or `reserve` for a backup. Keep unjudged studies as regular figures without invented outcomes.

```python
from overview import bi, comparison, decision, design_option, ink

headline = bi("让" + ink("操作入口") + "更明显。", "Make the " + ink("action") + " easier to find.")
selected = design_option(img, "wide", ("通栏按钮", "Full-width button"),
    ("标题和按钮分行，长标题有足够空间。", "A separate row gives long titles room."),
    outcome="selected")
declined = design_option(img, "inline", ("行内按钮", "Inline button"),
    ("右侧按钮挤占标题空间。", "The button crowds the title."),
    outcome="rejected")
options = f'<div class="grid-2 options">{selected}{declined}</div>'
```

Check both languages at desktop and phone widths. Test two overlapping Tier 1 entrances, independent replay, a Tier 2 pair with no wipe, a decision circle and a judged round before and after reveal. Validate the embedded manifest and ensure styling markup does not enter Markdown.

#### Comparing a change over time

Use the same module for every screenshot comparison in either tier. Import `comparison` from the report-local copy of `overview.py`. Supply the WebP data URL dictionary and two tuples of image key, Chinese observation and English observation. For full-height phone screenshots add `mobile=True`.

```python
comparison(img, ('old', '卡片底部是文字链接', 'Text link below the title'),
           ('new', '每张卡都有通栏按钮', 'Full-width button on each card'))
```

- Put the shared device or state once above the pair when needed. Use one specific difference per side. The template supplies the bilingual Before and After labels plus lightbox captions. Avoid duplicating the same point in a footer.
- Use `.change-pair` with equally wide columns and aligned screenshot tops. The continuous gray and navy caption bar and central gold arrow identify a change over time. At ≤740px use the same reading order vertically with a downward arrow. Keep the arrow off the screenshots. Preserve image colors, native aspect ratios, neutral borders and independent zoom. Never put a third view into a pair.
- Inspect stitched sources first. Use the builder's image crop specs to separate each state, remove external debug headers and retain the original PNG. Verify direction, actual boundaries, platform, zoom level and sample. One source may contain several pairs. Preserve UI context and differences. If the examples differ, name what is comparable. If there is no trustworthy baseline, show a neutral standalone result.
- Do not apply comparison bars to peer variations, a timeline of candidates or an interaction sequence. Give those figures short state or option labels.

#### Showing motion or interaction clips

Import `video_figure` and `video_comparison` from the report-local copy of `overview.py` when stills cannot express the design effect or solution. Pass the relative `media/<id>.mp4` path (or base64 data URI only under the ≤ 1.5 MB inline threshold), an embedded WebP `poster` data URL, visible duration string (e.g., `"0:06"`), and bilingual captions.

```python
from overview import video_figure, video_comparison

solo = video_figure(
    "media/sheet-hierarchy.mp4", posters["sheet-hierarchy"],
    ("主操作收进次级抽屉，主屏保持可读", "Secondary actions move into a drawer while keeping context visible"),
    duration="0:06", mobile=True,
)
pair = video_comparison(
    ("media/drawer-before.mp4", posters["drawer-before"], "0:05", "多次跳转打断阅读", "Multi-step navigation breaks focus"),
    ("media/drawer-after.mp4", posters["drawer-after"], "0:04", "原位展开与收起保持上下文", "In-place transition preserves context"),
    mobile=True,
)
```

- Every clip auto-plays muted when visible and pauses offscreen. Corner controls provide pause/play, `0.5× / 1×` speed toggle, duration badge and Lightbox zoom.
- `video_comparison()` adds `.is-video-pair` to `.change-pair`: it keeps the gray Before / navy After header grammar, skips the static wipe animation, and turns the center gold badge into a **Sync Replay** button. When clip durations differ, the shorter clip holds its final frame until the longer side finishes so both restart together cleanly.
- Mark the item in `report-manifest.json` with `"hasVideo": true` (or let `report_md.py` detect `<video` inside the article/item) so `report.md` appends a pointer to the video demo in the visual report.

#### Identifying a design choice

- Apply `.fig.is-win` and a visible bilingual `.state-chip.win` together only to an explicitly selected option within a decision round. Use a checked label such as “✓ 选定 / ✓ Selected” or “✓ 保留 / ✓ Retained”. At most one winner per mutually exclusive set. No selection evidence means no green. If a result blends alternatives, label contributions neutrally. Only an explicitly chosen final composite shown against alternatives can be framed.
- Use the 3px green edge (1px border and 2px outer ring in `#208458`) and two-layer green shadow in `overview.css`. The selected result must stand out at rest, including on touchscreens. Preserve keyboard focus and zoom. For visual priority elsewhere use order, scale or a full row.
- No green frames or checked selection chips on Before/After, final-only captures, Tier 2, component galleries, Light/Dark, devices, states, release status or individual contributions. Use identical neutral framing for equal peers, including architecture diagrams.
- During QA count framed figures and match each to a confirmed decision. Ensure exactly one checked chip per winner, no more than one winner per exclusive set and none within `.change-pair`. Inspect desktop and phone in both languages. Check label fit, image alignment, arrow direction, shadow clipping and captions in the lightbox. Keep counts specific to the current report.

### D. Flat Editorial Iteration Timeline (`.timeline`)
- Left `1.5px` vertical rail (`.timeline`) with circular `.round-step::before` nodes.
- Never collapsed: every round (`v1`, `v2`, `Phase 1`, `Phase 2`) displays `.round-tag`, `.round-name`, 1–2 line `.round-verdict` framing the question without revealing the choice, and full side-by-side `.grid-2` / `.grid-3` / `.grid-4` screenshots directly underneath.

### E. System / Architecture Visual Module (For Design System & Token Spotlights)
1. **Scope**. Put verified counts next to the relevant example. A component count describes catalog coverage. It cannot establish time saved or usage.
2. **3-Layer Wiring SVG (`.svg-diagram-wrap`)**: Visual left-to-right flow showing **L3 Component Styles (with miniature rendered UI controls)** → **L2 Semantic Design Tokens** → **L1 Base CSS Tokens (☀ Light & ☾ Dark swatches)** with curved directional arrows.
3. **Before vs. After Architecture Impact SVG (`.impact-compare`)**: Side-by-side visual diagram contrasting **Scattered Hardcoding (tangled red dashed web)** against **3-Layer Central Hub (clean converging hub + CI gate)**.
4. **Live `/token` Light/Dark Pair**: Side-by-side captures showing expanded semantic token tracing back to source & component links.
5. **Full Component Library Showcase**:
   - All atomic controls across 5 surfaces (`Page / Inset / Card / Popover / Muted`) in Light + Dark (`.grid-3`).
   - Core component suites (e.g., `ChatBubble` Light/Dark + `QuoteStack` + `ChatInput` + `Attachments` + `CrossCheckLanes`).
   - Compact **Domain Coverage Bar (`.domain-bar-wrap`)**: Proportional segmented bar + legend quantifying total indexed scenes without cluttering with redundant domain page thumbnails.
6. **Guardrails & Benefits (`.rule-list`)**: 3-column hairline-topped takeaway bullets (component reuse, multi-theme support, automated CI guardrails).

### F. Semantic Proof Strips
- **4-Tone Scale (`.tone-strip`)**: 4 compact cards with 6px color bar + tier title + 1-line usage rule (e.g., Verification verdicts).
- **Contrast / Architecture Mini-Cards (`.token-pair`)**: 3 cards showing live rendered contrast before/after (`3.16:1 Fail → 6.02:1 AA ✓`), shared host component name, and fallback safeguards.

### G. Tier 2 Grouped List with Inline Visuals (`.tier2-section`, No Separate Appendix)
- Grouped by experience theme (`.t2-group` + `.t2-group-title`), separated by `1px` hairlines (`.t2-item`).
- `.t2-head` pairs one line of user or internal team benefit with an optional platform label and pending tag.
- `.t2-inline-visual` goes immediately below the item heading inside the same list item. Use `comparison()` for a matched pair or a neutral figure when only the result is available.

---

## 4. Build Script & Incremental Manifest Convention

Every generated report folder (`~/agent-docs/a2b2/weekly-design-reports/<report-id>/`) MUST maintain:
1. `assets/` — Original, unannotated PNG captures, raw video masters (`assets/videos/`), and any legacy sources. Retain originals after conversion.
2. `webp/` — WebP intermediates sized per [final display width](html-spec.md#6-self-contained-packaging-webp-compression) (including video `poster` frames).
3. `media/` *(when the report includes video clips)* — Web-encoded silent H.264 MP4 clips referenced via relative `media/<id>.mp4` paths and published alongside `index.html` by `deliver.py`.
4. `build_report.py` — Reproducible Python builder generating `report.html` and `report-manifest.json`.
5. `report-manifest.json` — Machine-readable inventory of every item's `order`, `tier`, `id`, `linear`, `prs`, `status` (`live_sit` | `pending_sit` | `live_sit_with_pending_patch` | `design_delivered`), and `sitRefVerified`, for incremental builds. The legacy live_sit keys mean branch inclusion only. Use “已合入 SIT 分支” / “Merged into the SIT branch” for confirmed SIT inclusion. Independent design items use `design_delivered`, `prs: []`, the actual ticket IDs in `linear` and `deliveredAtByIssue` mapping each ticket ID to its verified ISO 8601 completion time with offset. Keep per-ticket times even in a grouped story. Omit SIT evidence and badges for these items. Keep the private selection record outside the manifest.


### Integration and verification

- Keep `overview.py`, `overview.css`, `report-interactions.js` and `artwork/` next to the builder. Inline `overview.css` after the base shell styles and inline `report-interactions.js` inside the main `<script>` IIFE after the bilingual `.t-zh` / `.t-en` switch, navigation and ScrollSpy logic. The modules use only local files. The finished report opens by itself.
- **Interactive polish (built into `overview.css` + `report-interactions.js`)**:
  - **Bento & chapter SVG micro-interactions**: Add semantic classes (`verdict-card`, `star-lit`, `verdict-arrow`, `ds-wires`, `ds-card`, `toggle-track`, `toggle-knob`, `ds-cursor`) on lead Bento SVGs so cards animate smoothly on idle/hover (always put SVG `transform="translate(...)"` on a wrapper `<g>` and animate `scale()` on the inner `<path>` so CSS transform never overrides SVG positioning; align `ds-cursor` landing onto the toggle and transition `.toggle-track` fill when toggled off), while supporting tiles and `.story-hero` cards lift and straighten on hover and reveal cleanly on scroll. Do **not** wrap report motion in `prefers-reduced-motion` disable blocks (Ben explicitly wants animations always active).
  - **Gallery Lightbox**: Render the upgraded `#lightbox` markup (topbar with `#lightbox-group` / `#lightbox-count`, `#lb-prev` / `#lb-next` arrows, and `#lb-compare-switch` Before/After pill) so clicking any screenshot enables keyboard (`←` / `→` / `Space` / `Esc`), swipe, and in-place Before/After switching within the same chapter.
  - **Interactive metrics & 3-layer architecture**: Tag hero/overview counts with `data-count="<N>"` for first-view count-up. For Design System 3-layer token diagrams, wrap the SVG in `[data-arch-interactive]` with the Light/Dark theme switch (`data-arch-theme`), `g.arch-row` rows, and `.arch-inspector` chain readout so hovering/clicking highlights the active token chain and live-flips component previews across themes; apply `.impact-flow` on the converging hub paths in `.impact-compare`.
- Call `bento(spotlights, topics, lead_art)` with the ordered Tier 1 items, a dictionary keyed by item ID whose values are (Chinese title, English title, Chinese summary, English summary), and a dictionary of custom inline SVGs keyed by ID. For fallback motifs, start the drawing below the caption with a self-contained `<g transform="…">` and keep it within the crop `20 49 232 141`. Supply an explicit motif if this crop does not fit.
- Use `story_header(item, bi(zh_title, en_title), bi(zh_value, en_value))` inside each article. Pass reviewed and HTML-escaped copy, with only intentional formatting markup. Use `refs(item)` on each Tier 1 article and Tier 2 item for `data-linear`, `data-pr` and `data-status`. Use `pending(item)` for Tier 2.
- Embed the same manifest in `<script type="application/json" id="report-manifest">` with literal less-than characters escaped as `\u003c`. Include stable IDs and Tier 1 themes. Keep issue and PR numbers out of all rendered report text. The metadata remains readable in published source.
- Compare embedded JSON with the sidecar, verify item attributes, link targets and matching numbers after any reorder. Test both languages offline and inspect every opener at desktop and phone widths for overflow, legible contrast, SVG clipping and visible pending tags where applicable.

## SVG cards for report and mail

Use the approved Sprint 20 implementation in `~/agent-docs/a2b2/weekly-design-reports/2026-12-18-bento/` as a working example. See `build_report.py` (lead artwork and copy), `overview.py`, `overview.css`, `artwork/`, `delivery.json` and `email-cover.svg`. Reuse the composition and create original illustrations for new topics. Preserve the underlying report evidence and screenshots.

- Draw one illustration per Tier 1 chapter as specified in §3B. Depict the interaction, such as two rows of verdict stars, an article attached to a question or stacked completion alerts.
- The entire Tier 2 section gets one figure directly below its heading, with a selection of visually meaningful fixes. Prefer four when available, one row on desktop and 2×2 on mobile. Keep the full list and inline evidence below it. No extra cover per group.
- Store each independent card as `artwork/<id>.svg`, with an SVG root as the first element, viewBox 0 0 272 188, rounded opaque background (20 unit radius), short centered English label at y=49 and the actual interface motif below. Use a final data-zh attribute on its text, e.g. `<text x="136" y="49" text-anchor="middle" data-zh="核查结论">AI verdicts</text>`. Inline via story_card for the report language switch. Keep IDs unique across cards. Only local, self-contained static geometry and text, no scripts, linked assets, external fonts or foreignObject. Use the navy, lavender, mint, gold and coral palette from Sprint 20. Apply slight alternating rotation and offset shadows in the layout.
- Select exactly four distinct cards for the email, prioritizing the strongest Tier 1 examples and using representative fixes if needed. Keep the editorial headline, count and CTA on the left, 2×2 illustrated tiles on the right. No six-card or screenshot layout. Retain 1200×630 at 600 px display width. Check captions, illustration bounds and spacing at 600 and 360 px. Verify both report languages, all topic anchors and that the report opens offline.
