"""On-demand, local-only selection board for the daily report skill."""
import argparse
from datetime import date, datetime
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
import uuid
import webbrowser
from threading import Lock

import outcomes as o
import linear_tasks

UI = Path(__file__).with_name("board")
GROUPS = ("today", "next")
ORCA = os.environ.get("ORCA_CLI_COMMAND") or linear_tasks.CLI


def allowed(x):
    return (not o.is_ignored(x) and x.get("leaf") is not False and not x.get("children")
            and not x.get("isParent") and x.get("state") not in o.CANCELED_STATES
            and not x.get("withdrawn") and (x.get("source") == "finding" or not o.is_discovery_parent(x)))


def build(data, history, live=None):
    cutoff = o.local_time(data["cutoff"])
    day = str(cutoff.date())
    facts = [x for x in data["facts"] if allowed(x)]
    plans = [x for x in data["plans"] if allowed(x)]
    source = dict(data, facts=facts, plans=plans)
    future_posters = {t["issue"] for t in live or [] if (t.get("prepareOn") or "") > day}
    ranked = [x for x in plans if not future_posters.intersection(o.refs(x)[0])]
    rec = o.daily(history, dict(source,plans=ranked))
    # A default selection today must not hide a legitimate alternative for tomorrow.
    options = o.daily(history, dict(source, facts=[]))
    usable = set(rec["work"] + rec["ux"] + rec["reserve"])
    future = set(options["next"] + options["alternatives"])
    cards, aliases = {}, {}
    past = [e for e in history["events"] if e["channel"] == "daily"]
    latest = [e for e in past if e["period"] == day]
    previous_plans = [e for e in past if e["period"] == rec["previous"] and e["kind"] == "next"]

    def carried(x):
        return any(o.match(x, e) for e in previous_plans)

    def add(x, plan=False):
        key = x["id"]
        finding = x.get("source") == "finding"
        state = "In Progress" if o.is_in_progress_item(x) else x.get("state") or "已核实"
        lane = "finding" if finding else "open" if state in o.OPEN_WORK_STATES else "pool"
        stamp = x.get("completedAt") or x.get("at")
        at = o.local_time(stamp) if stamp else None
        issues, prs = o.refs(x)
        return dict(id=key, title=x.get("title") or x.get("action") or key,
                    issues=issues, prs=prs, state=state, lane=lane,
                    stamp=at.strftime("%m/%d %H:%M") if at else "",
                    days=max(0, (cutoff.date()-at.date()).days) if at else None,
                    urgent="Trista" if x.get("trista") else "优先" if x.get("must") else "",
                    carry=carried(x),
                    ux=bool(x.get("ux")), planId=key if plan else None,
                    distinct=bool(x.get("distinct") or x.get("followup")),
                    order=o.fifo_ts(x) if at or x.get("created") else 0)

    valid_facts = [x for x in facts if x["id"] in usable]
    for x in valid_facts:
        cards[x["id"]] = add(x)
    for x in plans:
        if x["id"] not in future:
            continue
        same = next((f for f in valid_facts if f["id"] == x["id"] or
                     (not x.get("distinct") and not x.get("followup") and
                      f["source"] != "finding" and o.match(f, x))), None)
        if same:
            key = same["id"]
            aliases[x["id"]] = key
            cards[key]["planId"] = x["id"]
            cards[key]["carry"] |= carried(x)
        else:
            key = x["id"]
            cards[key] = add(x, True)
        cards[key]["action"] = x["action"]

    # The live inventory is for manual selection, independent of the daily ranking.
    if live is not None:
        previous_final = {issue for e in past if e["period"] < day and e["kind"] in ("work","ux")
                          and not o.is_in_progress_event(e) for issue in e["linear"]}
        for task in live:
            issue = task["issue"]
            existing = next((c for c in cards.values() if c["lane"] == "open"
                             and c["issues"] == [issue]), None)
            if issue in previous_final and not (existing and existing["distinct"]):
                continue
            if existing is None:
                key = "linear-" + issue.lower()
                if key in cards:
                    key += "-open"
                item = dict(id=key, linear=[issue], title=task["title"], state=task["state"],
                            at=task["created"], must=task["urgent"])
                if o.stage_at(history,item,cutoff) == "withdrawn":
                    continue
                existing = cards[key] = add(item)
            existing.update(live=True, linearTitle=task["title"], due=task["due"],
                            state=task["state"], order=o.local_time(task["created"]).timestamp())
            if task["urgent"] and not existing["urgent"]:
                existing["urgent"] = "优先"

    def ids(rows):
        return list(dict.fromkeys(aliases.get(k,k) for k in rows if aliases.get(k,k) in cards))

    initial = dict(today=ids(rec["work"] + rec["ux"]), next=ids(rec["next"]))
    version = latest[0]["source"] if latest else ""
    if version:
        initial = {g: ids([e["id"] for e in latest if e["kind"] in kinds])
                   for g, kinds in (("today", ("work","ux")), ("next", ("next",)))}
    for card in cards.values():
        card["conflicts"] = [b["id"] for b in cards.values() if card != b and
                             (card.get("live") or b.get("live") or not (card["distinct"] or b["distinct"])) and
                             (set(card["issues"]) & set(b["issues"]) or set(card["prs"]) & set(b["prs"]))]
    ordered = sorted(cards.values(), key=lambda c: (
        c["lane"], not bool(c["urgent"]) if c["lane"] == "open" else False,
        o.STATE_ORDER.get(c["state"], 3) if c["lane"] == "open" else 0, c["order"]))
    # Review rows are never selectable. Show only short identifiers.
    review = [", ".join(o.refs(x)[0]) or x["id"] for x in facts if x["id"] in rec["review"]]
    return dict(day=day, cutoff=cutoff.strftime("%Y-%m-%d %H:%M"), version=version,
                cards=ordered, review=review, initial=initial, previous=rec["previous"],
                recommended=dict(today=ids(rec["work"] + rec["ux"]), next=ids(rec["next"])))


