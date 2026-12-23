---
name: ben-a2b2-weekly-design-report
description: Prepare next sprint plans for Ashok, design email covers, publish to Cloudflare Pages, and create or update approved weekly report drafts in Gmail. Generate Ben's weekly Tuesday design report covering SIT UI/UX changes and non-PR deliverables from Linear ENG-1133 for leadership (Chinese review gates, bilingual EN/ZH self-contained HTML with collapsible left two-level anchor navigation) from Linear diffs, git origin/sit, ~/agent-docs/a2b2/designs/, .scratch specs, and Orca session transcripts. Use when Ben asks to prepare the weekly design report, review a week's SIT UX deliverables, or test/build a design report entry from a Linear review or issue URL.
---

# Weekly Design Report (Personal Workflow)

Turn selected UI/UX changes merged into the SIT branch and independent design deliverables (or a single Linear review/issue) into an executive-ready **bilingual (EN / ZH) self-contained HTML** report, using **Chinese review gates** so Ben confirms scope, narrative, and design rationale before rendering.

For scope selection and refresh use the [shared reporting rules](/Users/ben/.skills-manager/skills/ben-a2b2-daily-report/references/outcomes.md). Read history, resolve contributions and delivery evidence, then run the weekly proposal before Gate 1 confirmation. Ben approves the recommended set and any exceptions in one response. Apply full deferral (方案 B) to every output including plans, counts, covers and summaries. Never change delivery timing or Linear status to schedule reporting.

Keep all outputs strictly outside the Git repository under `~/agent-docs/a2b2/weekly-design-reports/<report-id>/`. Read [daily-capture-guide.md](references/daily-capture-guide.md) when advising on daily habits, applying Bot rule patches, or remediating missing Before screenshots. Read [html-spec.md](references/html-spec.md) and [report-template-patterns.md](references/report-template-patterns.md) right before Step 3 (HTML generation).

## Sprint routing

For Next sprint alone, follow [Ashok planning](references/next-sprint.md) only and stop. For a full report follow the review gates, then run that planning subtask and [cover, publication and draft workflow](references/delivery.md). Resolve the Linear sprint before scope discovery. Apply the same rules to incremental builds. Use the approved four-card cover, one SVG illustration per Tier 1 feature and one shared multi-card illustration for Tier 2.

## Gmail delivery · Test 7

Use the [Test 7 layout](references/delivery.md) for both new and updated drafts. Preserve the four-card linked CID cover, fallback visual report link, and **separate English Markdown attachment** (`design-weekly-report-sprint-<N>.md`, built from local `report.md`)—do **not** attach `report.html`. Email subject omits `A2B2` and appends `& sprint plan` (`Design Weekly Report · sprint <N> & sprint plan`). Use **Read report** on the cover and in both email formats. Follow the highlights with one sentence inviting readers to explore the remaining updates, giving their count and concrete examples. Politely invite Ashok to read the attached Markdown file and mention that it contains both the weekly design report and the next sprint plan. Leave plan details and tier labels out of the email.

For a draft-only request, start from the approved report folder and follow [Gmail delivery](references/apps-script.md). Wait for Ben’s approval for publication and the requested draft operation. Preview and publication alone never authorize a Gmail write. Check drafts and sent mail first.

