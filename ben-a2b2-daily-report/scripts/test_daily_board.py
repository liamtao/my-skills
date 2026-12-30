import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import daily_board as b


class DailyBoardTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.day = "2026-12-25"
        self.path = self.root/"reporting/daily"/(self.day+".json")
        base = dict(parent=None, verified=True, evidence="hidden reference", at=self.day+"T12:00:00+08:00", prs=[])
        facts = [dict(base,id="work",title="排版",state="In Progress",source="pool",linear=["ENG-1"]),
                 dict(base,id="done",title="附件",state="In Review",source="pool",linear=["ENG-2"]),
                 dict(base,id="ux",title="发现",state="Backlog",source="finding",origin="other",
                      ux=True,openVerified=True,linear=["ENG-3"],parent="ENG-1145"),
                 dict(base,id="parent",title="父项",source="today",leaf=False),
                 dict(base,id="skip",title="忽略",source="pool",parent="ENG-1161"),
                 dict(base,id="old",title="历史",source="pool",linear=["ENG-4"]),
                 dict(base,id="cancel",title="作废",source="pool",state="Canceled")]
        plans = [dict(base,id="p",linear=["ENG-1"],leaf=True,mine=True,state="In Progress",action="复查",created=self.day),
                 dict(base,id="q",linear=["ENG-5"],leaf=True,mine=True,state="Todo",action="排查",created=self.day)]
        self.data=dict(facts=facts,plans=plans,cutoff=self.day+"T18:00:00+08:00")
        b.o.save(self.path,self.data)
        b.o.save(self.root/"weekly-design-reports/gate-1/decisions.json",{"finals":{}})
        prev=self.root/"daily-reports/2026-12-24"
        b.o.save(prev/"final.json",dict(version="v01"))
        b.o.save(prev/"v01/index.json",dict(date=prev.name,work=[dict(outcomeId="old",issue="ENG-4",stage="Done")]))
        self.board=b.Board(self.root,None,"test-session")
        self.state=self.board.request("state")

    @patch("daily_board.linear_tasks.fetch")
    def test_independent_linear_read_and_last_good_cache(self, fetch):
        def task(n):
            return dict(issue=n,title=n,state="Todo",urgent=False,due=None,created=self.day+"T10:00:00+08:00")
        fetch.return_value=dict(at="2026-12-25T11:00:00+08:00",tasks=[task("ENG-4"),task("ENG-5"),task("ENG-8")])
        self.board.refresh_linear()
        state=self.board.request("state")
        self.assertEqual([c["id"] for c in state["cards"] if c.get("live")],["q","linear-eng-8"])
        self.assertEqual(state["recommended"], self.state["recommended"])
        self.board.chat=None
        saved=self.board.request("confirm",dict(state,groups=dict(today=[],next=["linear-eng-8"])))
        ref=saved["confirmed"]["ref"]
        self.assertEqual(b.Board(self.root,self.day).read_selection(ref)["next"][0]["issues"],["ENG-8"])
        fetch.side_effect=ValueError()
        self.board.refresh_linear()
        after=self.board.request("state")
        self.assertTrue(after["linear"]["error"])
        self.assertEqual(after["groups"],saved["groups"])
        self.assertEqual(after["snapshot"],state["snapshot"])

    @patch("daily_board.linear_tasks.fetch")
    def test_fresh_day_before_daily_report(self, fetch):
        fetch.return_value=dict(at="2026-12-26T11:00:00+08:00",tasks=[
            dict(issue="ENG-5",title="task",state="Todo",urgent=False,due=None,created=self.day+"T10:00:00+08:00")])
        board=b.Board(self.root,"2026-12-26")
        board.refresh_linear()
        state=board.request("state")
        self.assertTrue(state["noDaily"])
        self.assertEqual(len(state["cards"]),1)
        board.request("save",dict(state,groups=dict(today=[],next=["linear-eng-5"])))
        b.o.save(board.source,dict(self.data,cutoff="2026-12-26T12:00:00+08:00"))
        self.assertEqual(board.request("state")["groups"]["next"],["q"])

    def test_rules(self):
        self.assertEqual(set(x["id"] for x in self.state["cards"]),{"work","done","ux","q"})
        self.assertNotIn("hidden reference",json.dumps(self.state))
        b.validate(self.state,dict(today=["work","ux"],next=["work","done"]))
        for today,tomorrow in [(["done"],["done"]),([],["ux"]),(["work","work"],[]),(["skip"],[])]:
            with self.assertRaises(ValueError):
                b.validate(self.state,dict(today=today,next=tomorrow))

    def test_poster_can_be_selected_before_preparation(self):
        task=dict(issue="ENG-5", title="Holiday poster", state="Todo", due="2027-01-03",
                  created=self.day+"T09:00:00+08:00", urgent=False, prepareOn="2026-12-26")
        b.o.save(self.board.linear_file,dict(at=self.data["cutoff"],tasks=[task]))
        state=self.board.request("state")
        self.assertEqual(state["linear"]["preparation"],{"ENG-5":"2026-12-26"})
        self.assertNotIn("q",state["recommended"]["next"])
        self.board.request("save",dict(state,groups=dict(today=[],next=["q"])))
        self.assertEqual(self.board.request("state")["groups"]["next"],["q"])
        task["prepareOn"]=self.day
        b.o.save(self.board.linear_file,dict(at=self.data["cutoff"],tasks=[task]))
        self.assertIn("q",self.board.model()["recommended"]["next"])

    def test_remove_requires_current_pool_card_and_confirmation(self):
        for key, confirmed in [("work",True),("ux",True),("q",True),("missing",True),("done",False)]:
            with self.assertRaises(ValueError):
                self.board.request("remove",dict(self.state,id=key,confirmed=confirmed))
        self.assertFalse((self.board.folder.parent/"removed.json").exists())
        self.board.request("save",self.state)
        with self.assertRaises(ValueError):
            self.board.request("remove",dict(self.state,id="done",confirmed=True))

    def test_removed_task_stays_out_across_reports(self):
        self.state["groups"]=dict(today=["ux","done","work"],next=["q"])
        saved=self.board.request("save",self.state)
        result=self.board.request("remove",dict(saved,id="done",confirmed=True))
        self.assertEqual(result["groups"],dict(today=["ux","work"],next=["q"]))
        self.assertNotIn("done",result["recommended"]["today"])
        self.assertNotIn("done",[x["id"] for x in b.Board(self.root,self.day).model()["cards"]])
        self.assertEqual(b.o.read(self.path),self.data)
        tomorrow="2026-12-27"
        data=dict(self.data,cutoff=tomorrow+"T15:00:00+08:00")
        data["plans"].append(dict(data["plans"][0],id="renamed-plan",state="Done",linear=["ENG-2"]))
        data["facts"].append(dict(data["facts"][1],id="independent",distinct=True))
        b.o.save(self.path.with_name(tomorrow+".json"),data)
        cards={c["id"] for c in b.Board(self.root,tomorrow).model()["cards"]}
        self.assertNotIn("done",cards)
        self.assertNotIn("renamed-plan",cards)
        self.assertIn("independent",cards)
        ranked=b.o.daily(b.o.history(self.root),b.o.daily_input(self.root,data))
        for key in ("work","reserve","next","alternatives"):
            self.assertFalse({"done","renamed-plan"}.intersection(ranked[key]))

    def test_previous_focus_uses_latest_prior_final_across_gap(self):
        prev=self.root/"daily-reports/2026-12-24"
        b.o.save(prev/"v02/index.json",dict(date=prev.name,next=[dict(outcomeId="old-plan",issue="ENG-2")]))
        b.o.save(prev/"final.json",dict(version="v02"))
        b.o.save(self.path.with_name("2026-12-28.json"),dict(self.data,cutoff="2026-12-28T15:00:00+08:00"))
        state=b.Board(self.root,"2026-12-28").request("state")
        self.assertEqual(state["previous"],"2026-12-24")
        self.assertEqual([c["id"] for c in state["cards"] if c["carry"]],["done"])

    def test_reopen_and_stale(self):
        selection=dict(today=["ux","work"],next=["q"])
        self.state["groups"]=selection
        self.board.request("save",self.state)
        with self.assertRaises(ValueError):
            self.board.request("save",self.state)
        fresh=b.Board(self.root,None).request("state")
        self.assertEqual(fresh["groups"],selection)
        self.data["facts"][0]["state"]="Canceled"
        b.o.save(self.path,self.data)
        with self.assertRaises(ValueError):
            self.board.request("confirm",fresh)

    def test_manual_progress_survives_reopen_and_confirmation(self):
        groups = dict(today=["q", "done"], next=["work", "q", "done"])
        self.board.request("save", dict(self.state, groups=groups, progress=["q", "done"]))
        reopened = b.Board(self.root, self.day)
        current = reopened.request("state")
        self.assertEqual(current["progress"], ["q", "done"])
        self.assertEqual(current["groups"], groups)
        ref = reopened.request("confirm", current)["confirmed"]["ref"]
        selection = reopened.read_selection(ref)
        self.assertEqual([c["state"] for c in selection["today"]], ["Todo", "In Review"])
        self.assertTrue(all(c["reportState"] == "In Progress" for c in selection["next"]))
        self.assertEqual(b.o.read(self.path), self.data)
        self.assertEqual(reopened.request("confirm", reopened.request("state"))["confirmed"]["ref"], ref)
        after = reopened.request("remove", dict(reopened.request("state"), id="done", confirmed=True))
        self.assertEqual(after["progress"], ["q"])
        self.assertEqual(after["groups"], dict(today=["q"], next=["work","q"]))

    def test_manual_progress_can_be_omitted_from_tomorrow_or_cancelled(self):
        self.board.chat = None
        request = dict(self.state, groups=dict(today=["done"], next=[]), progress=["done"])
        ref = self.board.request("confirm", request)["confirmed"]["ref"]
        self.assertEqual(self.board.read_selection(ref)["next"], [])
        unmarked = dict(self.board.request("state"), progress=[])
        new_ref = self.board.request("confirm", unmarked)["confirmed"]["ref"]
        self.assertNotEqual(ref, new_ref)
        self.assertEqual(self.board.read_selection(new_ref)["today"][0]["reportState"], "In Review")

    def test_progress_requires_today_work(self):
        for progress in (["q"], ["missing"], ["ux"], ["done","done"], "done"):
            with self.assertRaises(ValueError):
                self.board.request("save", dict(self.state, groups=dict(today=["done","ux"], next=["q"]), progress=progress))

    @patch("daily_board.orca",return_value={"accepted":True})
    def test_confirm(self,cli):
        self.state["groups"]=dict(today=["ux","work"],next=["work","q"])
        result=self.board.request("confirm",self.state)
        receipt=result["confirmed"]
        self.assertTrue(receipt["accepted"])
        cli.assert_called_once_with("agent","send","orca_session_id:test-session",receipt["message"])
        self.assertNotIn("排版",receipt["message"])
        self.board.request("confirm",self.board.request("state"))
        self.assertEqual(cli.call_count,1)
        selected=self.board.read_selection(receipt["ref"])
        self.assertEqual([c["id"] for c in selected["today"]],["ux","work"])
        self.assertEqual(selected["next"][0]["planId"],"p")
        self.assertFalse((self.root/"daily-reports"/self.day).exists())
        self.assertEqual(b.o.read(self.path),self.data)
        self.board.request("save",self.board.request("state"))
        with self.assertRaises(ValueError):
            self.board.read_selection(receipt["ref"])

    @patch("daily_board.orca",side_effect=OSError())
    def test_fallback(self,cli):
        self.state["groups"]=dict(today=["work"],next=[])
        r=self.board.request("confirm",self.state)["confirmed"]
        self.assertFalse(r["accepted"])
        self.assertIn(r["ref"],r["message"])
        self.assertEqual(self.board.read_selection(r["ref"])["today"][0]["id"],"work")