def validate(board, groups, progress=()):
    if type(groups) is not dict or set(groups) != set(GROUPS):
        raise ValueError("分组不完整")
    cards = {c["id"]:c for c in board["cards"]}
    if (not isinstance(progress,(list,tuple)) or not isinstance(groups["today"],list)
            or not all(isinstance(k,str) and k in groups["today"] and k in cards
                       and cards[k]["lane"] != "finding" for k in progress)
            or len(set(progress)) != len(progress)):
        raise ValueError("只能为今日工作中的任务设置进行中")
    seen = set()
    for g in GROUPS:
        keys = groups[g]
        if not isinstance(keys,list) or not all(isinstance(k,str) and k in cards for k in keys):
            raise ValueError("候选已变化，请刷新页面")
        if len(keys) != len(set(keys)):
            raise ValueError("分组内不能重复")
        for k in keys:
            c = cards[k]
            if c["lane"] == "finding" and g != "today":
                raise ValueError("UX 发现仅限今日工作")
            if k in seen and c["state"] != "In Progress" and k not in progress:
                raise ValueError("只有进行中任务可同时列入两组")
            if seen.intersection(c["conflicts"]):
                raise ValueError("同一事项已按另一种用途选入")
            seen.add(k)


def orca(*args):
    p = subprocess.run([ORCA, *args, "--json"], capture_output=True, check=True,
                       text=True, timeout=8)
    reply = json.loads(p.stdout)
    if not reply.get("ok", True):
        raise ValueError("Orca 未接受")
    return reply.get("result", reply)


def current_chat():
    try:
        r = orca("bot", "chats")
        if r["bot"] == "A2B2 Design Reporter":
            for c in r["chats"]:
                if c.get("self") and not c.get("closed"):
                    return str(uuid.UUID(c["id"]))
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError):
        pass
    return None


def notify(chat, message):
    if not chat:
        return False
    try:
        receipt = orca("agent", "send", "orca_session_id:" + chat, message)
        return isinstance(receipt,dict) and (receipt.get("accepted") is True or
                receipt.get("status") in ("accepted","queued") or receipt.get("state") == "accepted")
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