- **Update an existing draft** using the [Gmail API by draft ID](references/apps-script.md#update-an-existing-draft). Preserve manual edits, recipients and the original draft. Never create a replacement or redeploy Apps Script for an update.
- **Create a new draft** only when requested and no match exists. Use `deliver.py --verify URL --draft` once. Apps Script performs read-only preflight. The Gmail API writes raw MIME for both creation and updates.
- Use `scripts/gmail_draft.py` for writes. A structured connector write can drop the PNG on Gmail web autosave. Match the inline PNG’s `X-Attachment-Id`, `Content-ID` and HTML CID. [Verify the saved draft](references/apps-script.md#verify-the-saved-draft) in full and raw formats, including after a Gmail web save. Use `--test-number N` only for explicit self-tests. Never send mail.

## Incremental Update Mode (Continuing From an Existing Report)

For an incremental update, use the base Ben names. Otherwise prefer the latest approved layout for the requested sprint. For Sprint 20 use `2026-12-18-bento` over `2026-12-18-full` unless a later revision has been approved.
1. Read the prior report's `report-manifest.json` and `build_report.py` under `~/agent-docs/a2b2/weekly-design-reports/<prior-report-id>/`.
2. On a scope refresh recheck independent design deliveries in Linear and code changes against refreshed `origin/sit`. Update the manifest's branch evidence, counts, `sitRefVerified` and `sitCheckedAt`. The legacy `live_sit` value means merged into the SIT branch only.
3. Rerun the full rolling [Gate 1 scan](references/gate-1.md) including all ENG-1133 sub-issues, handoffs, prior confirmed scope and overdue deferrals. Never narrow discovery to PRs merged since `generatedAt`. Reuse existing decisions.
4. Run **Gate 1 & Gate 2 incrementally**—show the refreshed status table for existing items plus drafts/hypotheses **only for newly added or changed items** (do not re-ask already confirmed decisions).
5. Keep the prior directory intact. A visual rebuild preserves the discovery cutoff. Advance it only after a completed scope scan. Copy/reuse verified `assets/`, `webp/`, `media/` (when present), `artwork/`, and prose from the prior `build_report.py` into the new `<YYYY-MM-DD>/` directory, merge new items, emit updated `report-manifest.json`, `report.html`, and English `report.md` (via `deliver.py`), and verify in browser.

## Step 1: Discover Scope & Propose Tiering (Gate 1 — Chinese)

*Skip Gate 1 only for a standalone single-item write-up. Never change status in that mode. ENG-1133 is an index for Gate 1, never a report item.*

1. Follow [Gate 1 scope and history](references/gate-1.md) and run `scripts/gate1.py`. Use the Wednesday–Tuesday ENG cycle for the report title, and the rolling 14 days through scan time in Asia/Singapore for discovery. For code changes across all platforms including native Mobile use the first inclusion in `origin/sit` (已合入 SIT 分支 / Merged into the SIT branch). Do not infer deployment or availability.
   - **Also query Linear directly** for every [ENG-1133](https://linear.app/a2b2/issue/ENG-1133) sub-issue and missed independent design work. Follow the [non-PR rules](references/gate-1.md#非-pr-设计交付) for completion timestamps, defaults and history. Show a separate Chinese checklist with verified status and proposed inclusion. The Git scanner alone cannot discover these items.
2. Join promotion history with Ben's design and implementation evidence, including handoffs. List weak attribution separately with evidence. Deduplicate by delivered change against the latest Ben-confirmed final for each earlier sprint. Keep due deferrals until Ben selects or explicitly excludes them, regardless of age. Preserve current-sprint choices.
3. Auto-classify each deliverable:
   - **Tier 1 (Spotlight Iteration)** if any signal holds: `~/agent-docs/a2b2/designs/<slug>/` exists with prototypes/notes; new screen/flow or core card redesign; multi-round Orca design deliberation; or consolidated user feedback tickets.
   - **Tier 2 (Quick Fixes & Polish)** for isolated bug fixes, spacing/alignment tweaks, copy cleanups, or single-point fixes.
   - **Independent design** uses the same tiers. Spotlight substantial creative direction or multi-round iterations. Group smaller pieces in Tier 2 by theme. Check final assets and credit, skip PR, SIT and mandatory Before/After checks.
4. Check Before/After readiness for every Tier 1 code item (whether a same-sample `before/` screenshot exists or only mismatched ticket screenshots exist).
5. Present the [Chinese Gate 1 review](references/gate-1.md#中文确认单) including pending changes and attribution questions. Whenever a Tier 1 code redesign lacks a same-sample Before screenshot and would benefit from a controlled comparison, explicitly offer to recapture it on demand using the PR's `baseSha` in a temporary read-only worktree (Level 1 in [daily-capture-guide.md](references/daily-capture-guide.md)). **Stop and wait for Ben to confirm scope, tier overrides, and whether to run `baseSha` Before recapture before digging into transcripts.**

**Completion criterion**: Ben confirms selection, tiers, deferrals, exclusions and the Before-image strategy. Record these choices separately from final approval in the private Gate 1 record. Run the shared refresh after saving. Selection never changes Linear. Only carry forward the approved items and their actual delivery dates.

## Step 2: Mine Evidence & Draft Narrative (Gate 2 — Chinese)

For independent design work in either tier, use Linear history, relevant comments, final files or links and available design records. Show the work and its audience, with alternatives only where supported. For a video deliverable use an approved clip or poster. Flag missing finals and never present drafts as final. Keep delivery separate from publication, deployment and SIT counts. Use `design_delivered` with `prs: []` and per-ticket delivery times in the [manifest](references/report-template-patterns.md). Count grouped items once in the overview and show product and independent design subtotals when both occur.

For every confirmed **Tier 1 code** item, assemble the four-layer Design Evidence Bundle:
1. **Linear layer**: `get_diff` (PR summary, screenshots, follow-up PRs) + `get_issue` on all linked Linear tickets (original SIT feedback, reporter, raw screenshots).
2. **Design asset layer**: Read `~/agent-docs/a2b2/designs/<slug>/decision-log.md` (if present) and all `v*/design-notes.md`; inventory `before/` and `v*/shots/` screenshots.
3. **Spec layer**: Read `<repo>/.scratch/<slug>/spec.md` for approved version, Ben's approval quote, and finalized behavior.
4. **Orca conversation layer**: Run `orca search "<ISSUE-KEY or slug>" --limit 20 --json`. Inspect returned `source.filePath` JSONL logs (`A2B2 UX 总控` and `A2B2 UX 设计` chats) to extract Ben's actual feedback, rejected directions, cross-variant merges, and late implementation refinements. Never fabricate reasoning absent from evidence.

Prefer matching clean PNG originals—and silent H.264 MP4 clips only when motion or interaction hierarchy requires video—from the PR handoff or design folder. Follow the [capture guide](references/daily-capture-guide.md#habit-a-lock-the-before-anchor-before-touching-code) for both tiers. Check actual revision, sample, theme, state, scale and crop before pairing. Download or copy selected screenshots and video masters immediately into `~/agent-docs/a2b2/weekly-design-reports/<report-id>/assets/` (Linear signed asset URLs expire quickly; download right after `get_diff` / `get_issue`).

Apply the same evidence standard to the review, both report languages and email copy:
- **Delivery facts**: For code, describe the branch evidence at the cutoff. Distinguish changes merged into the SIT branch from pending changes or patches.
- **Value**: Name the beneficiary and the action the design enables. End users may compare model verdicts, or an internal team may reuse one component definition across screens. Either can be the primary value. Include both only when supported. Describe intended benefits as goals.
- **Observed impact**: Claim faster delivery, higher trust or similar gains only to the extent supported by measurements or attributed feedback. Give the comparison and scope for metrics. File and component counts show scope alone. Ben's confirmation of design intent does not establish impact.

**Avoid repeated evidence in both tiers.** Before Gate 2 and again on incremental builds, ask what the reader learns from each additional screenshot, comparison or sequence. When platforms, themes or contexts tell the same story, show the clearest complete example once and mention verified shared coverage briefly. Retain a second view only for a distinct change, decision, constraint or requested coverage. Apply [the visual selection test](references/report-template-patterns.md#visual-selection-test) to carried-over material as well. Preserve original assets.

Draft the **Chinese Gate 2 Review Package** and present it to Ben:
- **Executive Summary**: In 2–3 bullets, lead with the most important concrete change(s), who benefits and which spotlight shows the evidence. Retain spotlight and polish counts and distinguish SIT status.
- **Tier 1 Drafts** (flex depth to actual effort):
  - Select evidence for the question it answers. Use same-state comparisons for changes, annotated crops for subtle details, ordered captures for simple flows, short looping MP4 clips (`video_figure()` / `video_comparison()`) **only when motion or interaction hierarchy cannot be shown clearly in stills** (motion/transitions, resolving issues through interaction hierarchy, streaming render, gestures/scroll), diagrams for dependencies and galleries for breadth. Include the needed sources in the existing image/media review.
  - For **substantial design iterations**, follow *用户或内部团队价值 → 成果证据与选图 → 关键决策 → 方案演进与取舍 (v1 → vN) → 长期复用价值（如适用）*. Draft a short headline stating the key judgment and 1–2 sentences explaining the choice and its trade-off. Keep the reasoning tied to the evidence. Route uncertain reasons to the hypotheses below. Keep the full iteration history.
  - For **smaller, self-evident Tier 1 items**, keep it tight: *Before vs. After* + *方案方向简述* (add Design Thinking only when non-obvious).
- **Tier 2 Grouped Draft**: Group by experience theme (*Research & Ask*, *Home & Chat*, *Mobile & PWA*, *Visual Polish*, etc.) with one-line user or internal team benefits, platform tags, Linear IDs for review only, and inline Before/After or After screenshots placed directly under each qualifying item (no separate Appendix).
- **System / Architecture Tier 1 Items** *(when Before/After alone cannot express scope, e.g., design token rebuild or component library overhaul)*: Use visual architecture diagrams (e.g., `Component Style → Semantic Design Token → CSS Token`) explaining why and what engineering/product leverage it delivers, plus a visual showcase of the full component library breadth.
- **Unverified Decision Hypotheses (待确认的设计决策猜想)**: Whenever a choice in the Orca history lacks an explicit "why" or a clear link to business strategy (e.g., why Ben chose Variant A over Variant B, or the strategic goal behind an adjustment), list each open point with a concrete **proposed explanation** so Ben can reply "yes" or edit directly.

**Stop and wait for Ben's confirmation and edits before generating HTML.**

**Completion criterion**: Every Tier 1 narrative, image selection, Tier 2 grouping, and decision hypothesis is confirmed or revised by Ben; all chosen assets are saved locally under the report's `assets/` folder.

## Step 3: Build Executive Self-Contained HTML (Bilingual EN / ZH)

Read [html-spec.md](references/html-spec.md) and [report-template-patterns.md](references/report-template-patterns.md) before writing HTML.

Use the approved **SVG Bento and numbered chapter headers** for new and incremental reports. Copy [overview.py](templates/overview.py), [overview.css](templates/overview.css), and [report-interactions.js](templates/report-interactions.js) into the report folder. Follow the integration notes in template §3 and §4 (including Bento/chapter SVG micro-interactions, gallery Lightbox with in-place Before/After toggle, metric count-up, and interactive 3-layer token architecture—without `prefers-reduced-motion` disable guards).

- Apply [the approved entrance motion and reusable Python helpers](references/report-template-patterns.md#entrance-motion) to new and carried-over sections. Refresh all three templates together, retaining local image sizing rules. Use independent Tier 1 wipes (60% viewport line, no delay, 500 ms hold), ordinary stagger for Tier 2 and screenshot groups (80% line), layered chapter and Bento entrances, and bilingual `ink()` keywords. Use `design_option()` to show documented reasons under the alternatives after their fade-in.
- Open with the change and who benefits. The two lead tiles point to the strongest evidence. Match the English email cover and summary to that story.
- Carry the approved Gate 2 order into both languages. Start each Tier 1 chapter with a prominent two-digit number, a full-width color drawn from its illustration, a concrete title and one or two sentences of value. Follow with result evidence, the decision and why, real alternatives in order and applicable longer-term reuse. Omit unsupported layers.
- Keep Linear and PR references machine-readable only in report HTML. Show only pending SIT or pending patch tags after titles. No eyebrow, release badge for shipped work or visible ticket line.
- Use [Key decision · Option A](references/report-template-patterns.md#key-decision) after the relevant evidence and before alternatives. Call `decision(item, bi(...), bi(...))` from the template. Use the warm-gold panel with a judgment headline and its concrete rationale in both languages. Replace old left-rule decision paragraphs on incremental builds. Skip the panel when there is no distinct, confirmed judgment.
- Give green screenshot frames a single meaning. Only the explicitly selected direction in a set of alternatives gets a 3px green border, elevated shadow and bilingual checked decision label. Allow at most one per mutually exclusive set. For Before/After use the dedicated `comparison()` module in both tiers, with a gray Before bar, navy After bar, gold arrow and a short visible change on each side. See template §3C. Apply these rules to carried-over figures too.
- Check the desktop and phone first screen, every number against the Bento and navigation, header contrast, both languages, and the embedded manifest against the saved JSON.

1. Produce **both Simplified Chinese (default) and English** versions inside the same standalone HTML, controlled by a top-right `中文 / EN` language switcher (default `zh`, supports `?lang=en|zh` and instant zero-reload switching across all prose, navigation labels, captions, and lightbox descriptions):
   - Lead with the approved user or internal team value. Preserve the evidence, availability and degree of certainty in both languages.
   - Keep exact product/UI terms intact across both languages (e.g., `Adopt`, `Directional`, `Limited`, `Do not adopt`, `View result`, `Show what was checked`, `Final Read`).
   - Translate technical craft (semantic tokens, component reuse, contrast compliance) into **visual SVG diagrams & swatches** plus direct plain analogies—write the analogy prose naturally without meta-labels like "管理层直觉类比".
2. Render the main canvas as one continuous narrative covering every feature in sequence, paired with a **collapsible left sidebar anchor navigation** (level 1: Weekly Overview, each Spotlight Feature, Quick Fixes & Polish; level 2: only the subsections each feature actually contains) with animated smooth scroll and active ScrollSpy highlighting.
3. Draw a compact bilingual SVG for each Tier 1 feature and a single responsive composition of selected fixes for all of Tier 2. Use the same artwork for four English email-cover tiles. Follow the SVG card section in [report-template-patterns.md](references/report-template-patterns.md).
4. Follow [screenshot packaging and density checks](references/html-spec.md#6-self-contained-packaging-webp-compression) for all new and carried-over figures, and [video clip packaging](references/html-spec.md#7-short-video-clips-for-motion--interaction-evidence) when a story includes motion clips. Keep clean PNGs and raw video masters in `assets/`, size WebP images for the actual layout and embed them in `report.html`, and emit transcoded H.264 MP4 clips in `media/` (or inline only when total video payload is ≤ 1.5 MB and `report.html` stays ≤ 8 MB). Preserve `build_report.py` and `report-manifest.json` for future reports.
5. Verify the rendered `report.html` in a real browser across **ZH default**, **EN switched**, and **collapsed sidebar** states (light readability, zero broken images, same-state Before/After comparisons for both collapsed and expanded states when applicable, fully expanded iteration timeline with screenshots covering both default and expanded-state trade-offs, working left anchor navigation & collapse toggle, clean Tier 2 inline screenshots) and inspect screenshots of the final HTML.
6. Run `deliver.py` to generate the local email preview (`email-cover.png`, `email-draft.html`, `email-draft.eml`) and the AI-friendly English Markdown attachment (`report.md`, attached as `design-weekly-report-sprint-<N>.md`), which lists all Tier 1 and Tier 2 items with English descriptions, Linear ticket IDs & links, GitHub PR IDs & links where applicable, and the confirmed Next Sprint plan.
7. Report the clickable local link to `report.html` and `report.md`, local & LAN preview URLs when served, file size, image count, and any transparent caveats.

Run the shared `check` on the complete local preview and reconcile all rendered content with Gate 1 before final approval, publication or draft creation. Resolve any mismatches in the local report first.

**Completion criterion**: `report.html` renders cleanly offline with all images embedded, `report.md` contains all English Tier 1/2 deliverables (with Linear links and applicable GitHub PR links) and the Next Sprint plan, all interactive toggles are verified, and Ben receives the direct file links.

After Ben confirms the final edition, register that exact report directory in the [private Gate 1 record](references/gate-1.md#选题记录). Only the latest confirmed edition per sprint counts. Preview and test builds never count. Rebuild the private reporting index with the shared refresh command and verify the confirmed manifest and counts.
