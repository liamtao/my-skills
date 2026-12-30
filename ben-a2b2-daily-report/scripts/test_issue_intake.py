"""No network or production data. Exercise the intake guard with a fake service."""
import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from issue_intake import BEN, PARENT, canonical_content_hash, identity, initialize, process


class Intake(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.sqlite3"
        self.queue_path = Path(tmp.name) / "queue.json"
        initialize(self.path)
        self.row = dict(
            findingId="F-0001",
            approvalVersion=1,
            benApproved=True,
            surface="portal-mobile",
            component="research",
            action="scroll",
            symptom="lost-position",
            title="Example",
            body="Example only",
            label="Bug",
            reproduced=True,
            evidenceChecked=True,
            localChecked=True,
            linearChecked=True,
            privacyChecked=True,
        )
        self._write_queue(self.row)
        self.issue = dict(
            id="00000000-0000-4000-8000-000000000001",
            identifier="ENG-0001",
            assignee=dict(id=BEN),
            state=dict(name="Backlog"),
            cycle=None,
        )
        self.call = Mock(side_effect=[self.issue, self.issue, [self.issue]])

    def _write_queue(self, row, status="approved", version=1, approved_at="2026-12-23T14:00:00+08:00",
                     content_hash=None, identity_override=None):
        key = identity_override or identity(row)
        digest = content_hash or canonical_content_hash(key, row["title"], row["body"], row["label"])
        payload = {
            "findings": [
                {
                    "findingId": row["findingId"],
                    "identity": key,
                    "review": {
                        "status": status,
                        "version": version,
                        "approvedAt": approved_at,
                        "contentHash": digest,
                    },
                }
            ]
        }
        self.queue_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def run_command(self, command="submit", **updates):
        return process(self.path, command, dict(self.row, **updates), self.call, queue_path=self.queue_path)

    def test_deleted_or_renamed_never_recreated(self):
        self.assertTrue(self.run_command()["verified"])
        args = self.call.call_args_list[0].args
        self.assertEqual(args[args.index("--parent") + 1], PARENT)
        self.assertEqual(args[args.index("--assignee") + 1], BEN)
        self.assertEqual(args[args.index("--state") + 1], "Backlog")
        # Later the remote ticket disappears. The next run has only the local receipt.
        self.call.side_effect = AssertionError("unexpected remote call")
        self.assertTrue(self.run_command(title="Different", body="Changed screenshot",
                                         surface="Portal_Mobile")["skipped"])
        self.assertTrue(self.run_command(symptom="resets-viewport")["skipped"])
        self.run_command("suppress")
        self.assertEqual(self.run_command()["state"], "suppressed")
        self.assertEqual(self.run_command("list")[0]["ref"], "ENG-0001")

    def test_unknown_write_remains_blocked(self):
        self.call.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_command()
        self.assertEqual(self.run_command()["state"], "pending")
        self.call.assert_called_once()
        self.call.side_effect = [self.issue]
        self.assertEqual(self.run_command("bind", ref="ENG-0001")["state"], "linked")
        self.assertTrue(self.run_command()["skipped"])

    def test_duplicate_while_first_request_in_flight(self):
        def service(action, *args, **kwargs):
            if action == "create":
                self.assertTrue(self.run_command()["skipped"])
            return [self.issue] if action == "list-issues" else self.issue
        self.call.side_effect = service
        self.assertTrue(self.run_command()["verified"])
        self.assertEqual(self.call.call_count, 3)

    def test_unverified_or_private_input_does_not_write(self):
        for change in [
            dict(linearChecked=False),
            dict(reproduced=False),
            dict(privacyChecked=False),
            dict(benApproved=False),
            dict(body="Internal /Users/example"),
            dict(body="Tested with private2 profile"),
            dict(body="Account ben+1@a2b2.ai"),
            dict(title="巡检 Bot"),
        ]:
            with self.assertRaises(ValueError):
                self.run_command(**change)
        self.assertEqual(self.run_command("list"), [])
        self.call.assert_not_called()

    def test_approval_gate_blocks_unapproved_or_mutated_content(self):
        # Content modified after Ben's review must fail closed.
        with self.assertRaises(ValueError):
            self.run_command(title="Mutated title after approval")
        # Version mismatch must fail closed.
        with self.assertRaises(ValueError):
            self.run_command(approvalVersion=2)
        # Deferred or pending review status must fail closed.
        self._write_queue(self.row, status="deferred")
        with self.assertRaises(ValueError):
            self.run_command()
        # Missing queue file must fail closed.
        self.queue_path.unlink()
        with self.assertRaises(ValueError):
            self.run_command()
        self.assertEqual(self.run_command("list"), [])
        self.call.assert_not_called()

    def test_lost_registry_fails_closed(self):
        self.path.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            self.run_command()
        self.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
