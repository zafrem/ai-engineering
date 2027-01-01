import tempfile
import unittest
from unittest import mock

import relay
import status
import tasks
from test_server import DATA, project


class Snapshot(unittest.TestCase):
    def test_only_fr50_fields(self):
        snap = status.Board(lambda: [project(), project("b", status="on_hold")], lambda repo: DATA).snapshot()
        s = relay.snapshot_of(snap)
        self.assertEqual([p["id"] for p in s["projects"]], ["a"])
        self.assertEqual(set(s["projects"][0]["tasks"][0]), {"id", "stage", "list", "progress", "short"})
        self.assertNotIn("github.com", str(s))
        stages = {t["id"]: t["stage"] for t in s["projects"][0]["tasks"]}
        self.assertEqual([stages[f"a:pr-{n}"] for n in range(1, 6)],
                         ["ready", "draft", "ci_failed", "ready", "changes_asked"])

    def test_dashboard_tasks_are_sent_without_their_content(self):
        home = tempfile.mkdtemp()
        work = tasks.Tasks(home, None, lambda pid: ({"id": pid}, home))
        first = work.create("a", "Fix login", "secret goal text")
        work.items[work.create("a", "Old", "x")].update(stage="done", status="done", waiting="")
        work.items[first].update(stage="planning", waiting="start")
        work._save(work.items[first])
        for t in work.items.values():
            work._save(t)
        work.create("a", "Next idea", "x")
        staged = relay.staged_tasks(home)
        got = {t["short"]: (t["stage"], t["list"], t["progress"]) for t in staged["a"]}
        self.assertEqual(got, {"Fix login": ("planning", "pending_approval", "plan to approve"),
                               "Next idea": ("backlog", "todo", "waiting for Begin")})
        s = relay.snapshot_of(status.Board(lambda: [project()], lambda repo: DATA).snapshot(), staged=staged)
        self.assertIn("Fix login", str(s))
        self.assertNotIn("secret goal", str(s))
        self.assertEqual(set(s["projects"][0]["tasks"][0]), {"id", "stage", "list", "progress", "short"})

    def test_orders_are_only_filed_in_the_backlog(self):
        home = tempfile.mkdtemp()

        def project_of(pid):
            if pid != "app":
                raise ValueError("the project needs a folder inside the agent folder")
            return {"id": pid}, home

        work = tasks.Tasks(home, None, project_of)          # no session maker: starting anything would fail
        orders = [{"id": "ord-1", "project": "app", "text": "Fix login\nKeep the session", "device": "phone"},
                  {"id": "ord-2", "project": "gone", "text": "x", "device": "phone"}]
        removed = []

        def call(url, token, method, path, body=None):
            if method == "GET":
                return {"orders": orders}
            removed.append(path)

        with mock.patch.object(relay, "call", call):
            relay.take_orders(work, "u", "t")
            relay.take_orders(work, "u", "t")                # as if the delete had failed
        self.assertEqual(len(work.items), 1)
        t = next(iter(work.items.values()))
        self.assertEqual((t["title"], t["stage"], t["waiting"]), ("Fix login", "backlog", "begin"))
        self.assertIn("phone", t["history"][0]["text"])
        self.assertEqual(set(removed), {"/api/orders?id=ord-1"})

    def test_failed_first_read_is_marked_out_of_date(self):
        def fetch(repo):
            raise RuntimeError("offline")

        self.assertEqual(relay.snapshot_of(status.Board(lambda: [project()], fetch).snapshot())["updated_at"], 0)

    def test_https_is_required(self):
        with self.assertRaises(SystemExit):
            relay.check_url("http://example.vercel.app")


if __name__ == "__main__":
    unittest.main()
