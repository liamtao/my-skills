# 净板重绘、HTML 还原与原生 PPTX 交付

返回 [主入口](../SKILL.md)。本页规定从定稿设计图到可交互 HTML、原生可编辑 `.pptx` 及双端并排验收的工程协议（画幅尺寸对照见 [主入口画幅表](../SKILL.md#画幅比例与尺寸速查)）。

## 一、逐页看清原图 + 四路素材路由（严禁盲写、严禁拿粗糙 CSS 硬搓复杂插画）

阶段二动手写 HTML 前，**必须先按单页原图分辨率分批看清每一张 `assets/reference/s1..sN.png`**（`deck-2x2.png` 缩略图仅用于阶段一整体风格走查，字太小看不清细节，严禁看缩略图盲写）。接着运行 `measure_slide_layout.py` 读取每页的 `backdrop_recommendation`（`flat_solid` / `css_micro_gradient` / `clean_backdrop_plate`），按元素复杂度严格路由：

| 路径 | 视觉素材类型 | 标准实现方式 | 严禁动作 |
| --- | --- | --- | --- |
| **路径 1：满版氛围底图与整幅场景净板（`clean_backdrop_plate` 强门禁）** | 星云/极光、流光油膜、斜向舞台光束、边角辉光、纸纹/胶片颗粒、文字叠在连续天空/光影上的满版实景或连贯插画，或 `backdrop_recommendation == "clean_backdrop_plate"` | 以参考图 `sN.png` 作 `--ref` 并发生成去字净板（`assets/plates/sN-bg.png`；满版连续场景/插画直接走本路径，把需要透明底的独立前景物件/角色留给路径 2；封面强光带**不可**满亮度硬套到密集文字内页，内页须用与原图一致的边缘微光净板），通过 `slide.bg_image` 注入；`html_to_pptx.py` 自动写为锁定原生 `<p:bg><p:bgPr><a:blipFill>`（按 SHA-1 去重） | **严禁用纯黑底或极淡 CSS `radial-gradient`（如 10% 透明度）假造复杂光影、油膜辉光或纸纹（`verify_deck` 会直接拦截）** |
| **路径 2（默认）：图生图重画透明素材** | 设计稿里画出来的物件：角色/吉祥物、插画、图标、立体物件、贴纸、微缩浏览器/文档/纸张物件 | 每页一次：`python3 scripts/asset_sheet.py prompt --items items.json` 得到提示词与尺寸，以 `assets/reference/sN.png` 为 `--ref`、`--background transparent` 生成网格图（每张最多 6 个物件），再 `python3 scripts/asset_sheet.py slice --sheet <网格图> --items items.json --out-dir assets/cutouts` 切成单个透明 PNG；把每个素材放在浅底和深底上看一遍，空格子或碰到格子边的只重做那一个。设计稿里被画面边缘切掉的物件会被补全 | **严禁从设计稿上直接裁这类物件**（会带着原稿的光晕、底色和切边），也不要用粗糙 CSS 矩形或简陋 SVG 硬搓 |
| **路径 3：参考图本地精准裁切（照片与截图，禁裁可读文字卡）** | `assets/reference/sN.png` 里必须保持原样像素的照片、肖像、产品实拍、截图、地图或实景局部 | 调用本地脚本 `scripts/crop_asset.py`（`< 0.2s`）做**单次干净裁切**（避开原图页眉/页码/主标题）；支持 `pill`、`circle`、`rounded:R`、`--remove-bg white|black|auto` 与 `--fade-edge bottom:30` | **严禁把带清晰多行中文正文的斜贴纸卡/文档卡整块裁成静态 PNG（须用原生 HTML+CSS 旋转还原可编辑文字），也不要切无用临时检查图** |
| **路径 4：纯平涂底色、可编辑文字与简洁矢量图表** | 纯平涂单色底（`flat_solid`）、轻单色微渐变（`css_micro_gradient`）、柱图/折线/点阵/表格/干净卡片与箭头连线 | 原生 HTML / CSS / 内联 SVG；`html_to_pptx.py` 直接编译为原生形状、细线与文本框 | 严禁把包含文字的整页截图塞进 `<img>`，也不要用它硬扛复杂插画 |

### 裁切与净板检查点

1. **本地裁切常用命令（`scripts/crop_asset.py`，仅用于照片/截图/地图）**：
   - **纯色统一底面优先用不透明底色融合**：画布是均匀单色时，优先 `--remove-bg none`（必要时配 `--fade-edge ... --matte-bg "#HEX"` 将羽化边缘合成到精确画布色，输出无透明通道 RGB 图），避免 Keynote / PowerPoint 合成半透明柔和阴影时出现锯齿色边；仅在渐变/肌理底图或跨元素叠加时保留透明 PNG/WebP（`--remove-bg blend` 或路径 2 透底素材）。
```text
# 例 1：纯色暗底人像底部 30% 柔边并合成到精确画布色 #0A0A0A（无 alpha 锯齿风险）
<python> scripts/crop_asset.py --src assets/reference/s4.png --bbox 1160,120,620,860 --coord-space 1920x1080 --remove-bg none --fade-edge bottom:30 --matte-bg "#0A0A0A" --out assets/crops/portrait.jpg --json

# 例 2：裁出对称胶囊形照片（上下等半径 stadium pill）
<python> scripts/crop_asset.py --src assets/reference/s2.png --bbox 1080,180,540,720 --coord-space 1920x1080 --remove-bg none --mask pill --out assets/crops/hero-pill.png --json

# 例 3：渐变/肌理底上的独立物件照片（自动溶入周围底色保留透明通道）
<python> scripts/crop_asset.py --src assets/reference/s3.png --bbox 980,220,760,640 --coord-space 1920x1080 --remove-bg blend --out assets/crops/product.webp --json
```
2. **真透明底前景图生成**：`node scripts/oiloil-image.mjs image --prompt "<isolated 3D glass prism, zero text, centered>" --background transparent --size 1024x1024 --out assets/cutouts/prism.webp`（自定义宽高须为 16 的倍数；`--out *.webp`、`crop_asset.py --out *.webp` 与 `asset_sheet.py slice --format webp` 均原生支持透明 WebP，体积约为 PNG 的 1/10，`html_to_pptx.py` 编译时保留透明图并自动将大体积不透明位图压为高质量 JPEG 以控制 `.pptx` 体积）。
3. **满版净板重绘**：若参考图超过 `2 MiB`，先用 `scripts/prepare_plate.py prepare-ref` 压缩为 JPEG 再作 `--ref`；生成净板后必须亲自看图确认零幽灵残字或 Logo 印记。
4. **裁切边界与出血贴边纪律**：
   - **清理裁切杂边**：每张裁切图入画前检查四边，确认未带入原参考图的页眉/页脚细线、邻列留白边条或残留字屑；若存在，向内收紧 `--bbox` 重裁或以 `object-fit: cover` 铺满相框。
   - **区分平面 2D 边框/标尺与立体 3D 透视标记**：参考图里正面平贴的 2D 框线、铭牌或线性标尺，裁切时向内避开并改用原生 HTML/CSS 与 `<img>` 边框重建；附着在立体物件透视面上的 3D 刻度或表面纹理标记则完整保留，避免生硬擦除留下修补痕。
   - **禁止悬空硬切边**：被截断的主体边缘必须三选一——贴死对应画布边缘（`top/bottom/left/right: 0`，`verify_deck.py` 以 `floating-bleed-cutout` 拦截悬空刀口）、收进显式 CSS 边框/相框（`html_to_pptx.py` 自动保留 `<img>` 的原生 PPTX 边框），或用 `--fade-edge`（纯色底加 `--matte-bg`）自然溶出。
5. **真实产品截图/录屏留位契约（`data-media-slot`）与本地填图**：
   - **三段边界**：已有真实截图/实拍时直接原图入画；需展示自家产品/软件真实操作界面、录屏演示或特定实拍但暂未提供截图时，默认主动留位并输出标准 `data-media-slot`；概念隐喻/通用插画/情绪配图页仍正常走 AI 生图，不滥用占位框。
   - 空槽态使用标准 DOM 属性输出素白圆角悬浮画板与居中浅灰引导字（禁止塞入假界面、假按钮、假仪表盘或乱码线框）：
```html
<div
  class="media-slot"
  data-media-slot="16:9"
  data-slot-fit="contain"
  data-slot-label="点击或拖入产品截图"
  style="position: relative; overflow: hidden; border-radius: 16px; background: #FFFFFF; border: 1px solid #E5E8EE; box-shadow: 0 12px 32px rgba(20, 23, 31, 0.08);"
>
  <span class="media-slot-placeholder">点击或拖入产品截图</span>
</div>
```
   - 已填图态在容器内放入 `<img src="..." alt="..." style="width:100%;height:100%;object-fit:contain;object-position:50% 50%;display:block;" />`（支持 `object-fit: cover` / `contain` 与任意 `object-position`），隐藏或移除 `.media-slot-placeholder`（原占位文案保留在 `data-slot-label` 以便无损清空），并在容器上标记 `data-slot-filled="1"`。`html_to_pptx.py` 在浏览器路径与 `--from-manifest` 无浏览器路径下均原生保留空槽圆角画板、细边框、柔和外阴影与居中可编辑引导字，以及已填图槽位的 `cover`/`contain` + `object-position` 精准裁切与父容器继承圆角遮罩。
   - **本地用户填图入口（`scripts/fill_media_slot.py`）**：交付含 `data-media-slot` 的本地幻灯片后，既可用命令行一行填图/清空，也可启动本地交互画布点击、拖入或 `⌘V` 粘贴截图并一键重编原生 `.pptx`（`web/index.html` 零编辑器脚本污染）：
```text
# 查看全部槽位状态
<python> scripts/fill_media_slot.py . --list

# CLI 一行填图并重编原生 PPTX（或加 --clear 无损清空）
<python> scripts/fill_media_slot.py . --slide 1 --slot 1 --image /path/to/shot.png --fit contain --recompile

# 启动本地浏览器交互画布（点击选图 / 拖入 / ⌘V 粘贴 / 切换完整与铺满 / 导出 PPTX）
<python> scripts/fill_media_slot.py . --serve
```

## 二、先量测像素坐标骨架（`scripts/measure_slide_layout.py`）

在写第一行 HTML 之前，先对参考图目录运行本地 Pillow 骨架脚本（`< 0.5s`），把每页的真实背景色与渐变、背景纹理能量、多色光晕扩散、背景实现建议、主墨色、强调色、明暗极性、顶栏对齐锁、左右内容包围盒与估算标题字高全部直接映射到 **`1920×1080` 精确像素坐标**，保存到 `verify/layout-skeleton.json`：

```text
<python> scripts/measure_slide_layout.py --contract 2 --ref-dir assets/reference --out verify/layout-skeleton.json --json
```

关键产出字段（写 HTML 时直接照着落位，禁止盲目目测 1K 原图猜字号和边距）：
- Contract v2 的页码在右下角，右上角留给章节角标。旧稿右上角页码用 `--contract 1`。省略参数时优先量测右下角，整套图都未检出时再取右上角。
- `deck_summary`：`polarity`（`light`/`dark`/`mixed`）、`dominant_bg_hex`、`dominant_ink_hex`、`dominant_accent_hex`、`backdrop_recommendation`、`clean_backdrop_slides`、`header_lock`（品牌标的 `source` 和 `sample_count` 给出测量来源和样本数，页码另看 `page_num_source` 和 `page_num_sample_count`。仅用 `measured` 校对位置，`fallback` 只作排版起点）；
- `slides[i]`：`bg_hex`、`has_gradient` / `bg_gradient`、`gradient_delta`、`bg_texture_energy`、`bg_hue_spread`、`backdrop_recommendation`（`flat_solid` / `css_micro_gradient` / `clean_backdrop_plate`）、`ink_hex`、`accent_hex`、`layout.split_x`、`layout.left_bbox` / `right_bbox`、`layout.has_right_visual_bleed`、`typography.headline_est_font_px`、`typography.hero_kpi_est_px`。

## 三、多文件按页分片 + 确定性壳组装 HTML（`scripts/deck_shell.py`）

**禁止手写 150+ 行重复样板代码**（`@font-face`、`.deck-stage`、`fitStage()`、`?slide=1..N`、键鼠翻页与底部控件），也**不要把多页直接堆在单个巨型文件中串行输出**。标准做法是先写共享 `web/theme.json` 与每页独立的 `web/slides/s01.html..sNN.html`，再交由 `scripts/deck_shell.py` 确定性合并为单文件 `web/index.html`：

```text
# 推荐（默认）：多文件按页分片合并（支持 4+ 页宿主并行子 Agent 分头写 s01..sNN.html，每页落盘即可提前合并预览）
<python> scripts/deck_shell.py --slides-dir web/slides --theme web/theme.json --ratio 16:9 --out web/index.html --json

# 兼容方式：单份 fragments.json 一次组装（仅用于单页或脚本批处理）
<python> scripts/deck_shell.py --input fragments.json --out web/index.html --json
```

**新稿使用 Contract v2**。封面定稿时保存的 `deck_spec.json.design_contract` 在 Stage 1 编译为[非像素视觉语言](prompt-compiler.md)。Stage 2 取 `colors` 中的颜色、`font_style` 与共享元素几何，写入 `web/theme.json`。旧稿未声明 `"contract": 2` 时沿用原页眉和边距。

```json
{
  "contract": 2,
  "title": "田野记录",
  "font_style": "sans",
  "bg": "#F7F8FA",
  "ink": "#1F2328",
  "ink_muted": "#374554",
  "accent": "#275CA8",
  "chrome": {
    "logo": {"src": "../assets/crops/logo.png", "x": 88, "y": 68, "h": 44},
    "tag": {"x": 1832, "y": 84, "anchor": "right", "font": "sans", "size": 22, "weight": 400, "color": "ink"},
    "page": {"x": 1832, "y": 1008, "anchor": "right", "format": "{n:02} / {N:02}", "font": "mono", "size": 22, "color": "ink"},
    "source": {"x": 88, "y": 1008, "anchor": "left", "font": "sans", "size": 22, "color": "ink_muted"}
  }
}
```

`contract: 2` 会拒绝未知主题键和共享元素键，报错给出字段路径与可用键。Logo 高度用 `h`。自定义变量放在 `tokens`，如 `{"tokens":{"soft":"#EEE"}}`。装配的 `effective_tokens` 显示根据实际首页和主题写入壳 `:root` 的变量值。品牌图无效时从 `brand_ref.py` 返回的同目录候选中核对后重新指定。裁切越界先核对 `requested_bbox` 与原图像素交集 `actual_crop_px`，确认需要截边才传 `--clamp`。

单页分片 `web/slides/s02.html` 只写本页内容和元数据。

```html
<!-- slide: {"slide_number": 2, "tag": "河谷", "source": "现场观察笔记", "chrome": true} -->
<style>
.hero-title { position: absolute; left: 96px; top: 176px; font: 600 60px/1.2 var(--font-display); }
</style>
<h1 class="hero-title">雨后溪水漫过了石阶</h1>
```

- `.slide` 的左上角是 `(0,0)`，子元素按画布像素定位。壳清零标题、段落、figure、列表和引用的默认外边距，图片为块级。局部容器内的子元素使用局部坐标。片段禁止 `oil-` 保留类名及 `[data-slide]` 选择器。
- `theme.chrome` 中只保留实际使用的角色。Logo 默认按整图高度定位。有透明留边时同时给出 `alpha_bounds: [x,y,w,h]` 和 `source_px: [宽,高]`，壳把可见墨迹左上角对齐到 `(x,y)`，等比缩放至可见高度 `h`。文本 `anchor` 为 `left` 或 `right`，`x` 是对应边的位置。字体可用 `display/sans/mono/num`，颜色可用 `ink/ink_muted/accent/bg` 或 CSS 色值。
- 分片默认显示已配置且有内容的共享元素。`"chrome": false` 隐藏全部，`"chrome": ["page"]` 只保留页码。页码按物理顺序从 1 计数，隐藏页码的封面仍计入总页数。自定义页码可单独使用 `<span data-role="page-num" data-format="{n:02} / {N:02}"></span>`，同页关掉共享页码以免重复。
- 壳把共享对象放在 `.slide` 直接子级，标记 `data-oil-owned="chrome"`、`data-role` 和 `data-oid`，片段无需重画。重排或删页后重新装配，再导出原生 PPTX 图片与可编辑文本。已导出的 PPTX 页码是静态文本。
- 默认带离线播放器。宿主控制翻页时可用 `include_player=False` 或 CLI `--no-player`，核验与导出仍按物理页序取页。

> **重要工程纪律**：
> - **CSS 作用域隔离**：`deck_shell.py` 会自动把每页 `<style>` 里的选择器加上 `.slide[data-slide="N"]` 前缀。若把通用类（如 `.abs`）只写在第 1 页 `<style>` 里，第 2–N 页会完全失效——跨页类一律写进 `web/theme.json` 的 `global_css`。
> - **单页微调不翻编译产物**：需要改某页时，直接读写对应的 `web/slides/s0K.html`（通常 30–60 行）再重跑 `deck_shell.py`，严禁在 1,200 行的编译产物 `web/index.html` 里盲翻源码。
> - **`bg_image` 规则**：`theme.bg_image` 作为整套默认底图；单页设置 `"bg_image": ""` 可显式关闭默认底图；`data-bg` 始终只输出纯色 Hex（绝不混入 `url(...)`），确保 16:9 视口外边缘留白永不拉伸背景画作。
> - **禁高开销 SVG 滤镜**：HTML/CSS 严禁使用 `<feTurbulence>`、`<feDisplacementMap>`、`<feConvolveMatrix>`（含内联 `<filter>` 与 `data:image/svg+xml` 噪点纹理），改用轻量 CSS 渐变或 `assets/plates/` 去字净板（`verify_deck.py` 会以 `expensive-svg-filter` 拦截）。

### `deck_shell.py` 自动内建的工程护栏

1. **零构建兼容 `file://` 与图标零 404**：内联全部 CSS/JS，内置 `<link rel="icon" href="data:,">`，禁止 `fetch()` 本地 JSON。
2. **按角色选择真实字面**：
   - `deck_shell.py` 内置 7 套免费商用开源中英搭配（`theme.font_style`）：`"sans"`（MiSans / 普惠体 3.0 `300–900` + Plus Jakarta Sans）、`"tech"`（MiSans / 普惠体 3.0 + Space Grotesk + JetBrains Mono）、`"serif"`（思源宋体 Source Han Serif CN + Fraunces + IBM Plex Mono）、`"editorial"`（朱雀仿宋 + Instrument Serif + IBM Plex Mono）、`"poster"`（阿里妈妈数黑体 + MiSans + Syne / Space Grotesk）、`"kinetic"`（得意黑 Smiley Sans + Space Grotesk + MiSans）、`"wenkai"`（霞鹜文楷 LXGW WenKai + Plus Jakarta Sans）；
   - 页面 CSS 统一使用 `var(--font-display)`、`var(--font-sans)`、`var(--font-num)`、`var(--font-mono)`。宋体标题 600–700，黑体标题 500–600，正文与图注 400。只选实际可用字面，数字用 `tabular-nums`。灰字只用 `ink_muted`，与底色的对比度 ≥ 7:1。
   - 1920×1080 演示稿按 `22/28/40/60/88/132` 六档安排来源页码、正文、小标题、内容标题、章节与封面。按最近字阶和网格线对齐，调整超过实测值 12% 时保留测量结果，在分片头记录 `"off_scale": true`。传阅稿和竖版按实际读距另定字阶。
   - **通用锁定**：**逐字锁死文案**（不凭空加删行），**锁死色值与分隔线粗细**（不把黑字改橙或把实线淡化成浅灰），**锁死图表包围盒高度与点/柱密度**（视觉非背景墨量比 `ink_parity.nonbg_ratio` 保持在 `0.80–1.20`）。
3. **无黑边无缝视口缩放、分页打印与触屏翻页**：`html, body` 动态同步当前页 `data-bg`（零黑边、零阴影）；`.deck-stage` 锁定 `position: absolute; left: 50%; top: 50%; width: 1920px; height: 1080px;` 并用 JS `fitStage()` 做 `translate(-50%, -50%) scale(Math.min(innerWidth/1920, innerHeight/1080))`；`?slide=1..N` 自动激活 `body.capture-mode` 隐藏控件与触屏热区；内置 `@media print`（`@page { size: 1920px 1080px; margin: 0; }`，自动展开全页、解除缩放并按页分页，浏览器直接打印/另存 PDF 即为标准 16:9 演示稿）以及触屏设备的左右隐形点击翻页热区与左右滑动翻页（桌面精细指针下自动隐藏热区）。
4. **跨端字体、字距与数据一致性纪律**：
   - **PPTX 友好 DOM**：全部文字保持真实 HTML 文本（不栅格化）；容器与留白遵循 [品牌实测与构图规则](brand-and-canvas.md)。需要原生形状或边框的元素使用清晰 CSS `background` / `border` / `border-radius`，由 `html_to_pptx.py` 1:1 转为原生对象与图片边框。
   - **粗体字宽与字距克制**：导出 `.pptx` 时，无衬线 `font-weight >= 800` 会映射为更宽的跨平台粗体（`Arial Black`），`600–700` 映射为 `Helvetica Neue` / `Microsoft YaHei`。大标题与宽数字容器需预留字宽余量，**粗体英文大标与 KPI 数字默认 `letter-spacing: 0`**（避免负字距在跨渲染器下引起相邻字母或货币符号粘连）。
   - **PPTX 可读字阶**：画布按 `1920px HTML → 960pt PPTX`（`2px = 1pt`）等比换算，主要阅读正文与数据标注在版面允许时保持 `≥ 20–24px`（PPTX `10–12pt`），确保投影与导出后清晰可读。
   - **图表几何与文案口径一致**：柱长、时间轴跨度、热力色阶与网格列宽必须由所标数值按统一比例算出；标题断言、指标口径、分母和单位须与同页图表/表格一致，避免同页混用矛盾来源措辞（如标题写「权威实测」而页脚注「示例数据」）；若页内放置二维码等可扫描交互图形，须生成真实可解码图形而非装饰网格。
   - **原创与事实卫生**：生图提示词中的画风描述仅使用通用艺术流派、材质、光影与构图语汇（不点名在世艺术家、商业出版物或无关第三方品牌作风格锚点；这不影响门禁 2 与门禁 3 要求纳入的演示主体自身官方 Logo、吉祥物与真实素材）；绝不虚构未经核实的第三方背书、奖项或实测指标。
5. **克制动效与一镜到底双端协议（HTML + 原生 PPTX 同源）**：
   - `theme.motion` 默认 `"none"`（纯静态，不加任何入场与转场）；用户明确要动画时才设 `"refined"`（克制）或 `"cinematic"`（发布会节奏）；单页片段可选 `transition`（`"auto"|"none"|"fade"|"push"|"morph"`）与 `transition_dur`（ms）。独立 HTML 的 `auto` 优先使用配对的 Morph，否则按翻页方向轻移淡入。
   - **一镜到底（Morph）**：整套 10–15 页只在 **1–3 处核心转折**使用；在前后相邻两页的 **1–3 个锚点元素**（主视觉图、大号 KPI、核心卡片/短标题）上标记相同 `data-morph-id="hero-card"`，HTML 端执行零克隆 3 层 FLIP 平滑插值，PPTX 端自动生成 `!!hero-card` 命名配对与 `<p159:morph option="byObject"/>`（附 `<mc:Fallback><p:fade/></mc:Fallback>`）。**严禁**对长段正文段落加 `data-morph-id`。
   - **页内入场（`data-anim`）**：每页最多分 2–3 个语义层标记 `data-anim="fade|float-up|float-left|scale-in|wipe"` 与 `data-anim-order="1|2|3"`（默认随页自动错峰完播，对应 PPTX `withEffect`；仅在需要点击分步揭晓时加 `data-anim-trigger="click"`，独立 HTML 也兼容旧稿的 `data-trigger`）。`body.capture-mode`（`?slide=N`）自动禁用一切动效并直达终态，保证核验截图与 PPTX 提取零污染。

### 删页与重排

按当前物理页序从 1 计数。以下示例各自独立，删除至少保留一页，重排必须给全套页号且不得重复。范围错误返回 `INVALID_SCOPE`，文件保持原样。

```bash
<python> scripts/manage_slides.py --deck . --layer slides --action delete --slides 2,4 --json
<python> scripts/manage_slides.py --deck . --layer draft --action reorder --order 3,1,2 --json
```

`draft` 只处理设计稿，删除页归档到 `assets/reference/_archive/`，刷新总览。`slides` 更新分片、备注和索引。检查 `page_numbers.projected` 的绑定数量，逐条核对 `unbound` 中疑似手写页码，清理 `orphaned_rules` 所计的失效选择器（含往次遗留的 `[data-slide="-1"]`，按选择器出现次数统计）。两层各自独立，如需同序对照，分别调整并重新量测。完成后全量核验，再按需导出。

## 四、快速 HTML 核验 → 按需通用原生 PPTX（`html_to_pptx.py` + `verify_deck.py`）

`verdict` 表示结构结论（`pass` / `fail` / `not_run`），交付还要看 `delivery_ok`、跳过和降级项。查看 `html.chrome_issues` 定位共享元素极差超过 2px（`CHROME_DRIFT`，右对齐看右缘）、物理页码不符（`PAGE_NUMBER_MISMATCH`）、页眉或折叠容器偏移（`NESTED_OFFSET`）、实测 Logo 锚点偏差超过 24px（`REF_ANCHOR_DRIFT`）及图形压字（`CHROME_TEXT_OCCLUSION`）。修改共享样式、主题或页序后全量核验。

### 1. 先跑快速 HTML 核验（`--skip-pptx`，约 3 秒）

改稿与打磨阶段**严禁反复等待 LibreOffice 渲染**。先用 `--skip-pptx` 快速采集全部 HTML 画面、检测 `1120×680` 无缝缩放与零溢出，并生成 `verify/compare-ref-vs-html.png`：

```text
# 首次全量快速 HTML 核验
<python> scripts/verify_deck.py --html web/index.html --ref-dir assets/reference --out-dir verify --skip-pptx --json

# 修改单页（如 web/slides/s04.html）后的快速增量核验
<python> scripts/verify_deck.py --html web/index.html --ref-dir assets/reference --out-dir verify --skip-pptx --slides 4 --json
```

按[主流程](../SKILL.md)区分硬错误与软建议。`fidelity_issues` 属于还原建议，先对照原稿判断偏差。
- **背景不一致（`background-mismatch`）**：设计稿底色偏离（ΔE > 12）或原稿带纸纹/肌理而 HTML 退化为平涂时，可复用 `bg-plate.png` 或为该页生成去字净板写入 `bg_image`。
- **标题缩水或层级塌陷（`headline-scale`）**：HTML 标题高度低于设计稿的 80% 或标题框内墨量密度低于设计稿的 55% 时，按 `measure_slide_layout.py` 量出的 `headline_est_font_px`（`headline_px`）与匹配原稿的字重拉足标题体量。
- **多出原稿没有的文字（`extra-text`）**：HTML 可见字数超出 `prompts/sN.txt` 逐字清单 30% 以上时，只保留设计稿上已有的文字，删掉自行添加的段落、解说或页脚。

下列结构问题须修复并复验。
- **高开销 SVG 滤镜（`expensive-svg-filter`）**：移除内联或 `data:image/svg+xml` 中的 `feTurbulence` / `feDisplacementMap` / `feConvolveMatrix`，改用轻量 CSS 渐变或 `assets/plates/` 净板。
- **裁切残字（`residual-crop-text`）**：`assets/crops/` 或 `assets/cutouts/` 上下边缘残留切碎文字带时，收紧 `--bbox` 重裁或走路径 2 重抽干净透明素材。

Contract v2 实色底文字按线性 sRGB 计算对比度，低于 3:1 报错，未达 4.5:1 且小于 28px 时给出警告。图片和渐变底需查看跳过项并人工复核。旧稿沿用原阈值，低于 2.2:1 报错，2.2:1 至不足 3:1 且字号至少 20px 时警告。

本次生成 `verify/compare-ref-vs-html.png` 后亲自看图检查，确认标题文案、字重、超级数字比例与版式拓扑完全忠实参考图；若有偏差集中一次修改后重跑 `--skip-pptx`。若交付模式为「仅网页演示」，通过此处即可交付结束。

### 2. 按需编译 100% 原生 `.pptx` 与单次终审

仅当用户需要 `.pptx` 文件时，才调用通用 DOM 编译器 `scripts/html_to_pptx.py`（直接解析任意自由布局 `web/index.html` 的真实 DOM 几何、层级与行内 run，按 `0.5 pt/px` 与 `6350 EMU/px` 写入 `<a:latin>` + `<a:ea>` 原生文本框、单边细线矩形与 `<img>` 原生边框；导出前强制所有 `<img>` 急加载并解码，防止 `<p:pic>` 遗漏；自动将 `.slide` 单张背景图、复合渐变底与底层满版 `<img>` 写入锁定原生 `<p:bg><p:bgPr><a:blipFill>` 并按 SHA-1 去重；透明图保留无损 PNG，大体积不透明图自动压为高质量 JPEG 控制文件体积；自动以 2× DPR 透明 PNG 保留旋转/斜切装饰图形），再执行**单次**双端并排核验：

```text
<python> scripts/html_to_pptx.py --html web/index.html --out dist/deck.pptx --audit
<python> scripts/html_to_pptx.py --html web/index.html --notes notes/speaker-notes.md --out dist/deck.pptx --audit
<python> scripts/verify_deck.py --html web/index.html --pptx dist/deck.pptx --ref-dir assets/reference --out-dir verify --json
```

**演讲者备注写入（`notes/speaker-notes.md`）**：
- 标准路径为工作区根目录下 `notes/speaker-notes.md`（也可用 `--notes <path>` 指定 `.md` 或 `.json` 文件，传 `--no-auto-notes` 可关闭自动发现）。
- Markdown 按标题行精确绑定 1-based 页号（支持 `## Slide 1`、`## Slide 01: 开场`、`## 第 1 页`、`## P1`、`## Page 1`、`## S1`），JSON 支持 `{"1": "..."}`、`{"notes": {...}}` 或 `{"slides": [{"slide": 1, "notes": "..."}]}`。
- 每页备注写入原生 `slide.notes_slide.notes_text_frame.text`，并自动在 `ppt/presentation.xml` 合法 OOXML 节点顺序（`<p:sldMasterIdLst>` 之后、`<p:sldIdLst>` 之前）补齐 `<p:notesMasterIdLst><p:notesMasterId r:id="..."/></p:notesMasterIdLst>` 以确保 Apple Keynote 与 PowerPoint 均可完整读取演讲者备注；缺页或空白页不顺延错位且不创建多余 `notes_slide`，无备注时完全保持原输出结构；`--from-manifest` 路径同样支持 `notes/speaker-notes.md`、`--notes` 与清单内 `speaker_notes` / 单页 `notes` 字段。

`verify_deck.py` 同时校验 HTML 可见 `<img>` 与 PPTX `<p:pic>` 数量一致（缺失图片以 `pptx-missing-image` 直接阻断），并对 `Arial Black` 字宽漂移风险、非常规字体回退及 `> 15 MB` 过大 `.pptx` 输出预警。本次成功渲染后核对 `verify/compare-html-vs-pptx.png`，确认无意外折行、无字距粘连、无阴影色边、无图形错位。

### 3. 无浏览器 / 无 Chromium 环境回退（`--from-manifest`）

仅在实测无头 Chromium / Playwright 无法启动时启用本回退路径（优先先探测环境，能启动浏览器仍走上文完整 HTML 还原流程）：

1. **完整保留阶段一视觉资产**：先按标准流程完成阶段一视觉设计稿、像素骨架量测（`measure_slide_layout.py`）、透底物件提取或精准裁切（`asset_sheet.py` / `crop_asset.py`）与无字净板准备，**不得因无浏览器而删减插画、底纹或降级为纯文字白底页**。
2. **构建 `manifest_version: 1` 清单直出原生 `.pptx`**：将每页的 `backgroundColor` / `backgroundImageCss`、矢量 `box`、裁切或透底 `img` 路径与分层 `text` 项写入 `manifest.json`（含 `canvas: {width, height}` 与 `slides` 数组），不依赖浏览器直接编译：
```text
<python> scripts/html_to_pptx.py --from-manifest manifest.json --assets-dir . --out dist/deck.pptx --audit --json
```
3. **离线渲染与对照核验**：用 LibreOffice 导出 PDF 并转成逐页 PNG，对照阶段一参考图逐页核查对齐、字号、配色与图片完整性：
```text
soffice --headless --convert-to pdf dist/deck.pptx --outdir verify/
pdftoppm -png -r 150 verify/deck.pdf verify/pptx-page
```

## 五、高频还原踩坑对照表

| 问题现象 | 根因 | 标准修复动作 |
| --- | --- | --- |
| `<1920px` 浏览器视口页面被裁切或压成方框 | 手写 CSS `scale(calc(...))` 或 flex-shrink 压缩舞台 | 统一使用 `scripts/deck_shell.py` 壳组装，内置绝对居中 + JS `fitStage()` |
| 中间微调阶段每次等 15–30 秒 | 每轮 HTML 修改都触发 LibreOffice `.pptx` 渲染 | HTML 精修全程传 `--skip-pptx`，仅终稿按需跑一次 `html_to_pptx.py` + 终审 |
| macOS 无头浏览器中文标题字重异常 | `PingFangSC-Semibold` 排在 `HiraginoSansGB-W6` 前，或宋体字重绑定缺失 | 使用 `deck_shell.py` 内置 `@font-face` 顺序（无衬线 `HiraginoSansGB-W6` 在先，衬线标题核实 `600–700` 字面） |
| 还原后坐标、配色或字高偏离参考图 | 凭肉眼估测 1K 原图像素 | 先跑 `scripts/measure_slide_layout.py` 读取 `1920×1080` 实测骨架与色值 |
| PPTX 中软阴影边缘发灰或出现锯齿色边 | 纯色画布上使用了半透明 alpha 抠图 | 改用 `crop_asset.py --remove-bg none --fade-edge ... --matte-bg "#HEX"` 输出精确匹配底色的不透明图 |
| PPTX 大标或大数字出现字距粘连/意外换行 | 粗体设了负 `letter-spacing` 或 `>= 800` 映射 `Arial Black` 变宽 | 粗体大标与 KPI 设 `letter-spacing: 0`，或改用 `font-weight: 700` 并预留行宽 |
| `IMAGE_UPSCALED` | 位图 Logo 放大超过 1.05 倍，或内容图放大超过 1.25 倍 | 对照 `natural` 与 `rendered`，换高清原图、矢量 Logo 或缩小版面中的图片。不要把原小图插值放大后再贴回 |
| PPTX 字号或坐标整体放大 1.5 倍 | 误用 96 DPI 的 `0.75 pt/px` | 统一使用 `0.5 pt/px` 与 `6350 EMU/px`（`html_to_pptx.py` 已内建） |
| Keynote/PowerPoint 中文换行跑偏 | 仅写 `<a:latin>` 缺 `<a:ea>` | 同步写入 `<a:ea>` 并设 `margin=0` |
| PPTX 卡片顶/底实色栏出现 1px 白缝或边角外探 | 内部填充块未按父边框宽度内缩，或与父边框叠加错位 | 使内部填充块按父边框宽度内缩，或由外层容器统一绘制边框 |
