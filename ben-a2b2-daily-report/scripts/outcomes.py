"""Build a private reporting index and propose selections from verified evidence."""
import argparse
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from zoneinfo import ZoneInfo

ROOT = Path.home() / "agent-docs/a2b2"
SGT = ZoneInfo("Asia/Singapore")
INTAKE = {"ENG-1144", "ENG-1145"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(f.name, path)


def local_time(value):
    t = datetime.fromisoformat(value)
    if not t.tzinfo:
        raise ValueError("时间缺少时区")
    return t.astimezone(SGT)


def refs(row):
    issues = row.get("linear", []) + row.get("relatedIssues", []) + [row.get("issue")]
    return sorted(set(filter(None, issues))), sorted(set(map(int, row.get("prs", []))))


def history(root):
    weekly = root / "weekly-design-reports"
    decisions = read(weekly / "gate-1/decisions.json")
    events, handoffs = [], []
    for start, name in sorted(decisions["finals"].items()):
        report = read(weekly / name / "report-manifest.json")
        if report["cycle"]["startsAt"][:10] != start or report["reportId"] != name:
            raise ValueError(f"周报归档不一致 {name}")
        for x in report["items"]:
            if x["status"] not in ("live_sit", "design_delivered", "merged_sit"):
                continue
            keys = ("id", "title", "linear", "prs", "status", "tier", "deliveredAtByIssue", "firstSitAt")
            events.append(dict({k: x[k] for k in keys if k in x}, channel="weekly",
                               period=start, kind="delivery", source=name))
    for pointer in sorted((root / "daily-reports").glob("????-??-??/final.json")):
        day = pointer.parent.name
        date.fromisoformat(day)
        version = read(pointer)["version"]
        if not re.fullmatch(r"v\d+", version):
            raise ValueError(f"日报版本异常 {day}")
        data = read(pointer.parent / version / "index.json")
        if data["date"] != day or data.get("version", version) != version:
            raise ValueError(f"日报归档不一致 {day}")
        for kind in ("work", "ux", "next", "assessment"):
            rows = data.get(kind, [])
            for n, row in enumerate([rows] if isinstance(rows, dict) else rows or []):
                issues, prs = refs(row)
                # Legacy design deliveries must match both the issue and actual delivery day.
                links = {x["id"] for x in events if x["channel"] == "weekly" and
                         ((prs and set(prs) <= set(x["prs"])) or
                          (not prs and row.get("stage") == "交付" and issues and
                           all(k in x.get("deliveredAtByIssue", {}) and
                               str(local_time(x["deliveredAtByIssue"][k]).date()) == day for k in issues)))}
                uid = row.get("outcomeId") or (next(iter(links)) if len(links) == 1 else
                       f"pr-{prs[0]}" if len(prs) == 1 else f"legacy-{day}-{kind}-{n}")
                events.append(dict(id=uid, period=day, source=version, kind=kind, channel="daily",
                                   linear=issues, prs=prs, title=row.get("outcome", row.get("task", "")),
                                   stage=row.get("stage"), unfinished=row.get("unfinished"),
                                   at=row.get("at"), platform=row.get("platform")))
    for path in sorted((root / "reporting/handoffs").glob("*.json")):
        handoffs.append(read(path))
    handoffs.sort(key=lambda x: local_time(x["at"]))
    return dict(events=events, handoffs=handoffs, decisions=decisions)


def handoff(root, row):
    fields = ("id", "item", "title", "platform", "linear", "prs", "stage", "at", "evidence",
              "problem", "decision", "contribution", "assets", "remaining", "sha")
    x = {k: row[k] for k in fields if k in row}
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,99}", x["id"]) or not str(x["item"]).isdigit():
        raise ValueError("请使用稳定成果 ID 和总控事项编号")
    if x["stage"] not in ("design", "accepted", "pr", "main", "withdrawn", "independent"):
        raise ValueError("未知交接阶段")
    if not all(x.get(k) for k in ("at", "title", "platform", "evidence", "problem", "contribution")):
        raise ValueError("交接缺关键证据")
    x["linear"], x["prs"] = refs(x)
    if x["stage"] in ("pr", "main") and not (x["prs"] and x.get("sha")):
        raise ValueError("PR 交接缺 PR 编号或 SHA")
    at = local_time(x["at"])
    name = f"{x['item']}-{x['id']}-{at.strftime('%Y%m%dT%H%M%S%f')}-{x['stage']}.json"
    path = root / "reporting/handoffs" / name
    if path.exists() and read(path) != x:
        raise ValueError("同一交接事件内容冲突，请核对原卡")
    if not path.exists():
        save(path, x)
    return read(path)


