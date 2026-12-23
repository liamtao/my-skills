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

在日报 Skill 第 1、2、3 节所有渠道、验收和历史规则核实后运行 `python3 -B ~/.skills-manager/skills/ben-a2b2-daily-report/scripts/outcomes.py daily <本轮私有输入文件>`。以下是格式示例，所有时间、内容和标记均须依据实际证据填入。

```json
{
  "cutoff":"2026-12-23T18:00:00+08:00", "mentionsChecked":true,
  "facts":[{"id":"sample","title":"示例","linear":["ENG-0000"],"prs":[],"source":"today","ux":true,"at":"2026-12-23T11:00:00+08:00","evidence":"原事项事件引用","verified":true,"priority":2}],
  "plans":[{"id":"sample","linear":["ENG-0000"],"prs":[],"parent":null,"state":"In Progress","created":"2026-12-20","mine":true,"leaf":true,"action":"复查指定场景","verified":true,"evidence":"工单记录","priority":2}]
}
```

1. source 依次为 today（本人今天的交付、决策、协作、测试等，包括没有票的工作），pr（关联 Linear、近 7 天创建且有效的未报 PR），active（已核实仍在推进的体验工作），finding（核实仍存在且尚未安排的非 Trista 体验问题）。at 依次用今日实际事件、PR 创建、最近实质进展和最初发现时间（缺失时保留建票时间并注明）。只在核完实际贡献或问题来源、范围、日期、历史正文及相应资格后设 verified。核完往期所有栏目及正文后才能设 mentionsChecked。补写过去日期必须还原当时事实。
   - finding 需提供 linear、实际 state、origin（核实为 ben 或 other，Trista 为 trista，未知为 unknown）、openVerified（当轮核实仍有效）、started、scheduled、相关解决 prs。仅在读回原票、未删除且已排除失效和重复时设 openVerified。超过 30 个自然日的补当日复核时间 recheckedAt，保留 at。发现最多 2 条，实际进展足够时不占位，不可通过标记 today 绕过。Trista 反馈后续真实解决仍可按增量写进展。
2. must 只给管理层明确要求、承诺到期、重大风险及阻塞等须交代事项。先核对昨日计划，再按价值给 priority（1 优先，默认 5）。重要的 UX 项可加 important。先取真实新增工作，再按近期未介绍的改进及发现补充。通常取 3 条，7 条以上或至少 5 项重要时取 5 条。数量不足时不凑数，必要事项不截断。UX 文案仍不写状态，旧内容按「近期改进」「此前观察」区分，不写为今天新完成。
3. plans 用新加坡建票日期 created。优先承诺、阻塞解除、紧急验收和进行中工作。每个有票计划都要核实 parent（ENG 号，无父票显式 null）。不明时转复核。默认过滤 ENG-1144、ENG-1145 及其子票，包括备选和延续项。近 7 天转入 ENG-1125 的旧票填核实的 promotedAt，其他旧票仅经上期未完核实才设 continuation。已合并用 merged，只有确有具体后续验收、评审或跟进任务才填 followup 和相应 action。不得重排已交付开发。计划与当日汇报独立，推荐不构成承诺。
4. 输出 work、ux 和 next 的 id 映射回中文三段草稿。同项只写一次。prior 是同渠道可能重复的历史匹配，核对其中是否有实质新进展。review 是证据缺口或冲突。alternatives 只供替换。reserve 是本次未选的体验建议，recheckTomorrow 为按窗口可能仍有效的部分。今天的动作仅在另有次日可用的合规来源时才标 recheckTomorrow。次日报告必须重新验证时间、状态、贡献和定稿，不能机械复用昨日清单。
5. 审核区只显示推荐数量、重要例外、未报素材条数与按每天 3 条粗估的余量 daysAtThree。6–9 项是参考，非硬指标。未知时不估算。已答过的问题不再问。一条回复可确认推荐、换项、补充个人体验、明确批准定稿并另行授权草稿。没有授权不写 Gmail。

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
