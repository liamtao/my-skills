---
name: ben-a2b2-submit-pr
description: 在 Ben 的 A2B2 项目提交或更新 PR 时使用。走团队门禁，按要求逐层提交 GitHub stack。提交后同步 Linear，有对应工单就发交付评论，查重后确认缺工单就创建。
---

# Ben 的 A2B2 PR 入口

用中文沟通。此技能只编排个人扩展；团队提交规则和 Linear 记录规则分别由下游技能维护。创建、编辑或部署此技能本身不启动提交流程。

## 1. 读取依赖并确定范围

- Ben 明确要求「链式提交」或「提交为 GitHub stack」时，按[链式提交](references/stacked-pr.md)确定范围，使用团队的「逐层提交 PR」策略。普通提交沿用现有策略选择和提交步骤。
- 以当前选定 checkout 的 Git 根目录为准，遵循该目录的 `AGENTS.md`。PR 提交和 Linear 同步使用主 checkout 的最新个人 `AGENTS.override.md` 及总控规则。
- 在分支操作或提交准备前，读取该 checkout 的 `.agents/skills/a2b2-pre-push-checks/SKILL.md` 及其 `references/pull-request.md`。始终使用仓库当前版本，保持团队文件原样。
- 在改名前从原始需求、工作项或工作区关联确认开发来源的 Linear 工单，记录其 ID 和链接。PR 创建后的自动关联只说明已关联。来源存在歧义时先核对或询问。
- 确认 Git 根目录、当前分支、工作区、worktree、远端、upstream 和已有 PR；保留其他任务的改动。按团队准备流程确定实际 PR base。涉及未合入的祖先层时，先复用已确认的 PR 策略；尚未确定则按团队流程询问，不能默认把祖先改动全算进本次 PR。
- 分析实际 base 到 head 的完整改动、提交历史和本次拟提交文件。范围确定后才命名；不以最近一次 commit 或分支旧名代替实际改动。

完成条件：本次 PR 的目标范围和 base 已确定，或阻塞与可继续的独立工作已说明。

## 2. 为尚未发布的普通主题分支命名

根据改动的主要用户结果生成简洁英文名称，沿用 `codex/<surface>-<type>-<topic>`；已有明确 ticket 时可用 `codex/<surface>-<type>-<ticket>-<topic>`。surface 如 `mobile`、`portal`、`marketing`、`repo`；type 如 `ui`、`ux`、`fix`。使用小写 kebab-case，省略日期和堆叠序号。当前名称已经准确表达该结果时保留。

若存在本次获准提交的改动，先按团队准备流程完成该提交，再在首次推送前检查以下条件。只有全部成立才自动本地改名：

- 当前是 Ben 的普通主题分支，工作区干净，无进行中的 Git 操作；不是 `main`、`sit`、`prod` 或其他 release／他人分支。
- 最新远端及 GitHub 查询证明旧分支未发布：没有 upstream、同名远端分支或已有 PR（含关闭和合并的 PR）。查询失败或证据不完整时保留原名。
- 没有其他分支通过本地 stack 元数据或 PR base 依赖它，也没有尚未确认的叠加关系。检查 `branch.*.a2b2-stack-parent` 等现有记录；存在依赖时保留原名。
- `git check-ref-format --branch` 验证通过，新名称在本地及相关远端均无冲突。

改名前报告旧名、新名及对应改动，随后执行已获准的 `git branch -m <new-name>`，不用 `-M`。核对 HEAD SHA、工作区和当前分支配置保持一致。自身已有 stack 元数据随本地分支配置保留；无法确认关系时跳过改名。

已推送、有 PR、存在依赖或其他条件不满足时，说明原因并沿用原名继续提交。改名不附带远端删除、远端改名、rebase 或 force-push；这些操作需要另行明确授权。更新同一 PR 时不反复改名，也不为改名自动 stash、丢弃文件或提交无关改动。

完成条件：已核验本地改名，或已说明保留原名的原因。

## 3. 按团队技能完成提交

继续执行 `a2b2-pre-push-checks` 和 PR preparation，在本次授权范围内完成所需门禁、提交、推送及 PR 创建或更新。门禁命令、截图、附件、模板及 draft／ready 规则以团队当前文件为准，不在个人入口复制或简化。

复用本次范围和修订仍适用的已完成步骤与授权。遇到检查失败或必需覆盖缺口，按团队规则停在对应阶段。若团队规则允许本次提交 draft PR，则提交并核验后继续同步 Linear，注明实际检查结果与缺口。合并和部署各自需要授权。

