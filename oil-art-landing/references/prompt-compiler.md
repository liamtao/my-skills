# 深度提示词编译器与全局 Token 锁

返回 [主入口](../SKILL.md)。先算清 6 项全局 Token，再按模块类型编译每屏的 `1536×1024` 英文提示词。英文提示词对摄影媒介、字排和微缩 UI 控制最稳；中文产品只需将界面语言标为 `Simplified Chinese` 并按语言调优标题字形即可。

## 1. 六项全局 Token 锁（全站共享，逐屏原样注入）

在生成第一屏前先写定这张表，后续每一屏提示词都引用完全一致的值：

| 全局 Token | 填写示例（每次按产品替换） | 常见翻车点 |
| --- | --- | --- |
| `BRAND` | `Cairn` + minimal layered-triangle geometric mark | 首屏与页脚图形不一致 |
| `ART_WORLD` | Icelandic glacial fine-art photography (`#EEF2F6` pale ice mist, translucent glacier-cyan ice, `#05131E` abyssal water)；存量品牌须选与原官网同色系、明暗相容的媒介 | 后几屏色彩漂成普通蓝天风景，或与原品牌色冲突 |
| `ACCENT` | Surgical glacier-cyan `#0088CC`；显式写 `strictly NO green or red accents`（存量品牌直接对齐既有品牌主色，仅按留白对比度克制微调明度） | 模型习惯性给状态灯画绿色，或无故覆盖既有品牌主色 |
| `TYPE_SPLIT` | High-contrast Didone editorial serif ONLY for H1/H2；soft small **Sentence Case** geometric sans everywhere else（中文展示大字可用雅致现代宋体或克制细黑体、禁止硬缩字距，正文与界面用干净现代无衬线黑体，避开厚重政企老宋体） | 写出 `uppercase` 导致正文全部变吵闹全大写 |
| `CHROME_RADIUS` | Buttons: `full-pill`（或全站统一 `soft-6px` / 0px 瑞士结构线）；Surfaces: `12px–16px` 零描边面块；Eyebrow（可选）: `delicate translucent pill` | 首屏胶囊、二屏直角、尾屏描边硬框互相打架 |
| `PARTNERS` | 6 个虚构短名几何标（如 `Norden, Kestrel, Varo, Solis, Mirel, Taro`） | 漏写 `no third-party brand logos` 导致乱入真实大厂商标 |

---

## 2. 模块提示词编译模板（每屏独立 `1536×1024`）

> **融合用户真实资产与现有 UI**：优先盘点用户已有的产品图、界面截图、摄影素材或现有 UI 设计；生图时在 `<HERO_UI_OR_OBJECT>` 或对应中段为它们留出精确比例与干净承载位（需贴合现有界面骨架或实物外观时可传 `--ref` 承接，并让媒介配色、光向和前景遮挡围绕它组织），代码还原阶段直接嵌入真实素材与产品组件，仅在无现成资产时才完全原创绘制。
> **去广告土味摄影心法**：避开廉价高饱和 HDR 塑料光、样板间硬打光、摆拍热闹人群与杂乱道具；光线、色温与景别服从品牌真实世界观（静谧自然、棚拍硬件、暗调先锋、鲜活消费品各有其光），同页多图统一光向与克制色域，为压字留出干净负空间。

### A. 首屏模块（M1 · 无 `--ref`）

按以下段落结构组装（约 160–220 词，写清镜头、字排分工、正视图 UI 细节与物理遮挡）：

```text
Full-bleed desktop product/brand landing page hero section ONLY (1536x1024 exact desktop viewport, edge-to-edge with no outer border or browser frame, <INTERFACE_LANG> interface for <PRODUCT_DOMAIN> named <BRAND>).
Museum-grade art direction inspired by <ART_WORLD>: <SHOT_S1_OR_SELECTED_HERO_SHOT_DESCRIPTION>, deepening into <DEEP_SHADOW_COLOR> along the bottom edge (fine editorial film grain, zero clouds, zero stock mountains, zero neon clichés).
Top slim airy transparent navbar (zero shadow): <BRAND_MARK> left; 3–4 quiet small Sentence Case geometric sans links center; right side with quiet text link (Log in) and <BUTTON_STYLE> button (Get started).
<HERO_SKELETON_LAYOUT>: refined moderately sized <HEADLINE_FONT> headline in two tight lines (<SHORT_H1>), ONE concise quiet Sentence Case subtitle line (<SHORT_SUBTITLE>), and 1–2 <BUTTON_STYLE> buttons (eyebrow pill is strictly optional—omit unless it carries concrete information).
<HERO_UI_OR_OBJECT>: strictly flat, front-facing, un-tilted ultra-crisp pure-white product window with soft 10px corners and authentic high-density Figma micro-UI detail (<SPECIFIC_DOMAIN_WIDGETS_WITH_ONLY_SURGICAL_ACCENT>—strictly NO <FORBIDDEN_COLORS>), physically nestled behind <FOREGROUND_OVERLAP_ELEMENT> softly overlapping the lower quarter.
Optional bottom proof strip (ONLY when real social proof fits the brief; omit to avoid five-piece hero clutter): subtle monochrome fictional geometric partner marks (<PARTNERS>)—strictly no real third-party brand logos.
<TYPE_SPLIT>, strictly NO all-caps paragraphs, NO bordered card cages (group via open whitespace or tonal surfaces, never outlined boxes).
```

