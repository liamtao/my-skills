# PR 截图、录屏与周报复用

适用于新建和更新 PR。沿用团队对实际运行界面、证据范围和上传方式的要求。先用一句话说清读者要看哪里、看出什么变化，再选最少的一组静态图或短录屏。

## 1. 固定同一场景

- 存量改动用实际 PR base 和当前 head。先查 `~/agent-docs/a2b2/designs/<slug>/before/meta.txt` 和已有验收证据。复用匹配版本与场景的图，只补缺口。新增页面只展示真实成品和入口。
- 同一对图锁定平台、浏览器或设备、角色、路由、语言、主题、默认系统字号、100% 浏览器缩放、视口宽高、方向、DPR、侧栏、滚动锚点、操作步骤和交互状态。使用同一份可公开的测试数据，固定文案、列表排序、数字、时间和模型结果。避免敏感资料、真实账户信息和带凭据的 URL。
- 同状态配对。浅色对浅色，折叠对折叠，展开对展开。若改动的是默认状态，按同一步骤呈现真实差异并写明。流程变化另用连续状态图。无可信基线时先补拍，仍无法匹配则只展示可证明的结果，说明证据缺口并按团队门禁处理。
- 等目标内容、字体和图片就绪，布局与动画稳定后再拍。鼠标移出目标，避开无关的悬停、焦点、光标、Toast、浮窗、键盘及调试层。若问题本身是遮挡、截断或加载状态，要如实保留。不要为截图改产品 CSS、隐藏缺陷或重绘内容。

## 2. 拍到足够的原生像素

- 优先直接导出无损 PNG。Web 保持真实 CSS 视口，默认按 2× 采集，窄小细节需要时用 3×，核对布局未变。原生端保留设备或模拟器原始像素。不要截图浏览器预览图、缩放过的模拟器窗口或 PR 缩略图。
- 检查**裁切后的有效像素宽度**。目标至少为周报最大正文显示宽度的 2 倍。例如 240 CSS px 的卡片需要 480 px，520 CSS px 的对照栏需要 1040 px。390 CSS px 的手机即使拍成 780 px，也不要铺满 520 CSS px 的栏。用 `magick identify -format "%f %wx%h\n" <文件路径>` 核对原图和裁图。优先限制展示宽度或补拍高密度原图，禁止插值放大充数。
- Ego Lite 按 `ego-browser` 指南操作。本机 2.3.1 实测 `page.screenshot()` 和 `raw: true` 在 2× 视口仍可能输出 1×。需要设备像素时用以下方式。在专用验收页同一轮内先设置视口，再复现场景。按实际平台选择参数，手机触控、UA 等仍沿用既定验收环境。不要在用户标签页更改设备设置。

```js
// page 为已选定的验收页，out 为新的绝对 PNG 路径。
const { writeFile } = await import("node:fs/promises")
const metrics = { width: 390, height: 844, deviceScaleFactor: 2, mobile: true }
await page.cdp("Emulation.setDeviceMetricsOverride", metrics)
try {
  // 在此复现目标状态，按页面条件等待数据及图片加载完成。
  await page.evaluate(async () => { await document.fonts.ready })
  const view = await page.evaluate(() => [innerWidth, innerHeight, devicePixelRatio, visualViewport.scale])
  const { width, height, deviceScaleFactor: dpr } = metrics
  if (view.join() !== [width, height, dpr, 1].join()) throw Error("Check viewport and zoom")
  const { data } = await page.cdp("Page.captureScreenshot", { format: "png", fromSurface: true })
  const png = Buffer.from(data, "base64")
  if (png.readUInt32BE(16) !== width * dpr || png.readUInt32BE(20) !== height * dpr)
    throw Error("Check PNG dimensions")
  await writeFile(out, png, { flag: "wx" })
} finally {
  await page.cdp("Emulation.clearDeviceMetricsOverride")
}
```

### 组件特写与同尺寸预览

按 2026-12-20 已确认的 Ego Lite 样例执行。保留上面的完整 2× 原图，在同一次设备设置、滚动位置和稳定状态下，用 CDP 从页面直接截取局部。在上面 `try` 内保存全图后执行以下片段。用实际容器选择器替换 `.mobile-body`，保留组件四周留白，避开原型工具条、悬浮切换器和设备外壳。元素须完整可见且无遮挡。