class Board:
    def __init__(self, root, day, chat=None):
        self.root, self.chat = root, chat
        daily = root / "reporting/daily"
        if not day:
            latest = max(daily.glob("????-??-??.json"), default=None)
            if not latest:
                raise ValueError("还没有日报候选，请先在对话中生成日报。")
            day = latest.stem
        self.day = date.fromisoformat(day).isoformat()
        self.source = daily / (self.day + ".json")
        self.folder = root / "reporting/board" / self.day
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.draft = self.folder / "draft.json"
        self.linear_file = self.folder / "linear.json"
        self.refresh_lock = Lock()
        self.linear_error = None
        self.model()

    def refresh_linear(self):
        if not self.refresh_lock.acquire(blocking=False):
            raise ValueError("正在读取 Linear，请稍后刷新")
        try:
            result = linear_tasks.fetch()
            with (self.folder.parent / ".lock").open("a+") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                o.save(self.linear_file,result)
            self.linear_error = None
        except (OSError,KeyError,TypeError,ValueError,subprocess.SubprocessError):
            self.linear_error = "Linear 读取未完成"
        finally:
            self.refresh_lock.release()

    def model(self, include_live=True):
        history = o.history(self.root)
        empty = not self.source.exists()
        raw = dict(cutoff=self.day+"T00:00:00+08:00",facts=[],plans=[]) if empty else o.read(self.source)
        data = o.daily_input(self.root,raw)
        cache = o.read(self.linear_file) if include_live and self.linear_file.exists() else None
        live = None
        if cache:
            rows = [dict(t, id="linear-"+t["issue"].lower(), linear=[t["issue"]]) for t in cache["tasks"]]
            live = o.daily_input(self.root,dict(facts=[],plans=rows))["plans"]
        board = build(data,history,live)
        if board["day"] != self.day:
            raise ValueError("数据日期不一致")
        if board["version"]:
            final = self.root / "daily-reports" / self.day / board["version"] / "index.json"
            index = o.read(final)
            order = index.get("todayOrder", [])
            today = board["initial"]["today"]
            if len(order) == len(today) and set(order) == set(today):
                board["initial"]["today"] = order
            marked = {x.get("outcomeId") for kind in ("work","ux")
                      for x in index.get(kind,[]) if x.get("manualProgress")}
            if marked:
                board["initialProgress"] = [i for i in today if i in marked]
        # The tooltip date alone does not change an existing selection.
        board["snapshot"] = digest({k:v for k,v in board.items() if k != "previous"})
        board["linear"] = dict(at=cache["at"] if cache else None, error=self.linear_error,
                               preparation={t["issue"]:t["prepareOn"] for t in live or [] if t.get("prepareOn")},
                               canRefresh=self.day == str(datetime.now(o.SGT).date()))
        board["noDaily"] = empty
        return board

    def matches(self, board, saved):
        if saved["snapshot"] == board["snapshot"]:
            return True
        # Receipts created before the live list existed still refer to the original report.
        if not saved.get("live") and board["linear"]["at"]:
            return saved["snapshot"] == self.model(False)["snapshot"]
        return False

    def request(self, action, data=None):
        # Deletions apply across dates, including other open board sessions.
        with (self.folder.parent / ".lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            board = self.model()
            old = o.read(self.draft) if self.draft.exists() else {}
            version = old.get("revision",0)
            groups = board["initial"]
            progress = board.get("initialProgress",[])
            changed = bool(old and not self.matches(board,old))
            if old and old.get("final") == board["version"]:
                # A manually selected Linear-only row may acquire a report id later in the day.
                aliases = {"linear-"+c["issues"][0].lower():c["id"] for c in board["cards"]
                           if c.get("live") and not c["id"].endswith("-open")}
                def remap(keys):
                    return list(dict.fromkeys(aliases.get(key,key) for key in keys))
                prior = {g:remap(old["groups"][g]) for g in GROUPS}
                progress = remap(old.get("progress",[]))
                try:
                    validate(board,prior,progress)
                    groups = prior
                except ValueError:
                    changed = True
                    groups = {g:[] for g in GROUPS}
                    eligible = {c["id"] for c in board["cards"] if c["lane"] != "finding"}
                    marked = set(progress) & eligible
                    progress = []
                    for g in GROUPS:
                        for key in prior[g]:
                            groups[g].append(key)
                            try:
                                validate(board,groups,progress)
                            except ValueError:
                                groups[g].pop()
                            else:
                                if g == "today" and key in marked:
                                    progress.append(key)
            if action == "state":
                return dict(board, groups=groups, progress=progress, revision=version, chat=bool(self.chat),
                            changed=bool(changed), confirmed=old.get("confirmed") if not changed else None)
            if data.get("revision") != version or data.get("snapshot") != board["snapshot"]:
                raise ValueError("候选或页面已有更新，请重新载入后核对")
            if action == "remove":
                card = next((c for c in board["cards"] if c["id"] == data.get("id") and c["lane"] == "pool"), None)
                if not card or data.get("confirmed") is not True:
                    raise ValueError("请确认要删除的缓冲池任务")
                path = self.folder.parent / "removed.json"
                removed = o.read(path) if path.exists() else []
                removed.append({k:card[k] for k in ("id","planId","issues","prs","distinct")})
                o.save(path, removed)
                updated = self.model()
                valid = {c["id"] for c in updated["cards"]}
                groups = {g:[k for k in groups[g] if k in valid] for g in GROUPS}
                progress = [k for k in progress if k in groups["today"]]
                validate(updated,groups,progress)
                saved = dict(groups=groups, progress=progress, revision=version+1, snapshot=updated["snapshot"], final=updated["version"], live=bool(updated["linear"]["at"]))
                o.save(self.draft,saved)
                return dict(updated, **saved, chat=bool(self.chat), changed=False, confirmed=None)
            groups = data["groups"]
            progress = data.get("progress",[])
            validate(board,groups,progress)
            saved = dict(groups=groups, progress=progress, revision=version+1, snapshot=board["snapshot"], final=board["version"], live=bool(board["linear"]["at"]))
            if action == "confirm":
                if not any(groups.values()):
                    raise ValueError("请先选择任务")
                if (not changed and old.get("confirmed") and old["groups"] == groups
                        and old.get("progress",[]) == progress):
                    return old
                ref = secrets.token_hex(8)
                msg = f"已确认 {self.day} 日报选题，编号 {ref}。请按日报 Skill 读取该次选题，按两组顺序生成中文审核稿。仅选题，不定稿、不写邮件。"
                o.save(self.folder / (ref+".json"), dict(saved, day=self.day, ref=ref))
                saved["confirmed"] = dict(ref=ref, message=msg, accepted=False)
                o.save(self.draft, saved)
                saved["confirmed"]["accepted"] = notify(self.chat,msg)
            o.save(self.draft,saved)
            return saved

    def read_selection(self, ref):
        if not re.fullmatch("[0-9a-f]{16}",ref):
            raise ValueError("选题编号无效")
        saved = o.read(self.folder / (ref+".json"))
        board = self.model(include_live=bool(saved.get("live")))
        if saved["snapshot"] != board["snapshot"] or o.read(self.draft).get("confirmed",{}).get("ref") != ref:
            raise ValueError("已出现更新的候选或选择，请重新确认")
        progress = saved.get("progress",[])
        validate(board, saved["groups"], progress)
        cards = {c["id"]:c for c in board["cards"]}

        def entry(i):
            row = {k:cards[i].get(k) for k in ("id","planId","title","issues","state","lane","action","linearTitle","due")}
            row["manualProgress"] = i in progress
            row["reportState"] = "In Progress" if i in progress else row["state"]
            return row

        return dict(day=self.day, baseVersion=board["version"], **{
            g:[entry(i) for i in saved["groups"][g]] for g in GROUPS})


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self,code,obj,mime="application/json"):
        raw = obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def handle_board(self):
        s = self.server
        if self.headers.get("Host") != s.host or not self.path.startswith(s.prefix):
            return self.respond(404,{})
        route = self.path[len(s.prefix):]
        s.last = time.monotonic()
        try:
            if self.command == "GET":
                if route == "state":
                    return self.respond(200,s.board.request(route))
                files = {"":("index.html","text/html"),"board.js":("board.js","text/javascript"),
                         "board.css":("board.css","text/css")}
                if route in files:
                    name, mime = files[route]
                    return self.respond(200,(UI/name).read_bytes(),mime)
            elif route in ("save","confirm","remove","stop","refresh-linear"):
                if self.headers.get("Origin") != "http://"+s.host or self.headers.get("Content-Type") != "application/json":
                    return self.respond(403,{})
                n = int(self.headers.get("Content-Length",0))
                if not 0 < n <= 131072:
                    return self.respond(413,{})
                data = json.loads(self.rfile.read(n))
                if not isinstance(data,dict):
                    return self.respond(400,{})
                if route == "stop":
                    s.stopping = True
                    return self.respond(200,{})
                if route == "refresh-linear":
                    if s.board.day != str(datetime.now(o.SGT).date()):
                        return self.respond(409,dict(error="请打开当日工作台"))
                    s.board.refresh_linear()
                    return self.respond(200,s.board.request("state"))
                return self.respond(200,s.board.request(route,data))
        except (ValueError,KeyError,TypeError,OSError) as error:
            return self.respond(409,dict(error=str(error) if type(error) is ValueError else "本机读写失败，请重新载入"))
        self.respond(404,{})

    do_GET = do_POST = handle_board


def server(board):
    s = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    s.host = f"127.0.0.1:{s.server_port}"
    s.prefix = "/" + secrets.token_urlsafe(20) + "/"
    s.board, s.timeout, s.last, s.stopping = board, 1, time.monotonic(), False
    return s


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("--date")
    p.add_argument("--read")
    p.add_argument("--chat",action="store_true")
    p.add_argument("--open",action="store_true")
    args = p.parse_args()
    day = args.date or (None if args.read else str(datetime.now(o.SGT).date()))
    board = Board(o.ROOT,day,current_chat() if args.chat else None)
    if args.read:
        print(json.dumps(board.read_selection(args.read),ensure_ascii=False,indent=2))
        return
    if board.day == str(datetime.now(o.SGT).date()):
        board.refresh_linear()
    with server(board) as s:
        url = "http://" + s.host + s.prefix
        print(board.day, "已绑定本次对话" if board.chat else "手动回传", url, flush=True)
        if args.open:
            webbrowser.open(url)
        while not s.stopping and time.monotonic()-s.last < 5400:
            s.handle_request()


if __name__ == "__main__":
    try:
        main()
    except (ValueError,OSError) as e:
        raise SystemExit(str(e))
    except KeyboardInterrupt:
        pass
