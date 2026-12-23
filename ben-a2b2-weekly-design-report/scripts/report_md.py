"""Generate the English Markdown attachment from report.html, report-manifest.json, and delivery.json."""
from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import re

DEFAULT_GITHUB_REPO = "Equoragroup/a2b2"
DEFAULT_LINEAR_BASE = "https://linear.app/a2b2/issue"

STATUS_LABELS = {
    "design_delivered": "Design delivered",
    "live_sit": "Merged into the SIT branch",
    "pending_sit": "Pending merge into the SIT branch",
    "live_sit_with_pending_patch": "Merged into the SIT branch (patch pending)",
}


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class _ReportHTMLParser(HTMLParser):
    """Extract English titles, descriptions, decisions, and Tier 2 groups from report.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.t1: dict[str, dict[str, str]] = {}
        self.t2: dict[str, dict[str, str]] = {}
        self.t2_groups: dict[str, str] = {}
        self._stack: list[tuple[str, dict[str, str]]] = []
        self._article_id: str | None = None
        self._t2_group_id: str | None = None
        self._t2_item_id: str | None = None
        self._en_depth = 0
        self._pending_depth = 0
        self._strong_depth = 0
        self._capture: str | None = None
        self._buf: list[str] = []
        self._t2_title_buf: list[str] = []
        self._t2_desc_buf: list[str] = []
        self._t2_pill_buf: list[str] = []

    def _classes(self, attrs: dict[str, str]) -> set[str]:
        return set(attrs.get("class", "").split())

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        attrs = {k: (v or "") for k, v in attrs_list}
        classes = self._classes(attrs)
        self._stack.append((tag, attrs))

        if "t-en" in classes:
            self._en_depth += 1
        if "pending" in classes:
            self._pending_depth += 1
        if tag == "strong":
            self._strong_depth += 1

        if tag == "article" and "feature-article" in classes and attrs.get("id"):
            self._article_id = attrs["id"]
            self.t1.setdefault(self._article_id, {})
        elif tag == "div" and "t2-group" in classes and attrs.get("id"):
            self._t2_group_id = attrs["id"]
        elif tag == "div" and "t2-group-title" in classes and self._t2_group_id:
            self._capture = "t2_group_title"
            self._buf = []
        elif tag == "li" and "t2-item" in classes and attrs.get("id"):
            self._t2_item_id = attrs["id"]
            self.t2.setdefault(self._t2_item_id, {"group_id": self._t2_group_id or ""})
        elif tag == "h1" and "feat-title" in classes and self._article_id:
            self._capture = "t1_title"
            self._buf = []
        elif tag == "div" and "value-bar" in classes and self._article_id:
            self._capture = "t1_desc"
            self._buf = []
        elif tag == "section" and "decision" in classes and self._article_id:
            self._capture = "t1_decision_scope"
        elif tag == "h3" and self._capture == "t1_decision_scope":
            self._capture = "t1_decision_title"
            self._buf = []
        elif tag == "p" and self._capture == "t1_decision_scope":
            self._capture = "t1_decision_body"
            self._buf = []
        elif tag == "div" and "t2-main" in classes and self._t2_item_id:
            self._capture = "t2_main"
            self._t2_title_buf = []
            self._t2_desc_buf = []
        elif tag == "span" and "t2-pill" in classes and self._t2_item_id:
            self._capture = "t2_pill"
            self._t2_pill_buf = []
        elif tag == "video":
            if self._t2_item_id:
                self.t2.setdefault(self._t2_item_id, {})["has_video"] = "1"
            elif self._article_id:
                self.t1.setdefault(self._article_id, {})["has_video"] = "1"

    def handle_data(self, data: str) -> None:
        if self._pending_depth > 0:
            return
        if self._capture == "t2_pill":
            self._t2_pill_buf.append(data)
            return
        if self._en_depth <= 0:
            return
        if self._capture in ("t1_title", "t1_desc", "t1_decision_title", "t1_decision_body", "t2_group_title"):
            self._buf.append(data)
        elif self._capture == "t2_main":
            if self._strong_depth > 0:
                self._t2_title_buf.append(data)
            else:
                self._t2_desc_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if not self._stack:
            return
        popped_tag, attrs = self._stack.pop()
        classes = self._classes(attrs)

        if popped_tag == "h1" and self._capture == "t1_title" and self._article_id:
            self.t1[self._article_id]["title"] = _clean("".join(self._buf))
            self._capture = None
        elif popped_tag == "div" and self._capture == "t1_desc" and self._article_id:
            self.t1[self._article_id]["desc"] = _clean("".join(self._buf))
            self._capture = None
        elif popped_tag == "h3" and self._capture == "t1_decision_title" and self._article_id:
            self.t1[self._article_id]["decision_title"] = _clean("".join(self._buf))
            self._capture = "t1_decision_scope"
        elif popped_tag == "p" and self._capture == "t1_decision_body" and self._article_id:
            self.t1[self._article_id]["decision_body"] = _clean("".join(self._buf))
            self._capture = "t1_decision_scope"
        elif popped_tag == "section" and "decision" in classes and self._capture == "t1_decision_scope":
            self._capture = None
        elif popped_tag == "div" and self._capture == "t2_group_title" and self._t2_group_id:
            self.t2_groups[self._t2_group_id] = _clean("".join(self._buf))
            self._capture = None
        elif popped_tag == "div" and self._capture == "t2_main" and self._t2_item_id:
            self.t2[self._t2_item_id]["title"] = _clean("".join(self._t2_title_buf))
            self.t2[self._t2_item_id]["desc"] = _clean("".join(self._t2_desc_buf))
            self._capture = None
        elif popped_tag == "span" and self._capture == "t2_pill" and self._t2_item_id:
            self.t2[self._t2_item_id]["platform"] = _clean("".join(self._t2_pill_buf))
            self._capture = None
        elif popped_tag == "article" and "feature-article" in classes:
            self._article_id = None
            self._capture = None
        elif popped_tag == "li" and "t2-item" in classes:
            self._t2_item_id = None
        elif popped_tag == "div" and "t2-group" in classes:
            self._t2_group_id = None

        if "t-en" in classes:
            self._en_depth = max(0, self._en_depth - 1)
        if "pending" in classes:
            self._pending_depth = max(0, self._pending_depth - 1)
        if popped_tag == "strong":
            self._strong_depth = max(0, self._strong_depth - 1)


def _format_linear_links(item: dict, linear_base: str) -> str:
    urls = item.get("linearUrls") or {}
    tickets = item.get("linear") or []
    if not tickets:
        return "None"
    parts = []
    for ticket in tickets:
        href = urls.get(ticket) or f"{linear_base.rstrip('/')}/{ticket}"
        parts.append(f"[{ticket}]({href})")
    return ", ".join(parts)


def _format_pr_links(item: dict, github_repo: str) -> str:
    urls = item.get("prUrls") or {}
    prs = item.get("prs") or []
    if not prs:
        return "None"
    parts = []
    for pr in prs:
        key = str(pr).lstrip("#")
        href = urls.get(key) or urls.get(f"#{key}") or f"https://github.com/{github_repo}/pull/{key}"
        parts.append(f"[#{key}]({href})")
    return ", ".join(parts)


def build_markdown(
    *,
    report_html: str,
    manifest: dict,
    cfg: dict,
    sprint_number: str,
    dates: str,
    report_url: str | None = None,
) -> str:
    """Build a concise English Markdown summary for AI scanning and leadership review."""
    parser = _ReportHTMLParser()
    parser.feed(report_html)

    github_repo = cfg.get("githubRepo") or manifest.get("githubRepo") or DEFAULT_GITHUB_REPO
    linear_base = cfg.get("linearBaseUrl") or manifest.get("linearBaseUrl") or DEFAULT_LINEAR_BASE

    items = manifest["items"]
    tier1 = [x for x in items if x["tier"] == 1]
    tier2 = [x for x in items if x["tier"] == 2]

    lines: list[str] = [
        f"# Design Weekly Report · Sprint {sprint_number} & Sprint Plan",
        "",
        f"- **Sprint**: Sprint {sprint_number} ({dates})",
        f"- **Deliverables**: {len(tier1)} Tier 1 spotlight{'s' if len(tier1) != 1 else ''}, "
        f"{len(tier2)} Tier 2 refinement{'s' if len(tier2) != 1 else ''}",
    ]
    design_count = sum(item.get("status") == "design_delivered" for item in tier1 + tier2)
    if design_count:
        product_count = len(tier1) + len(tier2) - design_count
        lines.append(f"- **Breakdown**: Product & UX updates ({product_count}), independent design deliverables ({design_count})")
    if report_url and report_url.startswith("https:"):
        lines.append(f"- **Full visual report**: {report_url}")
    if manifest.get("sitCheckedAt"):
        sit_ref = manifest.get("sitRefVerified", "")
        ref_note = f" (`origin/sit` @ `{sit_ref}`)" if sit_ref else ""
        lines.append(f"- **SIT branch check**: {manifest['sitCheckedAt']}{ref_note}")

    lines += [
        "",
        "## Executive Summary",
        "",
        cfg["summary"].strip(),
        "",
        f"## Tier 1: Spotlight Iterations ({len(tier1)})",
        "",
    ]

    for idx, item in enumerate(tier1, 1):
        parsed = parser.t1.get(item["id"], {})
        en_title = item.get("titleEn") or parsed.get("title") or item.get("title") or item["id"]
        en_desc = item.get("descriptionEn") or parsed.get("desc") or ""
        if not en_desc:
            raise ValueError(f"Missing English description for Tier 1 item: {item['id']}")
        status = STATUS_LABELS.get(item.get("status", ""), item.get("status", "Unknown"))
        lines.append(f"### {idx:02d}. {en_title}")
        lines.append(f"- **Status**: {status}")
        lines.append(f"- **Description**: {en_desc}")
        dec_title = item.get("decisionTitleEn") or parsed.get("decision_title")
        dec_body = item.get("decisionBodyEn") or parsed.get("decision_body")
        if dec_title and dec_body:
            lines.append(f"- **Key Decision**: {dec_title} — {dec_body}")
        elif dec_title:
            lines.append(f"- **Key Decision**: {dec_title}")
        if item.get("hasVideo") or parsed.get("has_video"):
            anchor = f"{report_url.rstrip('/')}/#{item['id']}" if (report_url and report_url.startswith("https:")) else ""
            demo = f"[Watch in visual report]({anchor})" if anchor else "Included in the visual report"
            lines.append(f"- **Video demo**: {demo}")
        lines.append(f"- **Linear**: {_format_linear_links(item, linear_base)}")
        if item.get("status") != "design_delivered":
            lines.append(f"- **GitHub PR**: {_format_pr_links(item, github_repo)}")
        lines.append("")

    lines += [f"## Tier 2: Quick Fixes & Polish ({len(tier2)})", ""]

    group_order: list[str] = []
    grouped: dict[str, list[dict]] = {}
    for item in tier2:
        parsed = parser.t2.get(item["id"], {})
        group_id = parsed.get("group_id") or f"t2-{item.get('group', 'other')}"
        group_name = item.get("groupEn") or parser.t2_groups.get(group_id) or item.get("group", "Other").title()
        if group_name not in grouped:
            group_order.append(group_name)
            grouped[group_name] = []
        grouped[group_name].append(item)

    for group_name in group_order:
        lines.append(f"### {group_name}")
        for item in grouped[group_name]:
            parsed = parser.t2.get(item["id"], {})
            en_title = item.get("titleEn") or parsed.get("title") or item.get("title") or item["id"]
            en_desc = item.get("descriptionEn") or parsed.get("desc") or ""
            if not en_desc:
                raise ValueError(f"Missing English description for Tier 2 item: {item['id']}")
            platform = item.get("platform") or parsed.get("platform") or ""
            status = STATUS_LABELS.get(item.get("status", ""), item.get("status", "Unknown"))
            meta_parts = [p for p in (platform, status) if p]
            meta = f" ({', '.join(meta_parts)})" if meta_parts else ""
            lines.append(f"- **{en_title}**{meta}: {en_desc}")
            if item.get("hasVideo") or parsed.get("has_video"):
                anchor = f"{report_url.rstrip('/')}/#{item['id']}" if (report_url and report_url.startswith("https:")) else ""
                demo = f"[Watch in visual report]({anchor})" if anchor else "Included in the visual report"
                lines.append(f"  - Video demo: {demo}")
            links = f"  - Linear: {_format_linear_links(item, linear_base)}"
            if item.get("status") != "design_delivered":
                links += f" | GitHub PR: {_format_pr_links(item, github_repo)}"
            lines.append(links)
        lines.append("")

    next_label = cfg.get("next", "Next Sprint")
    next_dates = cfg.get("nextDates", "")
    header_dates = f" ({next_dates})" if next_dates else ""
    lines += [f"## Next Sprint Plan (For Ashok): {next_label}{header_dates}", ""]
    plan = cfg.get("plan") or [
        {"focus": "Pending review", "action": "Awaiting Ben's confirmation.", "links": {}}
    ]
    for plan_item in plan:
        focus = plan_item["focus"].rstrip(".")
        action = plan_item["action"].strip()
        links = plan_item.get("links") or {}
        link_str = " ".join(f"[{k}]({v})" for k, v in links.items())
        suffix = f" {link_str}" if link_str else ""
        lines.append(f"- **{focus}.** {action}{suffix}")
    lines.append("")

    content = "\n".join(lines)
    if re.search(r"[\u4e00-\u9fff]", content):
        raise ValueError("Generated report.md contains non-English CJK characters; ensure all Tier 1/2 and plan text is in English.")
    return content


def write_markdown(
    report_dir: Path,
    *,
    report_html: str,
    manifest: dict,
    cfg: dict,
    sprint_number: str,
    dates: str,
    report_url: str | None = None,
) -> tuple[Path, str, bytes]:
    content = build_markdown(
        report_html=report_html,
        manifest=manifest,
        cfg=cfg,
        sprint_number=sprint_number,
        dates=dates,
        report_url=report_url,
    )
    out_path = report_dir / "report.md"
    raw = content.encode("utf-8")
    out_path.write_bytes(raw)
    attachment_name = f"design-weekly-report-sprint-{sprint_number}.md"
    return out_path, attachment_name, raw