### B. 中段模块（M2 / M3 / M4 · 强制携带 `--ref <m1-ref.jpg>`）

每屏必须开头锁死**“仅单屏、无顶栏、无首屏复读、无页脚”**，并显式声明**与首屏不同的布局骨架与拍摄镜头**：

```text
Direct vertical scroll section for the reference <BRAND> landing page (1536x1024 single desktop section ONLY, edge-to-edge full width matching the reference horizontal margins, NO navbar, NO hero repeat, NO footer).
Completely different layout geometry AND photographic camera angle from the hero—<EXPLICIT_ANTI_REPEAT_NOTE, e.g., NO sky, NO horizontal horizon>.
<MID_CANVAS_HEX: pure-white #FFFFFF gallery canvas for lightweight software, OR matching physical material canvas from ART_WORLD (warm stone / mineral gray / deep pine) for hardware, architecture, or tangible craft> with generous whitespace and whisper-quiet Sentence Case typography (<TYPE_SPLIT>, strictly NO all-caps paragraphs, NO bordered card cages—use open whitespace, tonal surfaces, or full-width 1px structural hairlines instead of outlined boxes).
<SELECTED_MID_SKELETON_DESCRIPTION_M1_TO_M13>, carrying forward the EXACT <ART_WORLD> color science from the reference image using <NEW_SHOT_FROM_MATRIX_S2_TO_S5>.
Floating micro-UI overlay: <SINGLE_CLEAN_DOMAIN_MICRO_WIDGET_USING_ONLY_ACCENT_AND_REAL_NUMBERS_FROM_M1, or "NONE — pure unoccluded artwork" for M2>.
Ultra-low text density (<20 words outside the UI widget; card titles 2–3 words, captions <=7 words), <CHROME_RADIUS>, strictly NO <FORBIDDEN_COLORS>, NO decorative outline icons above headings, NO Learn more links, NO harsh divider lines.
```

> **M2 标签深潜编译要点**：左栏切换条写明 `minimal hairline-underlined text tabs on a subtle 1px bottom rail (strictly NO heavy black or high-saturation pill switcher)`，右图写明 `pure unoccluded artwork with ZERO floating white bar-chart or data sticker overlaid on the image`（所有指标收进左栏编辑排版）。

#### 可选：M13 全幅风格化破版点题带编译要点

中段选用 `M13` 打破版心白框时，提示词脱离纯白画布，改为全幅出血的风格化底板：
- **画幅与分辨率**：净板按 `2K`（`2560x1440`）满幅出血生成，边缘无留白框、无圆角容器。
- **风格化媒介处理**：沿用 `<ART_WORLD>` 的核心色系与题材，但切入更具平面冲击力的印制/暗房肌理（如双色蚀刻/半调版画、深红外观测影调、背光矿物晕染或蓝晒影印），与前后纯白版心形成明确视觉停顿。
- **单侧留静区**：在文案侧预留一整片低噪点的深暗或纯净平面区，确保 HTML 大字（1 句短 H2 + 1 行副文 + 1 颗胶囊 CTA）与对侧悬浮的单张高对比交互产品/图表卡边缘锐利、无需额外脏暗遮罩。

### C. 收尾与页脚模块（Closing · 强制携带 `--ref <m1-ref.jpg>`）

```text
Direct vertical scroll finale for the reference <BRAND> landing page (1536x1024 single desktop closing CTA and footer section ONLY, edge-to-edge full width matching the reference margins, NO top navbar, NO product UI window).
<SELECTED_CLOSING_SKELETON_C1_TO_C4>: featuring a fresh <SHOT_S6_TWILIGHT_OR_CONTRAST_COMPOSITION> in the exact <ART_WORLD> color science (NOT repeating the daytime hero horizon).
Centered inside the closing visual: refined moderately sized pure-white <HEADLINE_FONT> headline in two tight lines (<SHORT_CLOSING_H2>), ONE brief quiet Sentence Case line, and two <BUTTON_STYLE> buttons matching the reference hero.
Footer (<BORDERLESS_LIGHT_OR_SEAMLESS_DARK>): strictly ZERO harsh full-width horizontal divider lines. Left column repeats the EXACT <BRAND> geometric mark and Sentence Case wordmark from the reference, one quiet line, and a tiny status line preceded by one <ACCENT> dot (strictly NO <FORBIDDEN_COLORS>). Right side: four clean compact Sentence Case link columns (4 muted links each). Whisper-quiet copyright line with generous open margin.
```

#### 可选：C5 全景叙事插画页脚（Scenic Footer）编译与净板留白规则

