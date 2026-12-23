# Daily Capture Guide & Before/After Remediation

Reference for keeping weekly reporting effortless during day-to-day UI/UX work, plus fallback procedures when Before/After samples diverge.

---

## 1. Daily UI/UX Habits for Effortless Weekly Reporting

Keep everything in the existing single source of truth (`~/agent-docs/a2b2/designs/<slug>/` + `<repo>/.scratch/<slug>/spec.md`). No duplicate "report inbox" is needed.

### Habit A: Lock the Before Anchor Before Touching Code
Use [Ben’s PR capture guide](/Users/ben/.skills-manager/skills/ben-a2b2-submit-pr/references/screenshots.md) for native-resolution PNGs and markups. Keep clean, separate files under `~/agent-docs/a2b2/designs/<slug>/` or reuse their recorded durable location. Save the baseline before editing. At acceptance, check it still represents the actual PR base.

- Pair `before/mobile-light-collapsed.png` with `after/mobile-light-collapsed.png`. Capture expanded separately if it adds evidence. Use the same anchor, crop scale and framing. Keep the natural layout change. When the design relies on motion, transitions, interaction hierarchy, streaming rendering or gesture/scroll behavior that stills cannot convey, lock a matching silent H.264 MP4 baseline (`before/*.mp4`) and representative poster (`*-poster.png`) with ~0.6–0.8 s start hold and ~1.0–1.2 s end hold so loop boundaries stay clear.
- Record the revision, sanitized route, role, fixture, locale, viewport, DPR, zoom, default text size, theme, scroll anchor, steps, state and crop in the existing capture notes or `before/meta.txt`. Keep sensitive data out of the assets.
- Use a clean detail crop for the report. Only mark a local target on a separate context copy when it would otherwise be hard to find. Never carry a full red perimeter into the report. For legacy images, find the clean original first. Trim external markup only when it lies entirely outside the UI and both views stay aligned. Otherwise recapture or omit the compromised evidence. Preserve real product borders and warning states.

### Habit B: Capture the "Why" at the Moment of Decision (`decision-log.md`)
Long Orca chats preserve *what* you chose, but rarely state the *business or UX rationale* explicitly unless spoken aloud. When selecting a direction or approving a final version:
- Add one sentence in chat explaining **why** (e.g., "Variant A keeps the label scannable as a distinct badge next to stars; moving View result below the models prevents users from jumping before reading confidence").
- Have the Bot append a 3–5 line block to `~/agent-docs/a2b2/designs/<slug>/decision-log.md`:
  ```markdown
  ## v4 Approval (YYYY-MM-DD)
  - Problem / business value: ...
  - Alternatives explored & rejected: v1 B/C (why rejected), v2 M1/M3 (why rejected), v3 BorderBeam (why rejected), v4 Variant B (why rejected)
  - Why final won: ...
  - System leverage (if any): ...
  ```

### Habit C: Keep Design Versions Non-Destructive
Always increment `v1/`, `v2/`, `v3/` instead of overwriting. Preserve `design-notes.md` and `shots/` per version so the weekly skill can pull side-by-side evolution visuals automatically.

### Habit D: Keep Tier 2 evidence reusable
For quick fixes (Tier 2), no prototype or decision log is needed. Keep clean originals for the inline comparison even if the PR also needs a locator image.

---

## 2. Proposed Minimal Patches for Ben's Local Orca Bot Rules (Require Ben's Approval Before Applying)

Target files (local only, never committed):
- `~/.config/a2b2/orca-ux-design.md`
- `~/.config/a2b2/orca-ux-coordinator/design.md`

### Suggested Patch 1 (add to `orca-ux-design.md`, item 2):
> 存量界面动工前，在 `~/agent-docs/a2b2/designs/<slug>/before/` 保存改前基准截图与 `meta.txt`（记录 SIT 路由、视口、主题与展开态），供实现验收复用同场景拍 After 图。

### Suggested Patch 2 (add to `orca-ux-coordinator/design.md`, under 选方向与批准实现):
> 每次 Ben 选定方向、否决备选或批准定稿时，在 `~/agent-docs/a2b2/designs/<slug>/decision-log.md` 追加 3–5 行决策摘要（痛点/业务价值、放弃的方向与原因、最终定稿理由与系统沉淀），供周报直接复用；若 Ben 未说明原因，简洁记录已确认事实并在周报阶段补问。

### Suggested Patch 3 (add to `orca-ux-coordinator/acceptance.md` or acceptance handoff brief):
> 拍摄交付 After 截图时，优先打开 `designs/<slug>/before/meta.txt` 记录的同一 SIT 路由、视口与状态，保证 Before/After 同样本可比。

---

## 3. Three-Level Remediation for Mismatched Before/After Samples

When a Tier 1 item already merged with mismatched Before/After screenshots:

### Level 1 (Preferred — Exact Same-Sample Recapture via `baseSha`)
1. Identify the PR's `baseSha` (from `get_diff`) and the target SIT URL used for the After screenshot.
2. Create a temporary read-only worktree at `baseSha` (outside the primary checkout, e.g., `/tmp/a2b2/before-capture-<slug>`):
   ```bash
   git worktree add --detach /tmp/a2b2/before-capture-<slug> <baseSha>
   ```
3. Start Portal locally in read-only mode pointing at SIT backend (follow local preview port rules; never mutate live data).
4. Open the exact same SIT URL at the matching viewport/theme/state and capture `before-*.png` (or `before-*.mp4` + `*-poster.png` for motion/interaction changes) into the report's `assets/` (and optionally `designs/<slug>/before/`).
5. Stop the temporary listener and remove the temporary worktree cleanly:
   ```bash
   git worktree remove --force /tmp/a2b2/before-capture-<slug>
   ```

### Level 2 (Lightweight — Prototype Baseline Mock)
If the change is pure UI presentation and `designs/<slug>/v1/` includes a `baseline` variant on the same mock dataset, capture the baseline and final states from the same dataset and label the caption `Same-data baseline prototype comparison`.

### Level 3 (Transparent Fallback)
If exact recapture is unavailable, show a standalone result when differences in theme, state, framing or sample would obscure the change. Only compare different samples when the claimed change remains demonstrable. Identify the limitation explicitly, for example:
> *Note: Before and After use different SIT conversations; shown to illustrate visual hierarchy and layout improvements.*
