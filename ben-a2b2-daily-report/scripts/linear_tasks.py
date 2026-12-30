"""Read Ben's current A2B2 work queue. No Linear mutations or reporting decisions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import json
import re
import subprocess

import outcomes as o

CLI = "/Applications/Orca.app/Contents/Resources/bin/orca"
WORKSPACE = "22ba3c4c-fb17-4972-9ab4-bd0ad466eee2"
OWNER = "8da93266-6bb5-4c73-a2a5-6c0e95649c7f"


def query(*args):
    p = subprocess.run([CLI, "linear", *args, "--workspace", WORKSPACE, "--json"],
                       capture_output=True, text=True, timeout=35)
    if p.returncode or not p.stdout:
        raise ValueError("Linear 读取失败，请检查 Orca 连接")
    reply = json.loads(p.stdout)
    if not reply.get("ok"):
        raise ValueError("Linear 未返回有效结果")
    result = reply["result"]
    meta = result["meta"]
    if meta.get("partial") or meta.get("workspaceErrors") or meta.get("includeErrors"):
        raise ValueError("Linear 只返回部分数据")
    return result


def issues(*args):
    # Orca returns all matches without --limit. Also handle paged responses.
    seen = set()
    more = []
    while True:
        result = query("list-issues", *args, *more)
        meta = result["meta"]
        if meta["workspaceId"] != WORKSPACE:
            raise ValueError("Linear 工作区不匹配")
        yield from result["issues"]
        if not (result.get("truncated") or meta.get("hasMore") or result.get("hasMore")):
            return
        cursor = meta.get("nextCursor") or result.get("nextCursor") or meta.get("endCursor")
        if not cursor or cursor in seen:
            raise ValueError("Linear 分页不完整")
        seen.add(cursor)
        more = ["--cursor",cursor]


def descendants(key):
    blocked = {key}
    pending = [key]
    while pending:
        parent = pending.pop()
        result = query("issue",parent,"--children","--depth","3")
        rows = list(result["children"])
        if result["meta"]["sections"]["children"].get("capReached"):
            raise ValueError("Linear 子任务超过读取上限")
        while rows:
            row = rows.pop()
            child = row["identifier"]
            if child in blocked:
                continue
            blocked.add(child)
            if row.get("mayHaveMore"):
                pending.append(child)
            else:
                rows.extend(row.get("children",[]))
    return blocked


def preparation_start(item):
    """Use the poster brief's explicit start date, never infer it from the due date."""
    title = item["title"]
    if not re.search(r"greeting poster|holiday poster|节日海报|祝福海报",title,re.I):
        return None
    text = item.get("description") or ""
    dates = set(re.findall(r"(?:Start preparation|开始准备)\s*[:：]\s*(\d{4}-\d{2}-\d{2})(?!\d)",text,re.I))
    if len(dates) != 1:
        return None
    try:
        return date.fromisoformat(dates.pop()).isoformat()
    except ValueError:
        return None


def leaf(row):
    data = query("issue",row["identifier"],"--children","--depth","1")
    if data["children"] or data["meta"]["sections"]["children"].get("mayHaveMore"):
        return None
    item = data["issue"]
    if (item["id"] != row["id"] or (item.get("assignee") or {}).get("id") != OWNER
            or item["state"]["name"] not in o.OPEN_WORK_STATES):
        return None
    return dict(issue=item["identifier"], title=item["title"], state=item["state"]["name"],
                prepareOn=preparation_start(item),
                created=item["createdAt"], due=item.get("dueDate"), urgent=item.get("priority")==1)


def fetch():
    rows = {x["identifier"]:x for x in issues("--assignee","me","--state","open")}
    if any((x.get("assignee") or {}).get("id") != OWNER for x in rows.values()):
        raise ValueError("Linear 负责人不匹配")
    with ThreadPoolExecutor(max_workers=4) as pool:
        excluded = set().union(*pool.map(descendants, sorted(o.IGNORED_PARENTS | o.DISCOVERY_PARENTS)))
        candidates = [x for key,x in rows.items() if key not in excluded and
                      x["state"]["name"] in o.OPEN_WORK_STATES and not x.get("archivedAt")]
        tasks = [item for item in pool.map(leaf,candidates) if item]
    tasks.sort(key=lambda t:(not t["urgent"],o.STATE_ORDER[t["state"]],t["created"],t["issue"]))
    return dict(at=datetime.now(o.SGT).isoformat(timespec="seconds"), total=len(rows), tasks=tasks)
