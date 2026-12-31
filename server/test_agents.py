import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import agents

FAKE = r'''
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    text = m["message"]["content"]
    if "type" in m:
        print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "echo " + text}]}}))
        print(json.dumps({"type": "result", "is_error": False}), flush=True)
    else:
        for d in ("echo ", text):
            print(json.dumps({"event": "step_update", "step_update": {"step_index": 1, "step_type": "agent_response", "text_delta": d}}))
        print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "echo " + text}}), flush=True)
'''


def fake(agent, cwd, mode):
    return agents.Session(agent, cwd, mode, argv=[sys.executable, "-c", FAKE])


class Agents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = os.path.join(os.path.realpath(tmp.name), "app")
        os.mkdir(self.work)
        self.manager = agents.Manager(tmp.name, factory=fake)
        self.addCleanup(self.manager.stop_all)

    def wait(self, s):
        for _ in range(100):
            if s.state != "working":
                return
            time.sleep(0.05)

    def test_two_turns_with_each_format(self):
        for name in agents.AGENTS:
            s = self.manager.start(name, self.work, "plan")
            for text in ("one", "two"):
                self.assertTrue(s.send(text))
                self.wait(s)
            self.assertEqual([m["text"] for m in s.messages], ["one", "echo one", "two", "echo two"], name)
            s.stop()

    def test_folder_outside_root_and_bad_mode_are_refused(self):
        for cwd, mode in (("/", "plan"), (self.work + "/../..", "plan"), (self.work, "skip")):
            with self.assertRaises(ValueError):
                self.manager.start("claude", cwd, mode)

    def test_only_editing_agents_get_the_evidence_rules(self):
        for mode, expected in (("edit", True), ("plan", False)):
            s = self.manager.start("claude", self.work, mode)
            s.send("do it")
            self.wait(s)
            self.assertEqual("evidence.json" in s.messages[-1]["text"], expected, mode)
            self.assertEqual(s.messages[0]["text"], "do it")
            s.stop()

    def test_verifier_is_isolated_and_cannot_be_started_from_the_page(self):
        cmd = agents.command("claude", "verify")
        for flag in ("--safe-mode", "--no-session-persistence", "--tools"):
            self.assertIn(flag, cmd)
        with self.assertRaises(ValueError):
            self.manager.start("claude", self.work, "verify")

    def test_no_command_skips_permissions(self):
        for name in agents.AGENTS:
            for mode in agents.MODES:
                self.assertNotIn("dangerously", " ".join(agents.command(name, mode)))

    def test_http_needs_token_and_local_host(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), agents.make_handler(self.manager, "secret"))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/api/sessions"
        body = json.dumps({"agent": "claude", "cwd": self.work}).encode()

        def post(headers):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers)) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code

        good = {"Authorization": "Bearer secret"}
        self.assertEqual(post({}), 401)
        self.assertEqual(post({**good, "Host": "evil.example"}), 401)
        self.assertEqual(post(good), 201)


if __name__ == "__main__":
    unittest.main()


class Dashboard(unittest.TestCase):
    def test_add_and_list_projects(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "projects.yaml")
            board = agents.status.Board(lambda: agents.projects.load(path), lambda repo: None)
            server = ThreadingHTTPServer(("127.0.0.1", 0),
                                         agents.make_handler(agents.Manager(d, factory=fake), "s", board, path))
            threading.Thread(target=server.serve_forever, daemon=True).start()

            def call(body=None):
                req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/api/projects",
                                             data=body and json.dumps(body).encode(),
                                             headers={"Authorization": "Bearer s"})
                try:
                    with urllib.request.urlopen(req) as r:
                        return r.status, json.load(r)
                except urllib.error.HTTPError as e:
                    return e.code, json.load(e)

            try:
                self.assertEqual(call({"id": "a", "next": "Ship"})[0], 200)
                self.assertEqual(call({"id": "Bad Id"})[0], 400)
                self.assertEqual(call({"id": "a", "status": "on_hold"})[0], 200)
                os.mkdir(os.path.join(d, "code"))
                self.assertEqual(call({"id": "a", "path": os.path.join(d, "code")})[0], 200)
                self.assertEqual(call()[1]["projects"][0]["folder"], os.path.join(os.path.realpath(d), "code"))
                self.assertEqual(call({"id": "a", "path": "/"})[0], 200)
                self.assertEqual(call()[1]["projects"][0]["folder"], "")     # outside the agent folder
                p = call()[1]["projects"][0]
                self.assertEqual((p["status"], p["tasks"][0]["title"]), ("on_hold", "Ship"))
            finally:
                server.shutdown()
                server.server_close()


class Page(unittest.TestCase):
    def test_every_button_has_an_action(self):
        import re
        with open(os.path.join(agents.HERE, "agents.html"), encoding="utf-8") as f:
            page = f.read()
        ids = re.findall(r'<button[^>]*\bid="([^"]+)"', page)
        self.assertIn("check-run", ids)
        missing = [i for i in ids if f"$('{i}').onclick" not in page]
        self.assertEqual(missing, [])