```js
const clip = await page.evaluate(() => {
  const r = document.querySelector(".mobile-body").getBoundingClientRect()
  const x = Math.ceil(r.left), y = Math.ceil(r.top)
  return { x, y, width: Math.floor(r.right) - x, height: Math.floor(r.bottom) - y, scale: 1 }
})
if (clip.x < 0 || clip.y < 0 || clip.x + clip.width > width || clip.y + clip.height > height)
  throw Error("Reframe the component")
const shot = await page.cdp("Page.captureScreenshot", { format: "png", fromSurface: true, clip })
const detail = Buffer.from(shot.data, "base64")
if (detail.readUInt32BE(16) !== clip.width * dpr || detail.readUInt32BE(20) !== clip.height * dpr)
  throw Error("Check crop density")
await writeFile(out.replace(/\.png$/i, "-detail.png"), detail, { flag: "wx" })
```

- 裁切坐标用 CSS 像素，倍率由 DPR 提供，`scale` 保持 1。不要再把坐标乘 2。示例中 387 × 629 CSS px 对应 774 × 1258 PNG，实际尺寸随内容变化。
- 核对成图的四边和定位锚点。部分响应式原型在区域截图时会重新排版，即使像素尺寸正确也会截掉顶部。遇到偏移，保持目标完整可见，在同一视口记录矩形并截取无 clip 的整屏原生 PNG。确认整屏像素尺寸后，用原图实际倍率换算裁切边界（左上向下取整、右下向上取整），无缩放裁出局部，再检查四边。
- 按周报栏宽（如手机特写 240 CSS px）及原始布局宽度各看一次。需要验证截图方法时，固定取景和状态，对照 1× 与 2×。常规交付只需保留高清证据。
- 原型内的手机框用于方案展示，不能替代实际 Portal Mobile 视口的验收。区分原型、组件样例与已交付界面。

## 3. 取景和红框

| 画面 | 做法 |
| --- | --- |
| 整页改版、单个组件或已裁到目标的特写 | 直接用干净图。禁止沿整张图、卡片外沿或设备边缘加红框。 |
| 局部调整需要上下文，或需要指出新入口 | 在场景图副本上用一个细红框标出难找的局部。留出间隙，避开文字、控件和阴影。前后标同一语义区域。新增或移除的元素仅在实际存在的一侧标注。 |
| 细节缩小后难读 | 从原图裁出同尺度的局部作为主证据。只有定位确有必要时才另附场景图。密集桌面图单独占行，手机图按内容宽度展示。 |

- 共用参照物和裁切范围，保持边距、比例与阅读顺序。用未变化的锚点保留真实位移及高度变化，避免分别自动裁边造成假差异。涉及溢出或边缘间距时保留容器边界。避免截断标题、操作、阴影和关键行。
- 例如核查卡片的折叠、展开特写都不加框。若要在整段对话里说明“查看结果”移到了哪里，只在场景图标按钮。吉祥物遮挡文字时保留遮挡证据，其他场景选无遮挡的真实滚动位置。

## 4. 保存与读回

- 每个状态保存独立、未标注的 PNG，使用已有设计目录下的 `before/` 与 `after/`，或沿用可持久访问的验收目录。示例为 `before/mobile-light-collapsed.png` 和 `after/mobile-light-collapsed.png`。另存裁图和 `-annotated.png`，不覆盖母版。勿只留拼图、标注图或临时路径。
- 在已有的 meta.txt 或验收记录中注明 base/head SHA、场景、脱敏路由与样本、视口、DPR、主题、状态、滚动锚点、裁切范围及原图路径，交接时带上路径。内部路径不进公开图注。
- 提交前按 PR 和周报预计栏宽预览，切换两图看无关内容是否跳动。让读者不放大也能认出设计差异，再用原尺寸核对字形、细线和标注。PR 中每对图写明平台、场景、版本与可见变化，使用独立图片。上传后读回正文，打开原图核对清晰度、顺序和正确版本。更新 PR 时只替换失效证据。

## 5. 动态交互录屏与周报复用

