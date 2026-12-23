"""Isolated examples for the shared daily and weekly workflow."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from outcomes import check_report, daily, handoff, history, save, weekly

START = "2026-12-23"
CUT = "2026-12-23T18:00:00+08:00"


def fact(n, **changes):
    x = dict(id=f"sample-{n}", prs=[n], linear=[f"ENG-{n}"], source="today", ux=True,
             verified=True, evidence="fixture", at=CUT, tier=1, stage="sit", flex=True)
    x.update(changes)
    return x


def plan(n, **changes):
    changes.setdefault("parent", None)
    return fact(n, state="Todo", mine=True, leaf=True, action="check", created=START, **changes)


class Selection(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.decisions = dict(finals={}, selected={}, skipped={}, deferred=[], excluded=[], review=[])
        save(self.root / "weekly-design-reports/gate-1/decisions.json", self.decisions)
        self.index = dict(events=[], decisions=self.decisions, handoffs=[])
        self.day = dict(cutoff=CUT, facts=[], plans=[], mentionsChecked=True)
        self.week = dict(start=START, cutoff=CUT, facts=[])

    def test_latest_only_and_legacy_aliases(self):
        base = self.root / "daily-reports/2026-12-22"
        for v in ("v01", "v02"):
            save(base / v / "index.json", dict(date=base.name, work=[dict(issue="ENG-1",
                 relatedIssues=["ENG-2"], outcome=v, prs=[4])], next=[dict(issue="ENG-3")]))
        save(base / "final.json", dict(version="v02"))
        self.index = history(self.root)
        self.assertEqual([x["title"] for x in self.index["events"]], ["v02", ""])
        self.day["facts"] = [fact(2), fact(3), fact(4)]
        self.assertEqual(daily(self.index, self.day)["ux"], ["sample-3"])
        self.week["facts"] = [fact(2)]
        self.assertEqual(weekly(self.index, self.week)["select"], ["sample-2"])

    def test_plan_does_not_consume_progress_but_blocks_review_plan(self):
        self.index["events"] = [fact(7, period="2026-12-22", channel="daily", kind="next")]
        self.day["facts"] = [fact(i) for i in range(1, 8)]
        self.day["plans"] = [dict(plan(7), state="In Review"), dict(plan(2), leaf=False),
                             plan(3, merged=True), plan(4, merged=True, followup="QA")]
        result = daily(self.index, self.day)
        self.assertEqual(result["ux"][0], "sample-7")
        self.assertEqual((len(result["ux"]), len(result["reserve"])), (5, 2))
        self.assertEqual(result["next"], ["sample-4"])

    def test_deltas_and_cutoffs(self):
        self.index["events"] = [fact(1, period="2026-12-22", channel="daily", kind="ux")]
        self.day["facts"] = [fact(1, delta="new evidence"), fact(2, at="2026-12-23T15:00:00Z"),
                             fact(3, source="pr", at="2026-12-16T12:00:00+08:00"),
                             fact(4, source="finding", at="2026-12-20T10:00:00+08:00"),
                             fact(5, verified=False), fact(6, ux=False, must=True)]
        result = daily(self.index, self.day)
        self.assertEqual(result["ux"], ["sample-1"])
        self.assertEqual(result["work"], ["sample-6"])
        self.assertEqual(len(result["review"]), 4)

    def test_intake_and_promotions(self):
        self.day["plans"] = [plan(1, parent="ENG-1144", continuation=True),
                             plan(2, parent="ENG-1145", must=True),
                             dict(plan(3, parent="ENG-1125", promotedAt=CUT), created="2026-10-01"),
                             dict(plan(4, parent="ENG-1125"), created="2026-10-01")]
        result = daily(self.index, self.day)
        self.assertEqual(result["next"], ["sample-3"])
        self.assertEqual(result["alternatives"], [])

    def test_original_reporter_and_finding_limit(self):
        def finding(n, **fields):
            x = fact(n, source="finding", prs=[], origin="other", openVerified=True,
                     state="Backlog", parent="ENG-1145")
            x.update(fields)
            return x
        old = "2026-11-01T12:00:00+08:00"
        self.day["facts"] = [finding(1, origin="trista"), finding(2, origin="unknown"),
                             finding(3, openVerified=False), finding(4, at=old),
                             finding(5, at=old, recheckedAt=CUT), finding(6), finding(7)]
        result = daily(self.index, self.day)
        self.assertEqual(result["review"], ["sample-1", "sample-2", "sample-3", "sample-4"])
        self.assertEqual(result["ux"], ["sample-6", "sample-7"])
        self.assertEqual(result["reserve"], ["sample-5"])
        self.day["facts"].extend([fact(8), fact(9)])
        self.assertEqual(daily(self.index, self.day)["ux"], ["sample-8", "sample-9", "sample-6"])

    def test_eligibility_and_forecast(self):
        self.week["facts"] = [fact(i) for i in range(1, 7)] + [
            fact(7, tier=2, stage="main"), fact(8, stage="design_delivered", state="Todo", prs=[]),
            fact(9, stage="design_delivered", state="Closed after Testing", prs=[])]
        self.week["likelyNext"] = {"1": 1}
        result = weekly(self.index, self.week)
        self.assertEqual(len(result["defer"]), 3)
        self.assertIn("sample-9", result["select"])
        self.assertEqual(result["review"], ["sample-7", "sample-8"])
        self.week["likelyNext"] = {"1": 6}
        self.assertEqual(len(weekly(self.index, self.week)["select"]), 6)
        self.assertEqual(self.decisions["deferred"], [])

    def test_due_after_window_and_already_reported(self):
        self.decisions["deferred"] = [dict(id="sample-1", target="2026-12-30")]
        self.week["facts"] = [fact(1), fact(2)]
        self.index["events"] = [fact(2, channel="weekly", period="2026-12-16")]
        result = weekly(self.index, self.week)
        self.assertEqual(result["hidden"], ["sample-1"])
        self.assertEqual(result["prior"], ["sample-2"])
        self.week.update(start="2027-01-13", cutoff="2027-01-18T18:00:00+08:00")
        self.assertEqual(weekly(self.index, self.week)["select"], ["sample-1"])

    def test_private_handoff_replay_and_withdrawal(self):
        x = fact(1, item=101, stage="main", sha="abc", title="example", platform="web",
                 problem="issue", contribution="decision", raw="sensitive")
        for _ in range(2):
            handoff(self.root, x)
        handoff(self.root, dict(x, stage="withdrawn", at="2026-12-24T12:00:00+08:00"))
        events = history(self.root)["handoffs"]
        self.assertEqual([e["stage"] for e in events], ["main", "withdrawn"])
        self.assertNotIn("raw", events[0])
        with self.assertRaises(ValueError):
            handoff(self.root, dict(x, title="conflict"))

    def test_handoff_cutoff_and_replanning(self):
        self.index["handoffs"] = [fact(1, stage="main"),
                                  fact(1, stage="withdrawn", at="2026-12-24T10:00:00+08:00")]
        self.day.update(facts=[fact(1)], plans=[plan(1)])
        result = daily(self.index, self.day)
        self.assertEqual(result["ux"], ["sample-1"])
        self.assertEqual(result["next"], [])
        self.day["plans"][0]["followup"] = "QA"
        self.assertEqual(daily(self.index, self.day)["next"], ["sample-1"])
        self.week.update(cutoff="2026-12-25T10:00:00+08:00", facts=[fact(1)])
        self.assertEqual(weekly(self.index, self.week)["review"], ["sample-1"])

    def test_mandatory_and_pending_stay_visible_to_reviewer(self):
        self.decisions["deferred"] = [dict(id="missing", target=START)]
        self.week["facts"] = [fact(i, must=True) for i in range(1, 10)]
        result = weekly(self.index, self.week)
        self.assertEqual(len(result["select"]), 9)
        self.assertEqual(result["review"], ["missing"])
        self.assertIsNone(result["forecast"]["1"]["nextWithCarry"])
        self.assertEqual(result["defer"], [])

    def test_deferred_in_plan_or_manifest_is_blocked(self):
        self.decisions["deferred"] = [fact(3, target="2026-12-30")]
        self.decisions["selected"][START] = [fact(1)]
        folder = self.root / "preview"
        report = dict(cycle=dict(startsAt=START), items=[fact(1)])
        save(folder / "report-manifest.json", report)
        for name in ("report.md", "report.html", "delivery.json", "email-draft.html"):
            save(folder / name, {})
        self.assertEqual(check_report(self.index, folder)["items"], 1)
        save(folder / "delivery.json", {"plan":"ENG-3"})
        with self.assertRaises(ValueError):
            check_report(self.index, folder)
        save(folder / "delivery.json", {})
        report["items"].append(fact(3))
        save(folder / "report-manifest.json", report)
        with self.assertRaises(ValueError):
            check_report(self.index, folder)


if __name__ == "__main__":
    unittest.main()
