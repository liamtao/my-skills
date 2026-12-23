# Oil Slide (`oil-slide`)

16:9 演示文稿创作 Skill：先调研真实资料并生成整套设计稿供确认，再量测坐标与配色还原为每个字都能改的网页画布，需要时导出原生可编辑 `.pptx`。

## 安装

使用 Skill CLI 安装：

```bash
npx skills add oil-oil/oil-slide
```

也可以将本目录（`oil-slide/`）直接复制到宿主对应的 Skill 目录。随后安装本地脚本所需的 Python 依赖与 Chromium 内核：

```bash
pip install python-pptx pillow playwright
playwright install chromium
```

## 执行模式

- **默认两段式（推荐）**：先调研、定调并交付 1K 设计组图与 2×2 总览，等你确认后再还原 HTML 与按需导出 `.pptx`。
- **一步到位全交付**：连续跑完调研、生图、HTML 还原、原生 `.pptx` 编译与并排核验。
- **仅网页演示**：通过 HTML 核验（`--skip-pptx`）即结束，不编译 `.pptx`。

此外也支持**仅提示词**（无生图环境或只需提示词包）与**单页改稿**（只重绘并复验指定页）。

## 设计基线

每页生图提示词末尾都会固定追加 [`references/design-baseline.txt`](references/design-baseline.txt)（英文演示对应 [`references/design-baseline-en.txt`](references/design-baseline-en.txt)）中的一段话，用于统一视觉主角、净边、字重与共享标记的位置。完整写法见 [`references/prompt-compiler.md`](references/prompt-compiler.md)。

## 随附脚本清单

与 [`SKILL.md`](SKILL.md) 保持一致，常用脚本如下：

| 脚本 | 用途 |
| --- | --- |
| [`scripts/brand_ref.py`](scripts/brand_ref.py) | 生成透明 Logo（深浅双版）与 `1280×720` 品牌参考卡 |
| [`scripts/oiloil-image.mjs`](scripts/oiloil-image.mjs) | 可选生图 CLI（Node 22+ 零依赖，支持 `--size` / `--ref` / `--background transparent`） |
| [`scripts/oiloil-connect.mjs`](scripts/oiloil-connect.mjs) | 本机文件夹连接器与本地 MCP stdio 服务（Node 22+ 零依赖，支持 `connect <folder> [--allow-write]` 与 `--mcp-stdio`） |
| [`scripts/crop_asset.py`](scripts/crop_asset.py) | 本地坐标裁切，支持遮罩、去底与边缘渐隐 |
| [`scripts/prepare_plate.py`](scripts/prepare_plate.py) | 压缩 >2 MiB 参考图（`prepare-ref`）、提取无构图色卡（`style-swatch`）与拼总览图（`stitch`） |
| [`scripts/measure_slide_layout.py`](scripts/measure_slide_layout.py) | 吸色、底图纹理判定与 `1920×1080` 坐标骨架量测 |
| [`scripts/deck_shell.py`](scripts/deck_shell.py) | 确定性组装无缝 `1920×1080` HTML 舞台 |
| [`scripts/manage_slides.py`](scripts/manage_slides.py) | 按物理页序删除或重排分片与备注，或单独调整设计稿 |
| [`scripts/html_to_pptx.py`](scripts/html_to_pptx.py) | 通用 HTML→原生 `.pptx` 编译器（锁定 `<p:bg>`、原生表格/虚线、自动转码 WEBP） |
| [`scripts/render_gradient.py`](scripts/render_gradient.py) | 无色带平滑渐变底图生成（可选） |
| [`scripts/verify_deck.py`](scripts/verify_deck.py) | `--skip-pptx` 快速 HTML 核验与 HTML/PPTX 双端并排对比 |

## 环境要求与生图配置

- **Python 与渲染**：Python 3.10+、`Pillow`、`python-pptx`、`Playwright` + Chromium；PPTX 视觉核验优先 LibreOffice（`soffice`），macOS 可回退 Keynote + `pdftoppm`。
- **字体回退**：`deck_shell.py` 优先匹配本机已安装的阿里巴巴普惠体 3.0、阿里妈妈数黑体、朱雀仿宋、思源宋体与 Plus Jakarta Sans / Space Grotesk / IBM Plex Mono，未安装时自动回退系统字体，无需额外联网下载。
- **生图与积分**：优先使用宿主自带生图工具；无内置工具时可用 `scripts/oiloil-image.mjs`（需 Node.js 22+）。登录运行 `node scripts/oiloil-image.mjs login`，查余额运行 `node scripts/oiloil-image.mjs balance`，可以在网站[查看余额或充值](https://slide.oiloil.org/credits?utm_source=github&utm_medium=readme)。随附生图工具消耗的是你的 Oil Slide 积分，新账号赠送 100 积分；若宿主 Agent 自带生图工具，则无需登录。切勿将令牌写入项目或 Skill 文件。

## 适用边界与许可

- 面向 16:9 演示文稿；不用于纵向滚动官网、普通文档撰写，或直接编辑任意来源的复杂存量 `.pptx` 文件。
- 本 Skill 基于 [MIT License](LICENSE) 开源。
