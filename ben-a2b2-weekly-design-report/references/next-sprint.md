# Next sprint for Ashok

This subtask is read-only. When invoked alone, produce only the next-sprint review and then Ashok's paragraph. Do not write the current sprint recap, edit Linear, publish, save Gmail drafts or send. During a full report run return the approved paragraph to the outer delivery workflow.

计划沿用 Gate 1 的方案 B。完整周报与独立计划都读目标期选题记录，已完成但顺延的成果不作为下一期开发、验收或计划列出。父票摘要、子票链接和 ENG-1125 专项同样剔除这些内容。关联票确有独立后续工作时仅写另行核实的未交付部分。预测余量不构成计划。

**先核实储备范围。** ENG-1144（反馈）和 ENG-1145（体验优化储备）及其子票默认不进入下一期正式计划、跨期备选或预计交付量，负责人、Cycle、状态变化均不解除。Ben 明确指定的独立计划可保留。用 Linear 分别按这两张父票和 ENG-1125 反查子票并核实截止时的归属，不能把单票返回中缺少 parent 字段当作无父票。漏页、父票不明、临时不可见时留本机复核。移入 ENG-1125 后按下方专项处理，沿用原编号。两组储备票的真实开发和交付仍按证据参与日报、周报核验。

1. 在 Asia/Singapore 确定本期对应的周二。紧接着的周三开启下一 Sprint。核对 Linear ENG Cycle 实际显示名、起止日期和工单 cycleId。按日历日期展示周三至下周二，endsAt 为排他边界。用显示名中的 Sxx，保留原始标题，不用内部 number。周一或周二新建但已归入下一 Cycle 的票放下一期，不按创建日划分。归属不明列为待确认。
2. 分页查 Linear，assignee 为 Ben (ben@a2b2.ai)，目标范围涵盖 **下一 Cycle**（以及尚未 rollover 到下一 Cycle 时，当前活跃 Cycle 中尚未交付 PR 的未完成任务），状态为 **In Progress** 或 **Todo** 的所有工单。逐票按 parentId / sub-issues 查询子票（包含已完成和归档子票）：
   - `ENG-1133` 仅作索引，不列入计划。按现有条件判断未完成子票，排除本期已确认纳入的独立设计成果，以及已经实际交付的内容。计划本身不改状态。
   - **一般规则**：对于普通父票，只取没有子票的任务（排除已合并上 SIT 仅待测试关单的工单）。
   - **`ENG-1125` 专项规则**：无论 `ENG-1125` 当前是否在下一 Cycle 或是否已设置 assignee，始终显式查询它及其全部 sub-issues，并将 `ENG-1125` 作为**单独的计划项目**列出（不因存在子票而被过滤，也不与其他项目合并）。根据 `ENG-1125` 正文描述说明持续优化工作；如果它包含未完成的 sub-issue，必须在描述中明确写出初步计划是优先优化这些 sub-issue，并具体说出每个 sub-issue 要改的内容（保留 `ENG-1125` 及相关 sub-issue 的 Linear 链接）。
   - 核对描述、评论、关联 PR 和实际发布记录。开发已完成时区分待部署 SIT、待验收、移交验收或跟进反馈。合并不证明部署，部署不证明验收。证据不足写待确认。指向同一成果的关联父子票和多 PR 合并，保留相关链接。
3. 另查截至执行时近一个月 updatedAt 内 Ben 未归入下一 Cycle 的 Todo，翻完所有页。中文分列「拟写入周报（下一 Cycle 的 In Progress / Todo）」「供参考（跨 Cycle 或未排期 Todo）」，每张都列可点击 ID、标题、当前状态、建议下一步。未排期 Todo 仅作参考。主动询问还有哪些重点要补充、删掉或调整优先级。Ben 已明确的内容直接纳入，允许无票计划，不重复询问。跨 Cycle 工作仅在 Ben 明确确认后额外纳入。没有候选就如实报告，不能用未排期 Todo 填空。
4. 等 Ben 补充或确认后，按优先级归并成少量英文要点，用 Ben 的第一人称。每条粗体短标题加一句行动及预期里程碑，区分确定项和讨论中或依赖他人的事项，不写 best effort 或未经确认的交付日期。不放截图。末尾附所有对应 Linear ID 链接，无票则省略。在完整周报流程中，将确认后的条目写入 `delivery.json` 的 `plan` 字段，由 `deliver.py` 渲染进英文 Markdown 附件（`report.md` / `design-weekly-report-sprint-N.md`），不在邮件正文展开列表（邮件正文仅用英语礼貌告知 Ashok 查看 Markdown 附件）。格式如下

**Next sprint: [Cycle 显示名] ([日期范围])**
- **[Focus area].** [What I’ll do next and the expected outcome or next milestone.] [ENG-123](Linear URL)
