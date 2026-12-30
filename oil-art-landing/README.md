# oil-art-landing

Oil UI Pro 套件专属配套 Skill，专注**艺术感品牌官网与落地页**的多屏视觉构思、3 方向预览探索、提示词编译与分屏星型参考出图。

## 安装与使用

`oil-art-landing` 随 **Oil UI Pro** 一同发布，已购 Oil UI Pro 的用户通过 `oil-cli` 安装或更新即可自动同步：

```sh
npx github:oil-oil/oil-cli install oil-ui-pro
```

安装完成后，在对话中直接描述产品领域与官网/落地页视觉需求即可触发：
- 未指定具体媒介时，先判断存量品牌配色或新品牌方向，再从内置 `assets/previews/index.json`（涵盖桌面产品与移动 App 的分组 WebP 视觉锚点）挑出 3 套，通过同套 `oil-ui-pro` 的 `build_explorer.py` 生成离线 `style-explorer.html` 并排对比页；选定后按用户真实业务与品牌色做适配与派生，也可按内附语法从零自创新风格；
- 想看全部风格时，用浏览器打开 `assets/previews/catalog.html`：离线总览全部视觉锚点，可按分组筛选、点开看大图、字体与配色，点「选这套风格」复制一句带编号（如 `W17`）的话发给 Agent 即可按该风格出图；该页由 `scripts/build_catalog.py` 从 `index.json` 生成，外观与 `oil-ui-pro` 的风格对比页一致；
- 选定方向后，从 24 种跨行业模块骨架（`H1–H6` 首屏、`M1–M13` 中段含全幅破版点题带/定价/案例/步骤/规格/FAQ、`C1–C5` 收尾含可选全景叙事插画页脚）自由组合 4–6 屏，按 `1536×1024` 星型 `--ref` 逐屏出图并拼接长图；
- 如需把视觉稿落地为带前景遮挡与滚动动效的真实网页，交回同套 `oil-ui-pro` 完成纯净底图重绘、透明前景层拆出与代码实现。

## 配置与依赖

- **宿主兼容性**：宿主中立（Claude Code、Cursor、Codex、Windsurf、Cline、Antigravity、OpenCode 等支持 Agent Skills 的工具均可直接读取）。
- **脚本依赖**：拼图用同套 `oil-ui-pro` 的 `scripts/shoot.mjs --stitch`（需 Node.js 22+ 与本机 Chrome），不依赖 Pillow；参考图超过 2 MiB 时由 `oiloil-image.mjs` 惰性自动转码。
- **生图配置**：优先复用同套 `oil-ui-pro` 的 `oiloil-image.mjs`（需 **Node.js 22+** 与已通过 `npx github:oil-oil/oil-cli login` 登录的 Oil 账户积分）；未登录或用户未授权积分时，自动回退宿主原生生图或「仅提示词」模式，无需在对话中粘贴 API 密钥。

## 适用边界与数据说明

- **适用范围**：品牌官网、AI/SaaS 产品发布页与移动 App 落地页等追求「实验艺术媒介 × 轻声社论排版 × 正交微缩界面」流派的多屏视觉设计。
- **不适用范围**：不直接编写前端 HTML/CSS/React 代码（代码还原与动效实现交由 `oil-ui-pro`），不用于后台工作台/数据报表界面、非画廊流派落地页、单张通用配图或透明图标切分。
- **数据与权限**：预览对比与拼图脚本均在本地离线运行，仅在用户明确确认后才通过 `oiloil-image.mjs` 或宿主生图接口发送提示词与参考图；不读取项目敏感配置或提交用户代码仓库。
