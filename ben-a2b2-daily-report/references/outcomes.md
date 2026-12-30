# 日报与设计周报共同选题

只在 Ben 需要时运行。Bot 准备输入并核对结果，Ben 无需维护表单。代码只读报告定稿、交接与私有选题记录，推荐不产生任何确认、发送、同步或发布。工作流继续以 Linear、GitHub、SIT 晋级、设计资料和本人沟通为证据。

## 共用事实与边界

- 本机入口 `/Users/ben/.skills-manager/skills/ben-a2b2-daily-report/scripts/outcomes.py`，Python 3.11+。私有目录 `~/agent-docs/a2b2/reporting/`（目录 700，文件 600）。除本机交接与独立的[体验问题登记](issue-intake.md)外仅 Reporter 维护。重建索引不得删除防重登记。禁止进入产品仓库、周报构建目录、邮件、Pages 或 Linear。不得存原始通信、凭证、客户资料。不会唤醒其他 Bot。
- 选题先运行 `python3 -B ~/.skills-manager/skills/ben-a2b2-daily-report/scripts/outcomes.py history`。每次从各日 final.json 和各期 decisions.json 的 finals 重建，读取 events、handoffs 和 decisions。定稿或确认 Gate 1 后运行同一命令的 `refresh`，原子更新 reporting/index.json 并读回核实。索引可重建，不手改。只读查询不刷新文件。单一渠道缺失时先用原 Skill 核对可用资料，注明缺口，无法确认的放复核，不能把缺失当未报或零项。
- 同一产品行为、平台和变化合并为一个稳定 id。优先沿用既有周报 id、总控交接 id 或日报 outcomeId，旧日报按 PR、relatedIssues、标题及实际内容归并。相同票号、共享 PR、同一主题单独均不足以证明重复。无票成果也保留稳定 id。查跨渠道时按 id、票号、PR 及内容联合判断。确认实际不同的迭代用新 id 和简短 delta 说明新证据，同批共用票或 PR 的独立改动另用 distinct 记录区别。无法判断时先复核。不得靠改 id、改标题、拆分 PR 或重开票制造成果。
- 日报只以 D 以前各日最新定稿中 work、ux 的实际内容去重。next 和 assessment 只算提及，体验重叠仍应避免。周报只以目标期以前各期最新定稿的实际交付去重。日报已写不妨碍周报展开，周报已写不使旧交付变成今天的工作。定稿不等于邮件已发。保留同日或当期现有选择和手改。
- 总控交接按 at 和截止时间还原。按 item、id、平台、PR 追溯版本，withdrawn 撤销对应未报变化并提示复核。交接只提供线索，main 不证明 SIT，SIT 不证明部署。交接未覆盖时沿用原发现方法。
- 按实际日期将本轮精简事实放在私有目录 daily/YYYY-MM-DD.json 或 weekly/YYYY-MM-DD.json。脚本也接受标准输入。只保存必要证据指针、简短内容和选题信号，按需复查上次未选项。用带时区的 ISO 时间，展示用新加坡时间。保留 Ben 明确决定，刷新时重算其余推荐。不要把试跑、历史演练或测试写到正式目录。两个命令均不改选题记录。

## 日报推荐

日报工作台与 `outcomes.py daily` 在排序前共同读取本机 `reporting/board/removed.json`，永久排除 Ben 在缓冲池二次确认删除的同一任务及对应计划。恢复推荐、刷新索引和重新收集证据均保留排除记录。不要用改名或更换计划 ID 绕过排除。该记录独立于周报与定稿历史。

在日报 Skill 第 1、2、3 节所有渠道、验收和历史规则核实后运行 `python3 -B ~/.skills-manager/skills/ben-a2b2-daily-report/scripts/outcomes.py daily <本轮私有输入文件>`。以下是格式示例，所有时间、内容和标记均须依据实际证据填入。

```json
{
  "cutoff":"2026-12-23T18:00:00+08:00",
  "facts":[{"id":"sample","title":"示例","linear":["ENG-0000"],"prs":[],"parent":null,"state":"In Review","source":"pool","ux":true,"at":"2026-12-23T11:00:00+08:00","evidence":"原事项事件引用","verified":true,"priority":2}],
  "plans":[{"id":"sample","linear":["ENG-0000"],"prs":[],"parent":null,"state":"In Review","created":"2026-12-20","at":"2026-12-23T11:00:00+08:00","mine":true,"leaf":true,"trista":false,"action":"汇报并跟进验收","verified":true,"evidence":"工单记录","priority":2}]
}
```