def match(x, old):
    return (x["id"] == old["id"] or bool(set(x.get("prs", [])) & set(old.get("prs", [])))
            or bool(set(x.get("linear", [])) & set(old.get("linear", []))))


def stage_at(index, x, cutoff):
    for h in reversed(index["handoffs"]):
        if local_time(h["at"]) <= cutoff and (x["id"] == h["id"] or
                (not x.get("distinct") and set(x.get("prs", [])) & set(h["prs"]))):
            return h["stage"]
    return None


def unique_rows(rows):
    seen = set()
    for x in rows:
        if not x.get("id") or x["id"] in seen:
            raise ValueError("缺成果 ID 或同一成果未合并")
        seen.add(x["id"])
        yield x


def daily(index, data):
    cutoff = local_time(data["cutoff"])
    day = cutoff.date()
    past = [x for x in index["events"] if x["channel"] == "daily" and x["period"] < str(day)]
    previous = max((x["period"] for x in past), default=None)
    last = [x for x in past if x["period"] == previous and x["kind"] == "next"]
    reported = [x for x in past if x["kind"] in ("work", "ux")]
    result = dict(work=[], ux=[], next=[], review=[], reserve=[], alternatives=[], prior=[], previous=previous)
    pool, plans, accepted = [], [], []

    def rank(x):
        pos = next((i for i, p in enumerate(last) if match(x, p)), len(last))
        return (not x.get("must"), pos, x.get("priority", 5))

    for x in sorted(unique_rows(data["facts"]), key=rank):
        key = x["id"]
        source = x["source"]
        at = local_time(x["at"]) if x.get("at") else None
        if (not x.get("verified") or not x.get("evidence") or not at or at > cutoff
                or stage_at(index, x, cutoff) == "withdrawn"):
            result["review"].append(key)
            continue
        age = (day - at.date()).days
        if any(match(x, p) for p in reported) and (source == "finding" or not x.get("delta")):
            result["prior"].append(key)
            continue
        if any(match(x, p) for p in accepted) and not x.get("distinct"):
            result["review"].append(key)
            continue
        if source == "finding":
            checked = local_time(x["recheckedAt"]) if x.get("recheckedAt") else None
            if (not x.get("ux") or x.get("origin") not in ("ben", "other")
                    or not x.get("linear") or not x.get("openVerified")
                    or x.get("state") not in ("Todo", "Backlog") or x.get("prs")
                    or x.get("scheduled") or x.get("started")
                    or (age >= 30 and not (checked and checked.date() == day and checked <= cutoff))):
                result["review"].append(key)
                continue
            pool.append(x)
        elif source == "today" and age == 0:
            if x.get("ux"):
                pool.append(x)
            else:
                result["work"].append(key)
        elif x.get("ux") and ((source == "pr" and age < 7 and x.get("linear") and x.get("prs"))
                              or source == "active"):
            pool.append(x)
        else:
            result["review"].append(key)
            continue
        accepted.append(x)

    order = ["today", "pr", "active", "finding"]
    changes = [x for x in pool if x["source"] != "finding"]
    changes.sort(key=lambda x: (*rank(x)[:2], order.index(x["source"]), rank(x)[2]))
    findings = [x for x in pool if x["source"] == "finding"]
    findings.sort(key=lambda x: (rank(x)[2], -local_time(x["at"]).timestamp()))
    count = 5 if len(changes) >= 7 or sum(bool(x.get("important")) for x in changes) >= 5 else 3
    result["ux"] = [x["id"] for i, x in enumerate(changes) if i < count or x.get("must")]
    limit = min(2, max(0, count - len(result["ux"])))
    result["ux"].extend(x["id"] for x in findings[:limit])
    result["reserve"] = [x["id"] for x in pool if x["id"] not in result["ux"]]
    expiring = {"pr": 7, "finding": 30}
    tomorrow = [x["id"] for x in pool if x["id"] in result["reserve"] and
                (x["source"] in expiring and
                 (day - local_time(x["at"]).date()).days + 1 < expiring[x["source"]]
                 or x["source"] == "active" or x.get("recheckTomorrow"))]
    result["recheckTomorrow"] = tomorrow
    real = sum(x["id"] in tomorrow for x in changes)
    result["daysAtThree"] = min(real, len(tomorrow) // 3)
    for x in unique_rows(data["plans"]):
        state = x["state"]
        if (x.get("parent") in INTAKE or INTAKE.intersection(x.get("linear", []))
                or (x.get("linear") and "parent" not in x)):
            continue
        if not (x.get("verified") and x.get("mine") and x.get("leaf") and x.get("action")
                and x.get("evidence")) or date.fromisoformat(x["created"]) > day:
            continue
        stage = stage_at(index, x, cutoff)
        if stage == "withdrawn" or ((x.get("merged") or stage == "main") and not x.get("followup")):
            continue
        recent = day - timedelta(days=6) <= date.fromisoformat(x["created"]) <= day
        if x.get("parent") == "ENG-1125" and x.get("promotedAt"):
            promoted = local_time(x["promotedAt"])
            recent = recent or (promoted <= cutoff and day - timedelta(days=6) <= promoted.date())
        if state in ("In Review", "Ready for Testing"):
            if not recent or not data.get("mentionsChecked") or any(match(x, p) for p in past):
                continue
        elif state not in ("In Progress", "Todo", "Backlog") or not (recent or x.get("continuation")):
            continue
        if x.get("distinct") or not any(match(x, p) for p in plans):
            plans.append(x)
    plans.sort(key=lambda x: (not x.get("must"), x.get("priority", 5), rank(x)[1],
                              ["In Progress", "Todo", "Backlog", "In Review", "Ready for Testing"].index(x["state"])))
    result["next"] = [x["id"] for i, x in enumerate(plans) if i < 4 or x.get("must")]
    result["alternatives"] = [x["id"] for x in plans if x["id"] not in result["next"]]
    return result


def weekly(index, data):
    start = date.fromisoformat(data["start"])
    if start.weekday() != 2:
        raise ValueError("周报起始日须为周三")
    cutoff = local_time(data["cutoff"])
    period, target = str(start), str(start + timedelta(days=7))
    d = index["decisions"]
    done = [x for x in index["events"] if x["channel"] == "weekly" and x["period"] < period]
    current = {x["id"] for x in index["events"] if x["channel"] == "weekly" and x["period"] == period}
    current.update(x["id"] for x in d["selected"].get(period, []))
    hidden = {x["id"] for x in d["excluded"] + d["skipped"].get(period, [])}
    due = {x["id"] for x in d["deferred"] if x["target"] <= period}
    future = {x["id"] for x in d["deferred"] if x["target"] > period}
    pending = {x["id"] for x in d["review"]}
    result = dict(select=[], defer=[], hidden=[], prior=[], review=[], target=target, forecast={})
    eligible = {1: [], 2: []}
    seen = set()
    for x in unique_rows(data["facts"]):
        key = x["id"]
        seen.add(key)
        if key in hidden | future:
            result["hidden"].append(key)
            if key in current or key in due & future:
                result["review"].append(key)
            continue
        if any(key == p["id"] for p in done):
            result["prior"].append(key)
            continue
        if ((any(match(x, p) for p in done) and not x.get("delta")) or key in pending
                or stage_at(index, x, cutoff) == "withdrawn"
                or (not x.get("distinct") and any(match(x, p) for p in d["deferred"] + d["excluded"]
                                                   + d["skipped"].get(period, []) if p["id"] != key))
                or (not x.get("distinct") and any(match(x, p) for group in eligible.values() for p in group))
                or not x.get("verified") or not x.get("evidence") or not x.get("at")
                or x.get("tier") not in eligible or x.get("stage") not in ("sit", "design_delivered")
                or (x.get("stage") == "design_delivered" and x.get("state") not in ("Done", "Closed after Testing"))
                or (x["stage"] == "sit") != bool(x.get("prs"))):
            result["review"].append(key)
            continue
        at = local_time(x["at"])
        if at > cutoff or (at <= cutoff - timedelta(days=14) and key not in current | due
                           and not (x["stage"] == "design_delivered" and x.get("catchup"))):
            result["review"].append(key)
            continue
        eligible[x["tier"]].append(x)
    result["review"].extend(sorted((current | due | pending) - seen - hidden))
    for tier, low, high, reserve in ((1, 4, 6, 3), (2, 6, 10, 5)):
        rows = eligible[tier]
        def fixed(x):
            return (x["id"] in current | due or x.get("must") or not x.get("flex")
                    or x["stage"] == "design_delivered" and not x.get("deferDesign"))
        rows.sort(key=lambda x: (x["id"] not in due, not fixed(x), x.get("priority", 5), local_time(x["at"])))
        likely = data.get("likelyNext", {}).get(str(tier))
        gap = 0 if likely is None else max(0, low - likely)
        # Keep more when the next sprint has few independent, low-risk deliveries.
        keep = min(high, max(low, len(rows) - min(reserve, gap)))
        chosen = [x["id"] for i, x in enumerate(rows) if fixed(x) or i < keep]
        later = [x["id"] for x in rows if x["id"] not in chosen]
        result["select"].extend(chosen)
        result["defer"].extend(later)
        result["forecast"][str(tier)] = dict(thisSprint=len(chosen), proposedCarry=len(later),
            nextWithCarry=None if likely is None else likely + len(later))
    return result


def check_report(index, folder):
    report = read(folder / "report-manifest.json")
    period = report["cycle"]["startsAt"][:10]
    d = index["decisions"]
    blocked = d["excluded"] + d["skipped"].get(period, []) + [
        x for x in d["deferred"] if x["target"] > period]
    items = list(unique_rows(report["items"]))
    selected = {x["id"] for x in d["selected"].get(period, [])}
    prior = {x["id"] for x in index["events"] if x["channel"] == "weekly" and x["period"] == period}
    actual = {x["id"] for x in items}
    unexpected = actual - (selected | prior)
    missing = selected - actual
    leaked = {x["id"] for x in items if any(x["id"] == b["id"] or
              (match(x, b) and not x.get("distinct")) for b in blocked)}
    shared = {t for x in items if x.get("distinct") for t in x.get("linear", [])}
    shared_prs = {p for x in items if x.get("distinct") for p in x.get("prs", [])}
    for name in ("report.html", "report.md", "email-draft.html", "delivery.json"):
        path = folder / name
        if not path.exists():
            raise ValueError(f"缺少待核验文件 {name}")
        body = path.read_text()
        for b in blocked:
            if any(re.search(r"(?<![\w-])" + re.escape(str(s)) + r"(?![\w-])", body)
                   for s in [b["id"], b.get("title")] + b.get("linear", []) if s and s not in shared) or any(
                   re.search(r"/pull/" + str(p) + r"\b", body) for p in b.get("prs", []) if p not in shared_prs):
                leaked.add(b["id"])
    if leaked or unexpected or missing:
        raise ValueError(f"发现顺延、未批准或缺失的内容，请复核 {sorted(leaked | unexpected | missing)}")
    return {"period": period, "items": len(items), "checkedBlocked": len(blocked)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["history", "refresh", "daily", "weekly", "handoff", "check"])
    parser.add_argument("input", nargs="?")
    args = parser.parse_args()
    if args.command in ("handoff", "daily", "weekly"):
        data = read(Path(args.input)) if args.input else json.load(sys.stdin)
        if args.command == "handoff":
            return handoff(ROOT, data)
        return (daily if args.command == "daily" else weekly)(history(ROOT), data)
    index = history(ROOT)
    if args.command == "check":
        if not args.input:
            parser.error("check 需要周报目录")
        return check_report(index, Path(args.input))
    if args.command == "refresh":
        path = ROOT / "reporting/index.json"
        save(path, index)
        return {k: len(v) for k, v in read(path).items() if k != "decisions"}
    return index


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
