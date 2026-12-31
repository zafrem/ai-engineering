import os
import subprocess
import sys
import tempfile
import time
import unittest

import agents
import qa

REVIEWER = r'''
import json, sys
for line in sys.stdin:
    text = json.loads(line)["message"]["content"]
    verdict = "CHANGES" if "bug" in text.split("===== DIFF START =====")[1] else "PASS"
    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "seen\nVERDICT: " + verdict}]}}))
    print(json.dumps({"type": "result"}), flush=True)
'''


def reviewer(agent, cwd, mode):
    assert mode == "verify" and not os.listdir(cwd)      # an empty folder of its own
    return agents.Session("claude", cwd, mode, argv=[sys.executable, "-c", REVIEWER])


class Qa(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo, self.home = os.path.join(tmp.name, "repo"), os.path.join(tmp.name, "home")
        os.mkdir(self.repo)
        subprocess.run(["git", "-C", self.repo, "init", "-q"], check=True)
        self.write("a.py", "x = 1\n")                  # staged only: tests never need to commit
        subprocess.run(["git", "-C", self.repo, "add", "."], check=True)

    def write(self, name, text):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(text)

    def evidence(self):
        os.makedirs(os.path.join(self.repo, ".evidence"), exist_ok=True)
        self.write(".evidence/evidence.json", '{"claims": [{"claim": "x is 2"}]}')

    def check(self, command, evidence=True):
        if evidence:
            self.evidence()
        checks = qa.Checks(self.home, reviewer)
        checks.start("p", self.repo, "claude", command)
        for _ in range(200):
            if "p" not in checks.running:
                return checks.latest("p")
            time.sleep(0.05)
        self.fail("the check did not finish")

    def test_pass_needs_tests_and_review(self):
        self.write("a.py", "x = 2\n")
        self.assertTrue(self.check("true")["passed"])
        self.assertFalse(self.check("false")["passed"])
        self.assertFalse(self.check("")["passed"])
        self.assertEqual(self.check("false")["outcome"], "redo")
        os.remove(os.path.join(self.repo, ".evidence", "evidence.json"))
        r = self.check("true", evidence=False)
        self.assertEqual((r["outcome"], r["reason"]), ("human", "cannot check: no evidence file"))
        self.evidence()
        os.utime(os.path.join(self.repo, ".evidence", "evidence.json"), (1, 1))
        self.assertIn("older", self.check("true", evidence=False)["reason"])
        self.assertNotIn(".evidence", str(qa.changes(self.repo)["files"]))
        self.write("a.py", "x = 2  # bug\n")
        r = self.check("true")
        self.assertEqual((r["outcome"], r["review"]["verdict"]), ("human", "CHANGES"))

    def test_new_files_are_reviewed_and_secrets_withheld(self):
        self.write("new.py", "y = 1\n")
        self.write(".env", "KEY=topsecretvalue\n")
        c = qa.changes(self.repo)
        self.assertEqual((c["files"], c["skipped"]), (["a.py", "new.py"], [".env"]))
        self.assertNotIn("topsecretvalue", c["diff"])
        self.assertEqual(self.check("true")["review"]["verdict"], "INCOMPLETE")

    def test_change_during_check_does_not_pass(self):
        self.write("a.py", "x = 2\n")
        r = self.check("echo 'z = 3' >> a.py")
        self.assertEqual((r["changed_during_check"], r["passed"]), (True, False))

    def test_nothing_to_review(self):
        subprocess.run(["git", "-C", self.repo, "rm", "-q", "--cached", "a.py"], check=True)
        os.remove(os.path.join(self.repo, "a.py"))
        with self.assertRaises(ValueError):
            qa.Checks(self.home, reviewer).start("p", self.repo, "claude", "true")

    def test_timeout_stops_the_tests(self):
        r = qa.run_tests(self.repo, "sleep 30", timeout=1)
        self.assertEqual((r["passed"], r["code"]), (False, None))


if __name__ == "__main__":
    unittest.main()
