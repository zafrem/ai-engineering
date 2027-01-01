import datetime as dt
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import projects
import serve
import status
from devices import Devices


def pr(n, draft=False, ci="SUCCESS", review=None):
    return {"number": n, "title": f"PR {n}", "url": f"https://github.com/o/r/pull/{n}", "isDraft": draft,
            "updatedAt": "2026-12-20T00:00:00Z", "headRefOid": "a" * 40, "reviewDecision": review,
            "commits": {"nodes": [{"commit": {"statusCheckRollup": ci and {"state": ci}}}]}}


DATA = {"pullRequests": {"nodes": [pr(1), pr(2, draft=True), pr(3, ci="FAILURE"), pr(4, ci=None),
                                   pr(5, review="CHANGES_REQUESTED")]},
        "issues": {"nodes": [{"number": 9, "title": "Bug", "url": "https://github.com/o/r/issues/9",
                              "updatedAt": "2026-12-01T00:00:00Z"}]},
        "defaultBranchRef": None}


def project(pid="a", **kw):
    return projects.validate({"projects": [{"id": pid, "repo": "o/r", **kw}]})[0]


class Lists(unittest.TestCase):
    def test_mapping(self):
        got = {t["id"]: t["list"] for t in status.tasks_of(project(next="Ship"), DATA)}
        self.assertEqual(got, {"a:pr-1": "pending_approval", "a:pr-2": "in_progress", "a:pr-3": "in_progress",
                               "a:pr-4": "pending_approval", "a:pr-5": "in_progress",
                               "a:issue-9": "todo", "a:next": "todo"})

    def test_each_project_carries_its_last_activity_and_is_not_nagged_about(self):
        self.assertIsNone(status.last_activity(None))
        snap = status.Board(lambda: [project()], lambda repo: DATA).snapshot()
        self.assertEqual(snap[0]["last_activity"], status.last_activity(DATA))
        self.assertTrue(snap[0]["last_activity"])
        self.assertFalse([w for w in status.summary(snap)["warnings"] if "no activity" in w])

    def test_stale(self):
        day = lambda d: dt.datetime(2026, 12, d, tzinfo=dt.timezone.utc)
        self.assertFalse(status.is_stale(project(), DATA, day(28)))
        self.assertTrue(status.is_stale(project(), DATA, day(20) + dt.timedelta(days=14)))

    def test_limit_and_on_hold(self):
        ps = [project(i) for i in "abcd"] + [project("e", status="on_hold")]
        s = status.summary(status.Board(lambda: ps, lambda repo: DATA).snapshot())
        self.assertTrue(any("limit 3" in w for w in s["warnings"]))
        self.assertEqual(s["counts"]["todo"], 4)

    def test_failed_fetch_keeps_old_data(self):
        state = {"fail": False}

        def fetch(repo):
            if state["fail"]:
                raise RuntimeError("offline")
            return DATA

        board = status.Board(lambda: [project()], fetch, ttl=0)
        board.snapshot()
        state["fail"] = True
        p = board.snapshot()[0]
        self.assertEqual((p["error"], len(p["tasks"])), ("offline", 6))

    def test_path_is_shortened_and_checked(self):
        self.assertEqual(project(path=os.path.expanduser("~/x/"))["path"], "~/x")
        with self.assertRaises(ValueError):
            project(path="relative/dir")

    def test_bad_projects_are_rejected(self):
        for bad in ({"id": "A B"}, {"id": "a", "repo": "x"}, {"id": "a", "status": "paused"}):
            with self.assertRaises(ValueError):
                projects.validate({"projects": [bad]})


class Http(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.devices = Devices(tmp.name)
        board = status.Board(lambda: [project()], lambda repo: DATA)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), serve.make_handler(board, self.devices))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, token=None, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}",
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {token}"} if token else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_pair_read_revoke(self):
        self.assertEqual(self.call("/v1/summary")[0], 401)
        code = self.devices.pair("phone")
        status_code, reg = self.call("/v1/devices/register", body={"code": code})
        self.assertEqual(status_code, 201)
        self.assertEqual(self.call("/v1/devices/register", body={"code": code})[0], 400)   # one-time
        t = reg["token"]
        for path in ("/v1/summary", "/v1/projects", "/v1/projects/a/tasks", "/v1/approvals", "/v1/tasks/a:pr-1"):
            self.assertEqual(self.call(path, t)[0], 200, path)
        self.assertNotIn("path", self.call("/v1/projects", t)[1]["projects"][0])
        self.assertFalse(self.call("/v1/approvals", t)[1]["approvals"][0]["can_approve"])
        self.assertEqual(self.call("/v1/tasks/a:pr-1/command", t, body={"cmd": "approve"})[0], 405)
        self.devices.revoke(reg["device_id"])
        self.assertEqual(self.call("/v1/summary", t)[0], 401)

    def test_code_guessing_is_limited(self):
        for _ in range(5):
            self.call("/v1/devices/register", body={"code": "WRONG"})
        self.assertEqual(self.call("/v1/devices/register", body={"code": self.devices.pair("x")})[0], 429)


if __name__ == "__main__":
    unittest.main()