当站点希望用一幅呼应品牌名/业务隐喻的满幅插画收尾（无圆角 CTA 框、上栏链接与下半画幅无缝融合）时，使用 `C5` 模板替代上面的默认收尾：

```text
Direct vertical scroll scenic footer for the reference <BRAND> landing page (1536x1024 single desktop footer section ONLY, edge-to-edge full width, NO top navbar, NO rounded CTA card box, NO dark gradient scrim).
Upper 52% is an EXACT uniform flat solid <FOOTER_BG_HEX> expanse (matching warm archival paper cream, deep ultramarine/cobalt blue, or calm mist gray from <ART_WORLD>—strictly ZERO clouds, ZERO vignette, ZERO color shift) holding clean footer typography directly on the flat surface: left column with <BRAND> mark, one brief quiet Sentence Case line, and muted social icons; right side with 3–4 compact Sentence Case link columns; one whisper-faint hairline copyright row separating text from the horizon.
Lower 48% rises seamlessly out of that exact <FOOTER_BG_HEX> sky into a panoramic narrative illustration inspired by <BRAND_METAPHOR_SCENE> rendered in <ART_WORLD_PRINT_OR_PAINTERLY_MEDIUM> (fine-line duotone cobalt/cream etching, vintage travel poster, quiet pastoral oil, or monochrome fog film). All rising focal motifs (sun, spires, treetops) stay strictly below the 56% horizontal line so the upper 50% text zone has a clean buffer, bleeding full width to left, right, and bottom edges.
```

**代码还原净板约束（交接给 `oil-ui-pro` 时）**：
- 净板生图须保持**上半 50%–55% 为严格均匀的纯平 `<FOOTER_BG_HEX>` 留白**，全部凸起主景物严格压在 **56% 以下**且左右底三边满幅出血；
- **采样实测顶边色值防接缝**：模型实际输出的纯色天空可能与提示词色值有 1–3 RGB 偏差，实现时须直接采样净板顶边实测 RGB 作为 `<footer>` 的 `background-color`（若与正文底色不同，在页脚最顶部加一条 `64px` 柔过渡），并在底图顶部叠 `15%–20%` 同色渐变羽化（高度不超过主景物安全区）；
- **地平线定位**：宽屏下用 `object-position: center 65%–70%`（或按地平线裁剪高度）贴合底边，避免 `center bottom` 在 `1440px+` 视口把中段地平线主景物裁掉；页脚文字直接排版在上半纯色区。

---

## 3. 代码还原净板分辨率分级（按实际渲染宽度出图）

进入 `oil-ui-pro` 代码还原阶段重绘去字净板与透明前景时，按元素在页面上的**真实渲染宽度**分级出图，避免全幅底图在 2× Retina 屏发糊，也避免小卡盲目出 4K 造成体积膨胀。仅文字压图、真正铺底的模块出净板；图卡模块复用已验收单屏或按卡宽出图，不另出净板。

| 资源档位 | 适用模块 / 图层 | 生成分辨率 | 交付格式与目标体积 |
| --- | --- | --- | --- |
| **全幅 `100vw` 净板** | 首屏背景、透明前景遮挡层、`M13` 全幅风格化破版带、`C5` 全景页脚 | **2× 视口分辨率**（`--size 2K`，或自定义 `2560x1440` / `2400x1600`） | 导出 WebP，单张约 `150–250 KB`，保证 `1440px+` 2× Retina 屏下与矢量 HTML UI 并置依然锐利 |
| **版心内卡片净板** | `M1` / `M2` / `M5` / `M8` / `M9` / `M11` / `M12` 容器内图卡 | **2× 实际卡片渲染宽度**（`1024–1536px`，竖卡按实际比例） | 导出 WebP，避免小尺寸图卡拉到 4K 产生无意义体积开销 |

---

## 4. 负面护栏与常见纠偏速查

| 画面出现的问题 | 立刻检查哪条约束漏写 |
| --- | --- |
| 几屏长得几乎一样 | 中段未强制写 `NO sky, NO horizontal horizon`，镜头没有切到 `S3 航拍` 或 `S4 微距` |
| 页面显得吵闹、文字堆太多 | 误写了 `uppercase` 导致正文全大写；未写 `strictly NO all-caps paragraphs` 和 `<20 words` 预算 |
| 顶栏、按钮、页脚风格割裂 | 各屏没有共享 `CHROME_RADIUS`；页脚漏写 `strictly ZERO harsh full-width horizontal divider lines`（0px 瑞士网格选用克制 hairline 结构线时除外） |
| UI 窗口歪斜或退化成空白块 | 未指定 `1536×1024` 单屏画幅，或漏写 `strictly flat, front-facing, un-tilted` 与具体微缩控件内容 |
| 画面偏土味样板间或广告照 | 避免廉价 HDR 塑料光、样板间硬打光与摆拍人群/杂乱道具；改按品牌真实世界观定光影与景别，统一光向与克制色域，并留出干净压字负空间 |
| UI 冒出无关绿点或真实商标 | 漏写 `strictly NO green accents` 和虚构合作方列表 + `no third-party brand logos` |
