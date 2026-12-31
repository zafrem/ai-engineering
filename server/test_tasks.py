import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

import rules
import tasks


class Rules(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def write(self, name, text, base=None):
        path = os.path.join(base or self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_defaults_and_overrides(self):
        ids = [r["id"] for r in rules.load(self.tmp, "p")]
        self.assertIn("new-function-needs-test", ids)
        self.write("rules.yaml", "rules:\n  - {id: evidence, disabled: true}\n")
        self.write("rules/p.yaml", "rules:\n  - {id: lint, check: command, run: 'true'}\n")
        got = {r["id"]: r for r in rules.load(self.tmp, "p")}
        self.assertNotIn("evidence", got)
        self.assertEqual(got["lint"]["on_fail"], "redo")
        self.write("rules.yaml", "rules:\n  - {id: bad}\n")
        self.assertRaises(ValueError, rules.load, self.tmp, "p")

    def test_public_functions(self):
        source = "def a():\n    def inner(): pass\ndef _b(): pass\nclass C:\n    def d(self): pass\nif x:\n    def e(): pass\n"
        self.assertEqual(rules.functions(source), {"a", "C.d", "e"})

    def test_verifier_is_told_what_the_server_checked(self):
        rule_list = [{"id": "team", "title": "Team check", "check": "command"}, {"id": "s", "guide": "Keep style"}]
        text = rules.guides(rule_list, [{"id": "team", "passed": True}])
        self.assertIn("Team check (checked by the server: passed)", text)
        self.assertNotIn("Keep style (", text)

    def test_new_function_without_a_test_is_reported(self):
        repo = os.path.join(self.tmp, "repo")
        subprocess.run(["git", "init", "-q", repo], check=True)
        self.write("app.py", "def covered():\n    pass\ndef alone():\n    pass\n", repo)
        self.write("test_app.py", "import app\ndef test_covered():\n    app.covered()\n", repo)
        change = {"base": "4b825dc642cb6eb9a060e54bf8d69288fbee4904", "files": ["app.py", "test_app.py"],
                  "evidence": "", "evidence_problem": "no evidence"}
        rule_list = [r for r in rules.load(self.tmp) if r["id"] == "new-function-needs-test"]
        result = rules.evaluate(rule_list, repo, change, None, None)[0]
        self.assertFalse(result["passed"])
        self.assertIn("alone", result["detail"])
        self.assertNotIn(": covered", result["detail"])


class Agent:
    """Stands in for claude or agy: answers by the kind of prompt and edits files like a writer would."""

    def __init__(self, script, agent, cwd, mode):
        self.script, self.agent, self.cwd, self.mode = script, agent, cwd, mode
        self.state, self.messages, self.lock = "idle", [], threading.Lock()

    def send(self, text):
        self.messages += [{"role": "you", "text": text}, {"role": "agent", "text": self.script(self.cwd, text)}]
        return True

    def stop(self):
        self.state = "exited"


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = os.path.join(self.tmp, "repo")
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.add_test = True
        self.prompts = []
        self.tasks = tasks.Tasks(os.path.join(self.tmp, "home"), lambda a, c, m: Agent(self.agent, a, c, m),
                                 lambda pid: ({"id": pid, "test": "true"}, self.repo), env=dict(os.environ))

    def put(self, name, text):
        os.makedirs(os.path.dirname(os.path.join(self.repo, name)), exist_ok=True)
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(text)

    def agent(self, cwd, prompt):
        self.prompts.append(prompt)
        if prompt.startswith("You are preparing"):
            return "clear\nSTATUS: READY" if "Owner's answer" in prompt else "Which greeting?\nSTATUS: QUESTIONS"
        if prompt.startswith("Plan this task"):
            return "Add hello() with a test."
        if prompt.startswith("Do this task now"):
            self.put("app.py", "def hello():\n    return 'hi'\n")
            if self.add_test or "Verification failed" in prompt:
                self.put("test_app.py", "from app import hello\n")
            self.put(".evidence/.gitignore", "*\n")
            time.sleep(0.01)
            self.put(".evidence/evidence.json", json.dumps({"goal": "g", "claims": [{"claim": "c"}], "not_verified": []}))
            return "done"
        return "CLAIM 1: CONFIRMED\nVERDICT: PASS"

    def wait(self, tid, waiting):
        end = time.time() + 20
        while time.time() < end:
            t = self.tasks.view(tid)
            if t["status"] != "running":
                self.assertEqual((t["waiting"], t["status"] == "done"), (waiting, waiting == ""), t["reason"])
                return t
            time.sleep(0.02)
        self.fail("still running")

    def to_start(self, **kw):
        tid = self.tasks.create("p", "Greet", "add a greeting", **kw)
        self.tasks.act(tid, "begin")
        return tid

    def test_all_stages_stop_only_for_the_owner(self):
        tid = self.to_start()
        self.wait(tid, "answers")
        self.tasks.act(tid, "answer", "say hi")
        t = self.wait(tid, "start")
        self.assertFalse(os.path.exists(os.path.join(self.repo, "app.py")))   # nothing before approval
        self.assertRaises(ValueError, self.tasks.act, tid, "start", "", "stale")
        self.tasks.act(tid, "start", version=self.tasks.plan_version(t))
        t = self.wait(tid, "review")
        self.assertEqual(t["check"]["outcome"], "pass")
        self.tasks.act(tid, "approve", version=t["check"]["version"])
        t = self.wait(tid, "qa")
        self.tasks.act(tid, "qa_pass")
        t = self.wait(tid, "")
        self.assertEqual(t["stage"], "done")
        self.assertIn("nothing was committed", t["history"][-1]["text"])

    def test_a_broken_rule_goes_back_to_the_writer(self):
        self.add_test = False
        tid = self.to_start(quick=True)
        t = self.wait(tid, "start")
        self.tasks.act(tid, "start", version=self.tasks.plan_version(t))
        t = self.wait(tid, "review")
        self.assertEqual(t["tries"], 2)
        self.assertTrue(any("no test for app.py: hello" in p for p in self.prompts))

    def test_an_interrupted_run_does_not_use_up_an_attempt(self):
        tid = self.to_start(quick=True)
        t = self.wait(tid, "start")
        work, script = [], self.agent
        def crash_once(cwd, prompt):
            if prompt.startswith("Do this task now") and not work:
                work.append(1)
                raise RuntimeError("boom")
            return script(cwd, prompt)
        self.agent = crash_once
        self.tasks.act(tid, "start", version=self.tasks.plan_version(t))
        self.wait(tid, "retry")
        self.tasks.act(tid, "retry")
        self.assertEqual(self.wait(tid, "review")["tries"], 1)

    def test_change_after_review_is_not_approved_and_one_task_per_folder(self):
        tid = self.to_start(quick=True)
        t = self.wait(tid, "start")
        self.tasks.act(tid, "start", version=self.tasks.plan_version(t))
        t = self.wait(tid, "review")
        other = self.tasks.create("p", "Other", "x", quick=True)
        self.assertRaises(ValueError, self.tasks.act, other, "begin")
        self.put("app.py", "def hello():\n    return 'changed'\n")
        self.tasks.act(tid, "approve", version=t["check"]["version"])
        t = self.wait(tid, "help")                       # old evidence no longer covers the files
        self.assertEqual(t["approved"], "")
        self.tasks.act(tid, "cancel")
        self.tasks.act(other, "begin")
        self.wait(other, "start")


if __name__ == "__main__":
    unittest.main()
