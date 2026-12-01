# 净板重绘、HTML 还原与原生 PPTX 交付

返回 [主入口](../SKILL.md)。本页规定从定稿设计图到可交互 HTML、原生可编辑 `.pptx` 及双端并排验收的工程协议（画幅尺寸对照见 [主入口画幅表](../SKILL.md#画幅比例与尺寸速查)）。

## 一、逐页看清原图 + 四路素材路由（严禁盲写、严禁拿粗糙 CSS 硬搓复杂插画）

阶段二动手写 HTML 前，**必须先按单页原图分辨率分批看清每一张 `assets/reference/s1..sN.png`**（`deck-2x2.png` 缩略图仅用于阶段一整体风格走查，字太小看不清细节，严禁看缩略图盲写）。接着运行 `measure_slide_layout.py` 读取每页的 `backdrop_recommendation`（`flat_solid` / `css_micro_gradient` / `clean_backdrop_plate`），按元素复杂度严格路由：

| 路径 | 视觉素材类型 | 标准实现方式 | 严禁动作 |
| --- | --- | --- | --- |
| **路径 1：满版氛围底图（`clean_backdrop_plate` 强门禁）** | 星云/极光、流光油膜、斜向舞台光束、边角辉光、纸纹/胶片颗粒、满版戏剧插画，或 `backdrop_recommendation == "clean_backdrop_plate"` | 以参考图 `sN.png` 作 `--ref` 并发生成去字净板（`assets/plates/sN-bg.png`；封面强光带**不可**满亮度硬套到密集文字内页，内页须用与原图一致的边缘微光净板），通过 `slide.bg_image` 注入；`html_to_pptx.py` 自动写为锁定原生 `<p:bg><p:bgPr><a:blipFill>`（按 SHA-1 去重） | **严禁用纯黑底或极淡 CSS `radial-gradient`（如 10% 透明度）假造复杂光影、油膜辉光或纸纹（`verify_deck` 会直接拦截）** |
| **路径 2（默认）：图生图重画透明素材** | 设计稿里画出来的物件：角色/吉祥物、插画、图标、立体物件、贴纸、微缩浏览器/文档/纸张物件 | 每页一次：`python3 scripts/asset_sheet.py prompt --items items.json` 得到提示词与尺寸，以 `assets/reference/sN.png` 为 `--ref`、`--background transparent` 生成网格图（每张最多 6 个物件），再 `python3 scripts/asset_sheet.py slice --sheet <网格图> --items items.json --out-dir assets/cutouts` 切成单个透明 PNG；把每个素材放在浅底和深底上看一遍，空格子或碰到格子边的只重做那一个。设计稿里被画面边缘切掉的物件会被补全 | **严禁从设计稿上直接裁这类物件**（会带着原稿的光晕、底色和切边），也不要用粗糙 CSS 矩形或简陋 SVG 硬搓 |
| **路径 3：参考图本地精准裁切（照片与截图，禁裁可读文字卡）** | `assets/reference/sN.png` 里必须保持原样像素的照片、肖像、产品实拍、截图、地图或实景局部 | 调用本地脚本 `scripts/crop_asset.py`（`< 0.2s`）做**单次干净裁切**（避开原图页眉/页码/主标题）；支持 `pill`、`circle`、`rounded:R`、`--remove-bg white|black|auto` 与 `--fade-edge bottom:30` | **严禁把带清晰多行中文正文的斜贴纸卡/文档卡整块裁成静态 PNG（须用原生 HTML+CSS 旋转还原可编辑文字），也不要切无用临时检查图** |
| **路径 4：纯平涂底色、可编辑文字与简洁矢量图表** | 纯平涂单色底（`flat_solid`）、轻单色微渐变（`css_micro_gradient`）、柱图/折线/点阵/表格/干净卡片与箭头连线 | 原生 HTML / CSS / 内联 SVG；`html_to_pptx.py` 直接编译为原生形状、细线与文本框 | 严禁把包含文字的整页截图塞进 `<img>`，也不要用它硬扛复杂插画 |

### 裁切与净板检查点

1. **本地裁切常用命令（`scripts/crop_asset.py`，仅用于照片/截图/地图，默认 `--remove-bg blend` 自动溶入底色，渐变底色自动回退柔边羽化）**：
```text
# 例 1：从 s4.png 裁出暗底人像并做底部 30% 渐隐融入 #0A0A0A
<python> scripts/crop_asset.py --src assets/reference/s4.png --bbox 1160,120,620,860 --coord-space 1920x1080 --remove-bg none --fade-edge bottom:30 --out assets/crops/portrait.png --json

# 例 2：裁出对称胶囊形照片（上下等半径 stadium pill）
<python> scripts/crop_asset.py --src assets/reference/s2.png --bbox 1080,180,540,720 --coord-space 1920x1080 --remove-bg none --mask pill --out assets/crops/hero-pill.png --json

# 例 3：裁出独立物件照片并自动融合周围底色（默认 blend）
<python> scripts/crop_asset.py --src assets/reference/s3.png --bbox 980,220,760,640 --coord-space 1920x1080 --remove-bg blend --out assets/crops/product.png --json
```
2. **真透明底前景图生成**：`node scripts/oiloil-image.mjs image --prompt "<isolated 3D glass prism, zero text, centered>" --background transparent --size 1024x1024 --out assets/cutouts/prism.webp`（自定义宽高须为 16 的倍数；`--out *.webp`、`crop_asset.py --out *.webp` 与 `asset_sheet.py slice --format webp` 均原生支持透明 WebP，体积约为 PNG 的 1/10，且 `html_to_pptx.py` 编译 PPTX 时会自动转码为透明 PNG）。
3. **满版净板重绘**：若参考图超过 `2 MiB`，先用 `scripts/prepare_plate.py prepare-ref` 压缩为 JPEG 再作 `--ref`；生成净板后必须亲自看图确认零幽灵残字或 Logo 印记。
4. **出血贴边硬约束（禁止悬空硬切边）**：原图里触及画布上/下/左/右边缘而被截断的主体素材（或 `crop_asset.py` 返回的 `bleed_edges` / `anchor_css`），在 HTML 中必须用 `top: 0` / `bottom: 0` / `left: 0` / `right: 0` 贴死对应画布边；严禁等比缩小后悬浮在画布内部露出硬平切刀口（`verify_deck.py` 会以 `floating-bleed-cutout` 直接拦截）。

## 二、先量测像素坐标骨架（`scripts/measure_slide_layout.py`）

在写第一行 HTML 之前，先对参考图目录运行本地 Pillow 骨架脚本（`< 0.5s`），把每页的真实背景色与渐变、背景纹理能量、多色光晕扩散、背景实现建议、主墨色、强调色、明暗极性、顶栏对齐锁、左右内容包围盒与估算标题字高全部直接映射到 **`1920×1080` 精确像素坐标**，保存到 `verify/layout-skeleton.json`：

```text
<python> scripts/measure_slide_layout.py --ref-dir assets/reference --out verify/layout-skeleton.json --json
```

关键产出字段（写 HTML 时直接照着落位，禁止盲目目测 1K 原图猜字号和边距）：
- `deck_summary`：`polarity`（`light`/`dark`/`mixed`）、`dominant_bg_hex`、`dominant_ink_hex`、`dominant_accent_hex`、`backdrop_recommendation`、`clean_backdrop_slides`、`header_lock`（全套统一 `top_px` / `left_px` / `right_inset_px` / `logo_height_px`）；
- `slides[i]`：`bg_hex`、`has_gradient` / `bg_gradient`、`gradient_delta`、`bg_texture_energy`、`bg_hue_spread`、`backdrop_recommendation`（`flat_solid` / `css_micro_gradient` / `clean_backdrop_plate`）、`ink_hex`、`accent_hex`、`layout.split_x`、`layout.left_bbox` / `right_bbox`、`layout.has_right_visual_bleed`、`typography.headline_est_font_px`、`typography.hero_kpi_est_px`。

## 三、多文件按页分片 + 确定性壳组装 HTML（`scripts/deck_shell.py`）

**禁止手写 150+ 行重复样板代码**（`@font-face`、`.deck-stage`、`fitStage()`、`?slide=1..N`、键鼠翻页与底部控件），也**不要把多页直接堆在单个巨型文件中串行输出**。标准做法是先写共享 `web/theme.json` 与每页独立的 `web/slides/s01.html..sNN.html`，再交由 `scripts/deck_shell.py` 确定性合并为单文件 `web/index.html`：

```text
# 推荐（默认）：多文件按页分片合并（支持 4+ 页宿主并行子 Agent 分头写 s01..sNN.html，每页落盘即可提前合并预览）
<python> scripts/deck_shell.py --slides-dir web/slides --theme web/theme.json --ratio 16:9 --out web/index.html --json

# 兼容方式：单份 fragments.json 一次组装（仅用于单页或脚本批处理）
<python> scripts/deck_shell.py --input fragments.json --out web/index.html --json
```

`web/theme.json` 示例（跨页复用的类如 `.abs`、`.card`、`.slide-header` **必须**写进 `global_css`）：

```json
{
  "title": "Deck Title",
  "font_style": "sans",
  "polarity": "light",
  "bg": "#F7F8FA",
  "bg_image": "../assets/reference/bg-plate.png",
  "ink": "#1F2328",
  "accent": "#3A83EF",
  "global_css": ".abs { position: absolute; }"
}
```

单页分片 `web/slides/s01.html` 示例（也兼容 `s01.json`）：

```html
<!-- slide: {"slide_number": 1, "bg": "#F7F8FA", "bg_image": "../assets/reference/bg-plate.png"} -->
<style>
/* 单页 CSS 会被 deck_shell.py 自动作用域隔离到 .slide[data-slide="1"]，不会串扰其他页 */
.hero-title { font-size: 112px; font-weight: 800; }
</style>
<div class="slide-body">
  <h1 class="hero-title">标题文案</h1>
</div>
```

> **重要工程纪律**：
> - **CSS 作用域隔离**：`deck_shell.py` 会自动把每页 `<style>` 里的选择器加上 `.slide[data-slide="N"]` 前缀。若把通用类（如 `.abs`）只写在第 1 页 `<style>` 里，第 2–N 页会完全失效——跨页类一律写进 `web/theme.json` 的 `global_css`。
> - **单页微调不翻编译产物**：需要改某页时，直接读写对应的 `web/slides/s0K.html`（通常 30–60 行）再重跑 `deck_shell.py`，严禁在 1,200 行的编译产物 `web/index.html` 里盲翻源码。
> - **`bg_image` 规则**：`theme.bg_image` 作为整套默认底图；单页设置 `"bg_image": ""` 可显式关闭默认底图；`data-bg` 始终只输出纯色 Hex（绝不混入 `url(...)`），确保 16:9 视口外边缘留白永不拉伸背景画作。

### `deck_shell.py` 自动内建的工程护栏

1. **零构建兼容 `file://` 与图标零 404**：内联全部 CSS/JS，内置 `<link rel="icon" href="data:,">`，禁止 `fetch()` 本地 JSON。
2. **免费商用中英文字体库与 400–900 真实字重阶梯**：
   - `deck_shell.py` 内置 5 套免费商用中英搭配（`theme.font_style`）：`"sans"`（阿里巴巴普惠体 3.0 + Plus Jakarta Sans）、`"tech"`（普惠体 3.0 + Space Grotesk + JetBrains Mono）、`"serif"`（思源宋体 Noto Serif SC 200–900 + Fraunces + IBM Plex Mono）、`"editorial"`（朱雀仿宋 + Instrument Serif + IBM Plex Mono）、`"poster"`（阿里妈妈数黑体 + 普惠体 3.0 + Space Grotesk/Syne）；
   - 页面 CSS 统一使用 `var(--font-display)` / `var(--font-sans)` / `var(--font-num)` / `var(--font-mono)`，大标题按原稿厚重度直接使用 `font-weight: 800` 或 `900`（不再受限于 macOS W6 半粗天花板），未装字体宿主回退时仍保证 `HiraginoSansGB-W6` 排在 `PingFangSC-Semibold` 之前；
   - 字体尺度与零漂移铁律（`1920×1080`）：**阶段二是忠实还原 `s1..sN.png`，不是重新设计**。优先对齐 `measure_slide_layout.py` 实测的 `headline_est_font_px`（±15%）、`hero_kpi_est_px`（±15%）与外边距，并按表达模式与参考图等比拉足字号与墨量：
     - **现场演讲 / 展示型**：页眉/页码 `22–28px`，二级标题与序号 `36–64px` 粗体，正文/列表/说明 `26–36px`（绝不写网页式 `14–18px` 小字），表头/图注 `22–28px`，大 KPI 数字 `140–260px`（`tabular-nums`）；无参考值时兜底：封面主标 `104–140px`、内容主标 `84–116px`、正文 `26–34px`；
     - **脱手传阅 / 管理咨询 / 数据报告型**：Action Title `42–58px` 粗体、单行副标 `22–26px`、模块小标 `24–30px`、正文/要点/数据表格 `17–24px`、坐标轴与底部来源 `13–16px`；
     - **通用锁定**：**逐字锁死文案**（不凭空加删行），**锁死色值与分隔线粗细**（不把黑字改橙或把实线淡化成浅灰），**锁死图表包围盒高度与点/柱密度**（视觉非背景墨量比 `ink_parity.nonbg_ratio` 保持在 `0.80–1.20`）。
3. **无黑边无缝视口缩放、分页打印与触屏翻页**：`html, body` 动态同步当前页 `data-bg`（零黑边、零阴影）；`.deck-stage` 锁定 `position: absolute; left: 50%; top: 50%; width: 1920px; height: 1080px;` 并用 JS `fitStage()` 做 `translate(-50%, -50%) scale(Math.min(innerWidth/1920, innerHeight/1080))`；`?slide=1..N` 自动激活 `body.capture-mode` 隐藏控件与触屏热区；内置 `@media print`（`@page { size: 1920px 1080px; margin: 0; }`，自动展开全页、解除缩放并按页分页，浏览器直接打印/另存 PDF 即为标准 16:9 演示稿）以及触屏设备的左右隐形点击翻页热区与左右滑动翻页（桌面精细指针下自动隐藏热区）。
4. **PPTX 友好 DOM 约定**：全部文字保持真实 HTML 文本（不栅格化），卡片、细线、强调竖条使用清晰 CSS `background` / `border` / `border-left` / `border-radius`，确保 `html_to_pptx.py` 1:1 转为原生对象。
5. **克制动效与一镜到底双端协议（HTML + 原生 PPTX 同源）**：
   - `theme.motion` 默认 `"none"`（纯静态，不加任何入场与转场）；用户明确要动画时才设 `"refined"`（克制）或 `"cinematic"`（发布会节奏）；单页片段可选 `transition`（`"auto"|"none"|"fade"|"push"|"morph"`）与 `transition_dur`（ms）。
   - **一镜到底（Morph）**：整套 10–15 页只在 **1–3 处核心转折**使用；在前后相邻两页的 **1–3 个锚点元素**（主视觉图、大号 KPI、核心卡片/短标题）上标记相同 `data-morph-id="hero-card"`，HTML 端执行零克隆 3 层 FLIP 平滑插值，PPTX 端自动生成 `!!hero-card` 命名配对与 `<p159:morph option="byObject"/>`（附 `<mc:Fallback><p:fade/></mc:Fallback>`）。**严禁**对长段正文段落加 `data-morph-id`。
   - **页内入场（`data-anim`）**：每页最多分 2–3 个语义层标记 `data-anim="fade|float-up|float-left|scale-in|wipe"` 与 `data-anim-order="1|2|3"`（默认随页自动错峰完播，对应 PPTX `withEffect`；仅在需要点击分步揭晓时加 `data-anim-trigger="click"`）。`body.capture-mode`（`?slide=N`）自动禁用一切动效并直达终态，保证核验截图与 PPTX 提取零污染。

## 四、快速 HTML 核验 → 按需通用原生 PPTX（`html_to_pptx.py` + `verify_deck.py`）

### 1. 先跑快速 HTML 核验（`--skip-pptx`，约 3 秒）

改稿与打磨阶段**严禁反复等待 LibreOffice 渲染**。先用 `--skip-pptx` 快速采集全部 HTML 画面、检测 `1120×680` 无缝缩放与零溢出，并生成 `verify/compare-ref-vs-html.png`：

```text
# 首次全量快速 HTML 核验
<python> scripts/verify_deck.py --html web/index.html --ref-dir assets/reference --out-dir verify --skip-pptx --json

# 修改单页（如 web/slides/s04.html）后的快速增量核验
<python> scripts/verify_deck.py --html web/index.html --ref-dir assets/reference --out-dir verify --skip-pptx --slides 4 --json
```

**只要 `verification_ok` 为 `false`（含 `fidelity_issues` 阻断项），还原任务即未完成，严禁直接结束交付**。碰到以下三类阻断项时按对应方式一次修好并重跑 `--skip-pptx`：
- **背景不一致（`background-mismatch`）**：设计稿底色偏离（ΔE > 12）或原稿带纸纹/肌理而 HTML 退化为平涂时，必须复用 `bg-plate.png` 或为该页生成去字净板写入 `bg_image`。
- **标题缩水或字重过轻（`headline-scale`）**：HTML 标题高度低于设计稿的 80% 或标题框内墨量密度低于设计稿的 70% 时，按 `measure_slide_layout.py` 量出的 `headline_est_font_px`（`headline_px`）和 `800–900` 粗字重拉足标题体量。
- **多出原稿没有的文字（`extra-text`）**：HTML 可见字数超出 `prompts/sN.txt` 逐字清单 30% 以上时，只保留设计稿上已有的文字，删掉自行添加的段落、解说或页脚。

亲自用看图能力检查 `verify/compare-ref-vs-html.png`，确认标题文案、字重、超级数字比例与版式拓扑完全忠实参考图；若有偏差集中一次修改后重跑 `--skip-pptx`。若交付模式为「仅网页演示」，通过此处即可交付结束。

### 2. 按需编译 100% 原生 `.pptx` 与单次终审

仅当用户需要 `.pptx` 文件时，才调用通用 DOM 编译器 `scripts/html_to_pptx.py`（直接解析任意自由布局 `web/index.html` 的真实 DOM 几何、层级与行内 run，按 `0.5 pt/px` 与 `6350 EMU/px` 写入 `<a:latin>` + `<a:ea>` 原生文本框与单边细线矩形；自动将 `.slide` 单张背景图、复合渐变底与底层满版 `<img>` 写入锁定原生 `<p:bg><p:bgPr><a:blipFill>` 并自动按 SHA-1 去重；自动将 WEBP/AVIF 等非常规位图转码为带透明通道 PNG 防止 `python-pptx` 报错；自动以 2× DPR 透明 PNG 高保真保留旋转/斜切装饰图形），再执行**单次**双端并排核验：

```text
<python> scripts/html_to_pptx.py --html web/index.html --out dist/deck.pptx --audit
<python> scripts/verify_deck.py --html web/index.html --pptx dist/deck.pptx --ref-dir assets/reference --out-dir verify --json
```

用看图能力核对 `verify/compare-html-vs-pptx.png`，确认无意外折行、无字重退化、无图形错位。

## 五、高频还原踩坑对照表

| 问题现象 | 根因 | 标准修复动作 |
| --- | --- | --- |
| `<1920px` 浏览器视口页面被裁切或压成方框 | 手写 CSS `scale(calc(...))` 或 flex-shrink 压缩舞台 | 统一使用 `scripts/deck_shell.py` 壳组装，内置绝对居中 + JS `fitStage()` |
| 中间微调阶段每次等 15–30 秒 | 每轮 HTML 修改都触发 LibreOffice `.pptx` 渲染 | HTML 精修全程传 `--skip-pptx`，仅终稿按需跑一次 `html_to_pptx.py` + 终审 |
| macOS 无头浏览器中文标题字重异常 | `PingFangSC-Semibold` 排在 `HiraginoSansGB-W6` 前，或宋体字重绑定缺失 | 使用 `deck_shell.py` 内置 `@font-face` 顺序（无衬线 `HiraginoSansGB-W6` 在先，衬线按 `400–600` 常规/中等字重渲染） |
| 还原后坐标、配色或字高偏离参考图 | 凭肉眼估测 1K 原图像素 | 先跑 `scripts/measure_slide_layout.py` 读取 `1920×1080` 实测骨架与色值 |
| PPTX 字号或坐标整体放大 1.5 倍 | 误用 96 DPI 的 `0.75 pt/px` | 统一使用 `0.5 pt/px` 与 `6350 EMU/px`（`html_to_pptx.py` 已内建） |
| Keynote/PowerPoint 中文换行跑偏 | 仅写 `<a:latin>` 缺 `<a:ea>` | 同步写入 `<a:ea>` 并设 `margin=0` |