1. **忽略池与来源**：凡 `parent` 为 `ENG-1161`（Long-term backlog）或其自身为 `ENG-1161` 的条目在 `facts` 与 `plans` 中全部直接忽略。`ENG-1144`、`ENG-1145` 及其子票仅可作为 `finding` 线索，默认排除出 `plans`（明日重点）。
   - `source` 依次为 `today`（本人当天需直报的交付、决策、协作、市场/紧急任务或无票工作）、`pool`（进入汇报缓冲池的已完成或持续推进非父票任务，兼容旧值 `pr` 和 `active`，不设 7 天过期窗口）、`finding`（核实仍存在且未安排的非 Trista 体验问题，不设 3/14/30 天时间分层）。
   - `at`（或 `completedAt`）对已完成缓冲池任务取 **「变为非 `In Progress` / 提交 PR 的完成时间」**（作为 FIFO 排队基准），对 `today` / `In Progress` 取当日/最近实质进展时间，对 `finding` 取最初发现时间（巡检已批准项优先沿用 `firstSeenAt`）。
   - **`In Progress` 续报与终报状态机**：`facts` 填真实 `state`（或 `inProgress: true`）。往期仅在 `In Progress` 状态下汇报过的任务（`index.json` 记 `stage: "In Progress"` 或 `unfinished: true`）不算终报，次日若仍为 `In Progress` 则继续进入今日工作并标 `In progress`，直到变为非 `In Progress` 当天完成最后一次今日工作汇报后正式出池（之后才拦截进 `prior` 并排除出 `plans`）。
   - `finding` 需提供 `linear`、实际 `state`、`origin`（核实为 `ben` 或 `other`，`trista` 与 `unknown` 排除）、`openVerified`、`started`、`scheduled`、相关解决 `prs`。只读核对 `~/agent-docs/a2b2/ux-findings/approved-manifest.json`、防重库与 Linear 原票。固定附加 1–2 条，措辞用「后续会考虑……」。
2. **首段配额与排序**：市场相关、紧急任务、Trista 优先或管理层明确要求标 `must`（或 `trista: true`），允许当天直报。第一部分「今日工作 + UI/UX 改进」控制在 3–5 项，固定附加 1–2 条合规 UX 发现，使总计不少于 5 条（素材不足时不凑数，必要项不截断）。排序依次为：① `must`/`trista` 直报 → ② 呼应昨日「明日重点」 → ③ 仍在 `In Progress` 的持续任务 → ④ 缓冲池其余已完成任务按 **完成/提 PR 时间（`completedAt`/`at`）严格 FIFO**。`In Progress` 统一标 `In progress`；非 `In Progress` 终报时 UX 文案不写「已上线/已合并」等发布状态词。
3. **明日重点（`plans`）**：默认推荐 3 条，不设 7 天建票窗口，也不拦截已做完/已合并但尚未终报出池的任务。每个有票计划都要显式填核实后的 `parent`（无父票填 `null`）。默认过滤 `ENG-1161`、`ENG-1144`、`ENG-1145` 及其子票、`Canceled`/`Duplicate`、非叶子票、以及已在往期或当日「今日工作」以非 `In Progress` 状态终报出池的票（除非显式有独立 `followup`）。排序固定三层：
   - 第一层：**Trista 提交反馈（`trista: true`）或紧急/强时效需求（`must: true`）** 始终优先；
   - 第二层：**已做完在缓冲池排队的未终报任务**，严格按 `completedAt` / `at`（变为非 `In Progress` 或提交 PR 的完成时间）FIFO 优先排入「明日重点」，次日顺承进「今日工作」；
   - 第三层：不足 3 项时，从**未完成的待做任务**按 `In Progress → Todo → Backlog` 及建票时间 FIFO 补齐。