只在需要用录屏才能直观展示设计效果或解决方案时录制视频，避免用低效长录屏代替清晰静图。

### 适用范围

- **需要录屏**：动效曲线与过渡节奏、通过优化交互层级解决操作路径或信息遮挡问题、流式渲染与实时状态刷新、手势与滚动联动、抖动或闪屏类问题修复。
- **保持静态图或顺序状态帧**：纯布局重排、字号配色、文案清理、单态展示或静态组件规范；这类改动继续按第 1–4 节提供 2× 无损 PNG。

### 固定场景与循环节奏（起止停顿）

- 存量改动的 Before / After 录屏同样锁定实际 PR base 与 head、同一平台与设备、角色、脱敏测试样本、语言、主题、视口、DPR、滚动起点和一致的操作脚本。若无可靠基线先补录，无法复现时只展示改后结果并透明说明缺口。
- **起止停顿标示循环节点**：因为 PR 与周报里视频常会循环播放，每段录屏在**起始处静置约 0.6–0.8 秒**、核心交互完成后在**结束处停留约 1.0–1.2 秒**，让读者一眼感知起点、终点与重新循环的节点，也方便周报抽取干净的静态封面帧。
- **短小聚焦**：单段控制在 **3–10 秒**，只讲清一个核心动态变化；多步流程拆成多段短录屏。录前隐藏无关调试浮层与 Toast，指针路径克制、不来回晃动。

### 原生录制与裁切

- **iOS 模拟器**：优先使用 `xcrun simctl io booted recordVideo --codec=h264 --force <out.mp4>` 直接录制原生无边框视频（完成后按 `Ctrl+C` 正常写入结尾），禁止录缩放后的桌面模拟器窗口。
- **Web / Portal**：保持真实 CSS 视口与 100% 缩放，以 2×（或 ≥1080p 清晰源）、**30 fps** 采集（精细弹簧/滑动动效可用 **60 fps**）。
- **局部裁切**：聚焦单个组件或交互区时，从高分辨率原始录屏用 `ffmpeg` 无放大裁切，保持 Before / After 参照物与边距一致；禁止加整屏红框或插值放大。

### 统一转码、封面帧与体积红线

- 统一交付 **静音 H.264 MP4**（`yuv420p`、`-movflags +faststart`、`-an`），确保 GitHub PR、Linear、Safari、Chrome 与 iOS 均原生可播。禁用 GIF 作为主证据。
- 单条上传版建议 **≤ 5 MB**（留足 GitHub 10 MB 附件余量），参考转码命令：

```bash
ffmpeg -y -i raw.mov -an -c:v libx264 -pix_fmt yuv420p -crf 24 -preset slow \
  -movflags +faststart -vf "fps=30,scale=trunc(iw/2)*2:trunc(ih/2)*2" out.mp4
```

- 同步从母版导出 1 张无损 PNG 封面帧（`*-poster.png`，取开场停顿或最清晰的结果稳定帧），供周报加载兜底和打印退化。

### 持久归档、元数据与 PR 读回

- 与 PNG 一致保存在 `~/agent-docs/a2b2/designs/<slug>/before/` 与 `after/`（或可持久访问的验收目录），**禁止只保存在 `/tmp/`**。命名示例：
  - `before/mobile-light-expand.mp4`、`after/mobile-light-expand.mp4`
  - `after/mobile-light-expand-poster.png`
  - 未压缩或未裁切原始录屏另存 `*-raw.mov` / `*-raw.mp4`，不覆盖母版。
- 在 `meta.txt` 或验收记录中补录：`base/head SHA`、平台与视口/DPR、帧率、总时长、起止停顿秒数、操作步骤、裁切范围及原文件/交付文件路径；交接给总控和 Linear 时一并带上本地持久路径。
- **PR 嵌入与读回**：优先通过 Ego Lite 的 `Liam` profile 直接在 GitHub PR 正文上传 `.mp4` 获取原生托管播放器链接（或确认 `gh` 附件上传后网页端可原生播放）。每段视频上方写清平台、版本、时长与 1 句话观察重点（看哪里、动态差异是什么）；Before / After 成对标注。上传后独立读回 PR 页面核对播放器正常加载且可播，更新 PR 时替换失效视频。
