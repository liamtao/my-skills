from unittest import TestCase
from unittest.mock import patch
import linear_tasks as lt


class LinearReadTest(TestCase):
    def test_poster_start_uses_explicit_unique_valid_date(self):
        item = dict(title="Create Easter greeting poster and copy",dueDate="2027-03-25")
        for text in ("* Start preparation: 2027-03-21", "* 开始准备：2027-03-21"):
            self.assertEqual(lt.preparation_start(dict(item,description=text)), "2027-03-21")
        for text in ("", "开始准备：2027-02-30", "Start preparation: 2027-03-21\n开始准备：2027-03-22"):
            self.assertIsNone(lt.preparation_start(dict(item,description=text)))
        self.assertIsNone(lt.preparation_start(dict(title="Release",description="开始准备：2027-03-21")))

    @patch("linear_tasks.query")
    def test_pages_without_cap(self, query):
        meta = dict(workspaceId=lt.WORKSPACE)
        query.side_effect = [dict(issues=[1], meta=dict(meta,hasMore=True,nextCursor="abc")),
                             dict(issues=[2],meta=meta)]
        self.assertEqual(list(lt.issues("--assignee","me")), [1,2])
        self.assertIn("--cursor",query.call_args.args)
        query.side_effect = [dict(issues=[], meta=meta, truncated=True)]
        with self.assertRaises(ValueError):
            list(lt.issues())

    @patch("linear_tasks.query")
    def test_recursive_and_partial(self, query):
        meta = dict(sections=dict(children=dict(capReached=False)))
        query.side_effect = [dict(meta=meta,children=[dict(identifier="X",children=[
            dict(identifier="Y",mayHaveMore=True)])]),
            dict(meta=meta,children=[dict(identifier="Z")])]
        self.assertEqual(lt.descendants("R"), {"R","X","Y","Z"})
        query.side_effect = [dict(meta=dict(sections=dict(children=dict(capReached=True))), children=[])]
        with self.assertRaises(ValueError):
            lt.descendants("R")

    @patch("linear_tasks.query")
    def test_only_eligible_leaves(self, query):
        def row(n,state="Todo"):
            return dict(identifier=n,id=n,state=dict(name=state),assignee=dict(id=lt.OWNER),title=n,
                        description="private",createdAt="2026-12-01T00:00:00Z")
        def run(action, key, *args):
            if action=="list-issues":
                return dict(issues=[row("ENG-1"),row("ENG-1"),row("ENG-2"),row("ENG-3","In Review"),
                                    row("ENG-4"),row("ENG-5","Backlog"),row("ENG-1161")],
                            meta=dict(workspaceId=lt.WORKSPACE))
            return dict(issue=row(key, "Backlog" if key=="ENG-5" else "Todo"),
                        children=[row("ENG-2")] if key=="ENG-1145" else [row("ENG-6")] if key=="ENG-4" else [],
                        meta=dict(sections=dict(children=dict(capReached=False,mayHaveMore=False))))
        query.side_effect=run
        result=lt.fetch()
        self.assertEqual([x["issue"] for x in result["tasks"]],["ENG-1","ENG-5"])
        self.assertNotIn("private",str(result))