需要在浏览器中打开 GitHub、编辑 PR 或上传验收截图／录屏时，使用 ego-browser，并明确选择 Ego Lite 的 `Liam` profile。按当前 ego-browser 指南查询 profile ID 后创建对应 TaskSpace；现有 GitHub 连接器足够时继续优先使用连接器。

凡提交或更新涉及可见界面的 PR，拍摄和选择证据前先读[PR 截图、录屏与周报复用](references/screenshots.md)。存量界面使用实际 base 和 head 的同样本、同主题、同状态对照。新增页面和板块按[交付截图规则](/Users/ben/.config/a2b2/orca-ux-coordinator.md#新页面与新板块的交付截图)展示成品及入口。仅当改动需要动态画面才能直观展示设计效果或解决方案（如动效、过渡、优化交互层级解决问题、流式渲染、手势或滚动联动）时，按同一指南补充静音 H.264 MP4 短录屏，起止留短暂停顿以标示循环节点，并保留母版与封面帧供周报复用。

保存未标注的高清原图与录屏母版，按最终栏宽检查裁图像素和可读性。只有在较大场景中需要指出局部时才在静态图副本加红框，禁止整图外框。将图片、录屏和图注内嵌到 PR 正文（视频优先通过 Ego Lite 的 `Liam` profile 上传 `.mp4` 获取原生播放器），读回核对清晰度与可播放性，更新时替换过期证据。

独立读回 PR，核对 URL、base、head SHA、范围及 draft／ready 状态。已有 PR 时更新或复用该 PR，避免重复创建。超时或结果不明确时先查询实际结果，再决定是否重试。

在 Ben 本机为每个已核验的 `Equoragroup/a2b2` PR 登记评审跟进，使用[总控规则](/Users/ben/.config/a2b2/orca-ux-coordinator.md)的「PR 提交后的评审跟进」。在总控所属聊天内直接登记；总控派出的 worker 把登记资料放进原 dispatch 回报；普通项目会话用 `orca orchestration send --to 'bot:A2B2 UX 总控' --type handoff --subject '登记 PR #<编号> 评审' --body-file <登记资料文件> --json` 交接评审跟进。资料列出已核验的 PR、base、head 分支和 SHA、原 worktree 路径及可核验的 Orca 选择器、目标端、获批范围和出处。更新原 PR 也回传最新 SHA。提交方在本节登记评审时说明 Linear 同步由自己执行，并在下一节回报完成结果或交接待办。Ben 明确跳过跟进时尊重本次选择；按实际回执区分「已送达」「已监听」「登记受阻」，单独汇报，不影响 PR 与 Linear 流程。

链式提交逐层完成本节后，按[连接 GitHub stack](references/stacked-pr.md#连接-github-stack)创建、扩展或复用原生 stack，并读回确认。连接结果与 PR 提交结果分别汇报。

完成条件：已验证本次 PR 的实际结果，或已报告具体阻塞；区分本地验证、CI、合并和部署证据。

## 4. 交付到 Linear

PR 成功创建或实质更新并读回后，执行[总控规则](/Users/ben/.config/a2b2/orca-ux-coordinator.md)的「PR 提交后的 Linear 同步」。新增页面或板块的截图同时按[交付截图规则](/Users/ben/.config/a2b2/orca-ux-coordinator.md#新页面与新板块的交付截图)内嵌到工单正文。调用下游技能时传递 Ben 的 PR 后同步长期授权、PR 链接、实际 base/head SHA、验收结果、本次截图与录屏（如有）及本地持久证据路径。链式提交按本次指定范围逐层核对。

已有对应工单时发布交付评论，查重后确认缺工单时直接创建。使用总控规则决定本次写入授权和状态。Ben 的本次跳过或暂存指令优先。

完成条件：读回工单或评论并确认 PR 关联，把直链回报给 Ben 和总控。需要接续时，交接现有记录、待办和具体阻塞，由总控核对后继续。

## 5. 汇报

简要列出分支名及是否改名、PR 链接、门禁与验收结果及缺口。Linear 同步完成后给出工单或评论直链。暂存或写入受阻时报告实际状态。

链式提交另报 stack 编号、各层 PR 的顺序和 base，以及连接结果。已建 PR 而连接待完成时，保留 PR 链接供下次恢复。
