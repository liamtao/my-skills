"""On-demand intake for verified Portal experience problems. No scheduled work."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from uuid import UUID

REGISTRY = Path.home() / "agent-docs/a2b2/reporting/issue-keys.sqlite3"
WORKSPACE = "22ba3c4c-fb17-4972-9ab4-bd0ad466eee2"
PARENT = "ENG-1145"
PARENT_ID = "b7be3177-c904-4910-99df-6f552d7edc53"
BEN = "8da93266-6bb5-4c73-a2a5-6c0e95649c7f"


def initialize(path):
    # Only for explicit first setup. Never recover a missing history by starting over.
    path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TABLE issues (
            identity TEXT PRIMARY KEY, state TEXT NOT NULL, ref TEXT, uid TEXT,
            first_seen TEXT DEFAULT CURRENT_TIMESTAMP)""")


def identity(row):
    parts = []
    for name in ("surface", "component", "action", "symptom"):
        slug = re.sub(r"[\s_-]+", "-", row[name].strip().lower())
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug):
            raise ValueError(f"需使用可复用的英文短标识 {name}")
        parts.append(slug)
    return "/".join(parts)


def linear(*args, body=None):
    p = subprocess.run([os.environ.get("ORCA_CLI_COMMAND") or "orca", "linear", *args,
                        "--workspace", WORKSPACE, "--json"], input=body, text=True,
                       stdout=subprocess.PIPE, check=True)
    reply = json.loads(p.stdout)
    result = reply.get("result", {})
    meta = result.get("meta", {})
    if not reply.get("ok") or meta.get("partial") or result.get("truncated") or meta.get("hasMore"):
        raise RuntimeError("Linear 结果未核实，暂停，保留原登记")
    return result["issues"] if args[0] == "list-issues" else result["issue"]


def process(path, command, row, call=linear):
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if command == "list":
            return [dict(r) for r in db.execute("SELECT * FROM issues ORDER BY identity")]
        key = identity(row)
        # Commit before any network write. Competing processes, crashes, deletes and
        # uncertain writes all leave a durable record that prevents a second create.
        with db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM issues WHERE identity=?", (key,)).fetchone()
            if command == "suppress":
                db.execute("""INSERT INTO issues(identity,state) VALUES(?, 'suppressed')
                            ON CONFLICT(identity) DO UPDATE SET state='suppressed'""", (key,))
                return dict(identity=key, state="suppressed")
            if old and (command == "submit" or old["state"] != "pending"):
                return dict(old, skipped=True)
            if command == "submit":
                flags = ("reproduced", "evidenceChecked", "localChecked", "linearChecked", "privacyChecked")
                if not all(row.get(flag) is True for flag in flags):
                    raise ValueError("未完成复现、证据、查重和隐私核对")
                related = db.execute("SELECT identity FROM issues WHERE identity LIKE ?",
                                     (key.rsplit("/", 1)[0] + "/%",)).fetchall()
                if related and not row.get("distinctEvidence"):
                    return dict(skipped=True, review=[r["identity"] for r in related])
                if not row["title"].strip() or not row["body"].strip() or row["label"] not in ("Bug", "Improvement"):
                    raise ValueError("缺少问题标题、正文或类型")
                if re.search(r"巡检|机器人|\b(bot|orca|automation)\b|缓冲库|agent-docs|/Users/|file://",
                             row["title"] + "\n" + row["body"], re.I):
                    raise ValueError("请复核团队可见内容")
            elif command != "bind" or not re.fullmatch(r"ENG-\d+", row["ref"]):
                raise ValueError("回填必须指定现有 ENG 票号")
            if not old:
                db.execute("INSERT INTO issues(identity,state) VALUES(?, 'pending')", (key,))
        if command == "submit":
            created = call("create", "--team", "ENG", "--parent", PARENT, "--state", "Backlog",
                           "--assignee", BEN, "--label", row["label"], "--title", row["title"],
                           "--body-file", "-", body=row["body"])
            ref = created["identifier"]
        else:
            ref = row["ref"]
        issue = call("issue", ref)
        uid = str(UUID(issue["id"]))
        if issue["identifier"] != ref or (command == "submit" and uid != created["id"]):
            raise ValueError("回读票号不符，保留原登记")
        with db:
            db.execute("""UPDATE issues SET state='linked',ref=?,uid=?
                          WHERE identity=? AND state='pending'""", (ref, uid, key))
        saved = dict(db.execute("SELECT * FROM issues WHERE identity=?", (key,)).fetchone())
        if command == "submit":
            children = call("list-issues", "--team", "ENG", "--parent-id", PARENT_ID)
            saved["verified"] = (any(x["id"] == uid for x in children)
                                 and (issue.get("assignee") or {}).get("id") == BEN
                                 and issue["state"]["name"] == "Backlog" and issue["cycle"] is None)
        return saved


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("list", "submit", "bind", "suppress"))
    args = parser.parse_args()
    request = {} if args.command == "list" else json.load(sys.stdin)
    print(json.dumps(process(REGISTRY, args.command, request), ensure_ascii=False))