4. 输出 `work`、`ux` 和 `next` 的 id 映射回中文三段草稿。同项只写一次。`prior` 是已完成终报的历史重复匹配，`review` 是证据缺口或冲突，`alternatives` 只供替换，`reserve` 是今日未报、留存缓冲池继续排队的条目，`recheckTomorrow` 与 `daysAtThree` 统计缓冲池剩余可用储备。次日报告必须重新验证 Linear 实时状态与定稿，不能机械复用昨日清单。
5. 审核区只显示推荐数量、重要例外、缓冲池未报条数与按每天 3 条粗估的余量 `daysAtThree`。未知时不估算。已答过的问题不再问。一条回复可确认推荐、换项、补充个人体验、明确批准定稿并另行授权草稿。没有授权不写 Gmail。

## 设计周报推荐

严格按周报 Gate 1 先核验 SIT 与独立设计两条线。合并现有选择、到期顺延及待核实项，包含滑出 14 天的到期项。按下例生成私有输入，运行 `python3 -B ~/.skills-manager/skills/ben-a2b2-daily-report/scripts/outcomes.py weekly <本轮私有输入文件>`。

```json
{
  "start":"2026-12-23","cutoff":"2026-12-29T17:00:00+08:00","likelyNext":{"1":2,"2":4},
  "facts":[{"id":"sample","title":"示例","linear":["ENG-0000"],"prs":[123],"tier":1,"stage":"sit","at":"2026-12-27T12:00:00+08:00","verified":true,"evidence":"晋级标签及提交","priority":4,"flex":true}]
}
```

- start 用目标 ENG 周三。stage 为 sit 时 at 取实际首次合入时间，独立设计用 design_delivered、空 prs、真实 state 和连续完成起点。多 PR、多票逐项保留原时间，合并组以全部必要部分就绪时判断资格。未证实、仅 main、回滚、仅部分落地、重开或归属存疑列复核。独立设计的历史补报标 catchup。票号、标题、id、范围、平台、时间、证据应能回查。
- 本期已选、到期顺延、上期承诺、管理层重点、时效性营销、跨团队依赖与风险优先。后三类及其他关键项标 must。只对非紧急、可独立择期展示的内容设 flex。周末至周二的新成果、同主题后续将齐、素材待补可优先建议顺延。重要性用 priority，数值越小越优先。独立设计完成默认保留，只有 Ben 明确允许顺延该设计时加 deferDesign。强制保留项可突破目标数量。
- 只读评估下一 Cycle 未重复的独立成果和已有目标期顺延。按 Tier 统计有实质进度、依赖明确、预计具备交付条件的数量 likelyNext。未排期、高风险、被阻塞、重复子票和单纯意向不算确定量。列明不确定性与大型项目对产能的影响。资料不足对应值填 null，不作零。先预测，无需提前确认 Ashok 计划。 ENG-1144、ENG-1145 及其储备子票从下期预测和计划中排除。已核实的 SIT 交付仍按原规则单独核算。
- Tier 1 目标 4–6 项，余量参考 2–3 项。Tier 2 目标 6–10 项，余量参考 3–5 项。高于建议上限可顺延，预测缺口大时在保留下限和必报项后增加余量。forecast 按级别给出本期数、建议顺延数、下期预计数。预测绝不作实际交付或写进下期承诺。
- select 是建议纳入，defer 为建议整项顺延至 target，hidden 为已生效的隐藏项。prior、review、任何待补证据及优先项冲突需私下核对。Gate 1 只请 Ben 批量确认推荐并指出例外。既有决定优先。未获确认不落选题决定。确认后按 Gate 1 写回原唯一决策文件，不用本工具另建决策表。定稿前重新核验事实和实际采用的范围，不重问原决定。
- **方案 B** 仅作用于设计周报。只以 Ben 已确认的本期范围生成全套输出。未到期的顺延项在标题、正文、图库、隐藏元数据、计数、封面、Markdown、下期计划、邮件和发布页均不得出现。本期完全移出，保留真实交付时间。下期核实后首次完整呈现，跨期明确原日期或周期，不冒称当期新增。不能为顺延改交付、Linear、PR、部署或工程周报。
- 本地预览生成后、定稿或对外操作前运行 `python3 -B ~/.skills-manager/skills/ben-a2b2-daily-report/scripts/outcomes.py check <报告目录>`。比对清单和批准范围，检查顺延 id、标题、工单和 PR 的意外引用。再人工核对实际范围、双语同义内容、图片与计数、计划、附件和邮件。命中同票不同成果时核实独立范围再区分。不得仅为通过校验删除私有顺延记录或放宽范围。
