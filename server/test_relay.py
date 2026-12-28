import unittest

import relay
import status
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

    def test_failed_first_read_is_marked_out_of_date(self):
        def fetch(repo):
            raise RuntimeError("offline")

        self.assertEqual(relay.snapshot_of(status.Board(lambda: [project()], fetch).snapshot())["updated_at"], 0)

    def test_https_is_required(self):
        with self.assertRaises(SystemExit):
            relay.check_url("http://example.vercel.app")


if __name__ == "__main__":
    unittest.main()
