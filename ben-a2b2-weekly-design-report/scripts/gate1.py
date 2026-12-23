"""Read-only discovery from a refreshed A2B2 checkout. Print evidence, never select items."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

SGT = ZoneInfo("Asia/Singapore")
ROOT = Path.home() / "agent-docs/a2b2/weekly-design-reports"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def scan(cutoff):
    start = cutoff - timedelta(days=14)
    head = git("rev-parse", "origin/sit")
    refs = git("ls-remote", "--refs", "origin", "refs/heads/sit", "refs/tags/sit/*")
    tags = []
    for line in refs.splitlines():
        sha, ref = line.split()
        if ref == "refs/heads/sit":
            if sha != head:
                raise SystemExit("origin/sit changed. Fetch it and repeat the scan.")
            continue
        match = re.fullmatch(r"refs/tags/sit/(\d{8}T\d{4}(?:\d{2})?Z)-([a-f0-9]+)", ref)
        if not match or not sha.startswith(match[2]):
            raise SystemExit(f"Check unexpected SIT promotion tag {ref}")
        stamp = datetime.fromisoformat(match[1][:-1]).replace(tzinfo=timezone.utc)
        tags.append((stamp.astimezone(SGT), sha, ref.removeprefix("refs/tags/")))
    tags.sort()
    prior = [t for t in tags if t[0] <= start]
    if not prior:
        raise SystemExit("Missing pre-window SIT baseline. Check branch history manually.")
    previous = prior[-1][1]
    batches = []
    for stamp, sha, tag in tags:
        if not start < stamp <= cutoff:
            continue
        git("merge-base", "--is-ancestor", previous, sha)
        rows = git("log", "--format=%H%x09%an%x09%s", f"{previous}..{sha}").splitlines()
        batches.append(dict(at=stamp.isoformat(), tag=tag, before=previous, after=sha,
                            commits=[row.split("\t", 2) for row in rows]))
        previous = sha
    git("merge-base", "--is-ancestor", previous, head)
    result = dict(startExclusive=start.isoformat(), cutoff=cutoff.isoformat(),
                  sitHead=head, baseline=prior[-1][2], promotions=batches)
    if previous != head:
        result["checkBranchEvents"] = f"{previous}..{head}"
    return result


def history(root, sprint):
    path = root / "gate-1/decisions.json"
    if not path.exists():
        return {"historyUnknown": True}
    data = json.loads(path.read_text())
    finals = {}
    for day, folder in data["finals"].items():
        if day <= sprint:
            manifest = json.loads((root / folder / "report-manifest.json").read_text())
            if manifest["cycle"]["startsAt"][:10] != day:
                raise ValueError(f"Wrong sprint for {folder}")
            finals[day] = []
            for item in manifest["items"]:
                entry = {k: item[k] for k in ("id", "title", "linear", "prs", "status")}
                if item["status"] == "design_delivered":
                    entry["deliveredAtByIssue"] = item["deliveredAtByIssue"]
                finals[day].append(entry)
    return dict(currentFinal=finals.pop(sprint, []), earlierFinals=finals,
                selected=data["selected"].get(sprint, []), skipped=data["skipped"].get(sprint, []),
                due=[x for x in data["deferred"] if x["target"] <= sprint],
                future=[x for x in data["deferred"] if x["target"] > sprint],
                excluded=data["excluded"], review=data["review"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sprint_start", type=date.fromisoformat, help="Target Wednesday, YYYY-MM-DD")
    args = parser.parse_args()
    if args.sprint_start.weekday() != 2:
        parser.error("The report sprint starts on Wednesday")
    result = scan(datetime.now(SGT).replace(microsecond=0))
    result.update(history(ROOT, args.sprint_start.isoformat()))
    result["requiredLinearReview"] = "Check all ENG-1133 sub-issues and independent design work via Linear (references/gate-1.md)."
    print(json.dumps(result, ensure_ascii=False, indent=2))
