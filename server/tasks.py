"""Tasks and their stages (SRS FR-71 to FR-76). The server moves a task forward; agents never do.

Backlog -> Curating -> Planning -> [owner starts] -> Executing -> AI Verify -> [owner reviews]
-> QA Verify -> Deploying -> Done.  Nothing here commits, pushes or deploys.
"""
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time

import qa
import rules as coding_rules

STAGES = ("backlog", "curating", "planning", "executing", "ai_verify", "review", "qa_verify", "deploying", "done")
MAX_TRIES = 3
STEP_TIMEOUT = 1200

NO_COMMANDS = """

You cannot run shell commands here, and one attempt can end your turn: do not try. Use your file tools to
list, read and edit files. The server runs the tests."""

CURATE = """You are preparing a task before any work starts. Read the project if needed. Do not change files.
Is the goal and the definition of done clear enough to do the work without guessing?
If yes, restate them briefly and end with the line "STATUS: READY".
If not, ask only the questions that would change what gets built, and end with the line "STATUS: QUESTIONS".

{task}"""

PLAN = """Plan this task. Do not change any file. Answer with the plan as your reply, do not write it to a file.
Say what you will change, how, the risks, and how it will be tested.

{task}"""

EXECUTE = """Do this task now, following the approved plan. Do not commit, push or deploy.

{task}

Approved plan:
{plan}

Coding rules you must follow (they are checked after you finish):
{rules}
{feedback}"""


class Tasks:
    def __init__(self, home, make_session, project_of, env=None, timeout=STEP_TIMEOUT):
        """make_session(agent, folder, mode); project_of(id) -> (project dict, folder)."""
        self.home, self.dir = home, os.path.join(home, "tasks")
        self.make_session, self.project_of, self.env, self.timeout = make_session, project_of, env, timeout
        self.lock = threading.RLock()
        self.writers = {}                                # task id -> the writing agent's session
        self.live = {}                                   # task id -> sessions to stop on request
        self.items = {}
        if os.path.isdir(self.dir):
            for name in os.listdir(self.dir):
                if name.endswith(".json"):
                    with open(os.path.join(self.dir, name), encoding="utf-8") as f:
                        t = json.load(f)
                    if t["status"] == "running":         # the server stopped in the middle (NFR-06)
                        t.update(status="waiting", waiting="retry", reason="interrupted: the server restarted")
                    self.items[t["id"]] = t

    # ---------------- storage ----------------
    def _save(self, t):
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.dir, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(t, f, ensure_ascii=False, indent=1)
        os.replace(tmp, os.path.join(self.dir, t["id"] + ".json"))

    def _log(self, t, actor, text, **data):
        with self.lock:
            t["history"].append({"at": int(time.time()), "stage": t["stage"], "actor": actor, "text": text[:20000], **data})
            del t["history"][:-200]
            t["version"] += 1
            self._save(t)

    def _to(self, t, stage, status, waiting="", reason=""):
        with self.lock:
            t.update(stage=stage, status=status, waiting=waiting, reason=reason[:2000])
            t["version"] += 1
            self._save(t)

    def list(self):
        keys = ("id", "project", "title", "stage", "status", "waiting", "reason", "version")
        return [{k: t[k] for k in keys} for t in sorted(self.items.values(), key=lambda t: -t["created"])]

    def view(self, tid):
        with self.lock:
            return json.loads(json.dumps(self.items[tid]))

    def create(self, project, title, goal, done="", agent="claude", verifier="claude", quick=False,
               order="", source=""):
        self.project_of(project)                         # fails if the project has no usable folder
        title, goal = str(title).strip(), str(goal).strip()
        if not title or not goal or agent not in ("claude", "agy") or verifier not in ("claude", "agy"):
            raise ValueError("a task needs a title and a goal")
        t = {"id": secrets.token_hex(4), "project": project, "title": title[:120], "goal": goal[:4000],
             "done": str(done).strip()[:2000], "agent": agent, "verifier": verifier, "quick": bool(quick),
             "stage": "backlog", "status": "waiting", "waiting": "begin", "reason": "", "plan": "", "answers": [],
             "tries": 0, "approved": "", "check": None, "history": [], "version": 0, "created": int(time.time()), "order": order}
        with self.lock:
            self.items[t["id"]] = t
        self._log(t, "owner", source or "created")
        return t["id"]

    # ---------------- what the owner can do ----------------
    def act(self, tid, action, note="", version=""):
        with self.lock:
            t = self.items[tid]
            note = str(note).strip()[:4000]
            if action == "stop":
                if t["status"] != "running":
                    raise ValueError("nothing is running")
                t["stop"] = True
                for s in self.live.get(tid, []):
                    s.stop()
                return
            if t["status"] != "waiting":
                raise ValueError(f"the task is {t['status']}")
            if action == "cancel":                       # files the agent changed stay as they are
                self._log(t, "owner", "cancelled" + (f": {note}" if note else ""))
                t["cancelled"] = True
                self._to(t, "done", "done", reason="cancelled")
                w = self.writers.pop(tid, None)
                if w:
                    w.stop()
                return
            w = t["waiting"]
            if action == "begin" and w == "begin":
                self._busy(t)
                return self._go(t, self._plan_gate if t["quick"] else self._curate)
            if action == "answer" and w == "answers" and note:
                t["answers"].append(note)
                self._log(t, "owner", note)
                return self._go(t, self._curate)
            if action == "start" and w == "start":
                if version != self.plan_version(t):
                    raise ValueError("the plan changed; read it again")
                self._busy(t)
                self._log(t, "owner", "start approved", plan_version=version)
                t["tries"] = 0
                return self._go(t, self._execute)
            if action == "replan" and w == "start" and note:
                t["answers"].append("About the plan: " + note)
                self._log(t, "owner", note)
                return self._go(t, self._plan)
            if action == "rework" and w in ("help", "review", "qa") and note:
                self._log(t, "owner", "sent back: " + note)
                t.update(tries=0, approved="")
                return self._go(t, self._execute, "The owner sent the work back:\n" + note)
            if action == "recheck" and w in ("help", "review", "qa"):
                self._log(t, "owner", "asked to verify again")
                return self._go(t, self._verify)
            if action == "approve" and w in ("review", "help") and t["check"]:
                if w == "help" and not note:
                    raise ValueError("say why you accept work that did not pass")
                current = qa.changes(self.project_of(t["project"])[1])["version"]
                if version != t["check"]["version"] or current != t["check"]["version"]:
                    self._log(t, "server", "the files changed after verification")
                    return self._go(t, self._verify)
                t["approved"] = current
                self._to(t, "review", "waiting", "review")
                self._log(t, "owner", "approved" + (f": {note}" if note else ""), code_version=current)
                return self._go(t, self._qa)
            if action == "qa_pass" and w == "qa":
                current = qa.changes(self.project_of(t["project"])[1])["version"]
                if current != t["approved"]:
                    self._log(t, "server", "the files changed after your approval")
                    return self._go(t, self._verify)
                self._log(t, "owner", "QA passed" + (f": {note}" if note else ""))
                return self._go(t, self._deploy)
            if action == "retry" and w == "retry":
                step = {"curating": self._curate, "planning": self._plan, "executing": self._execute,
                        "ai_verify": self._verify, "qa_verify": self._qa}.get(t["stage"], self._plan)
                t["tries"] = 0                           # a stop or a crash is not a failed attempt
                return self._go(t, step)
            raise ValueError("that is not possible at this step")

    def plan_version(self, t):
        return hashlib.sha256(t["plan"].encode()).hexdigest()[:16]

    def _busy(self, t):
        """One task at a time may work in a folder: their changes could not be told apart."""
        folder = self.project_of(t["project"])[1]
        for other in self.items.values():
            if other["id"] != t["id"] and other["stage"] in ("executing", "ai_verify", "review", "qa_verify") \
                    and self.project_of(other["project"])[1] == folder:
                raise ValueError(f"finish \"{other['title']}\" first: one task at a time per folder")

    # ---------------- steps ----------------
    def _go(self, t, step, *args):
        t.update(status="running", waiting="", reason="", stop=False)
        self._save(t)

        def run():
            try:
                step(t, *args)
            except Exception as ex:
                why = "stopped by you" if t.get("stop") else str(ex)[:500]
                self._to(t, t["stage"], "waiting", "retry", why)
                self._log(t, "server", why)
            finally:
                for s in self.live.pop(t["id"], []):
                    if s is not self.writers.get(t["id"]):
                        s.stop()

        threading.Thread(target=run, daemon=True).start()

    def _ask(self, t, session, prompt):
        """Sends one message and returns the agent's reply."""
        self.live.setdefault(t["id"], []).append(session)
        before = len(session.messages)
        if t.get("stop") or not session.send(prompt + NO_COMMANDS):
            raise RuntimeError("the agent did not start")
        end = time.time() + self.timeout
        while session.state == "working" and time.time() < end:
            time.sleep(0.3)
        with session.lock:
            reply = session.messages[before:]
            state = session.state
        if t.get("stop"):
            raise RuntimeError("stopped by you")
        if state != "idle":
            raise RuntimeError("the agent did not finish: " + " ".join(m["text"] for m in reply if m["role"] == "notice")[-300:])
        text = "\n\n".join(m["text"] for m in reply if m["role"] == "agent")
        if not text:
            raise RuntimeError("the agent gave no answer: " + " ".join(m["text"] for m in reply if m["role"] == "notice")[-300:])
        return text

    def _brief(self, t):
        lines = [f"Task: {t['title']}", f"Goal: {t['goal']}"]
        if t["done"]:
            lines.append(f"Done when: {t['done']}")
        lines += [f"Owner's answer: {a}" for a in t["answers"]]
        return "\n".join(lines)

    def _curate(self, t):
        self._to(t, "curating", "running")
        folder = self.project_of(t["project"])[1]
        text = self._ask(t, self.make_session(t["agent"], folder, "plan"), CURATE.format(task=self._brief(t)))
        self._log(t, t["agent"], text)
        if re.findall(r"STATUS:\s*(READY|QUESTIONS)", text)[-1:] != ["READY"]:
            return self._to(t, "curating", "waiting", "answers", "the agent has questions")
        self._plan(t)

    def _plan(self, t):
        self._to(t, "planning", "running")
        folder = self.project_of(t["project"])[1]
        t["plan"] = self._ask(t, self.make_session(t["agent"], folder, "plan"), PLAN.format(task=self._brief(t)))
        self._log(t, t["agent"], t["plan"])
        self._plan_gate(t)

    def _plan_gate(self, t):
        folder = self.project_of(t["project"])[1]
        t["plan"] = t["plan"] or f"Small task, no separate plan. {t['goal']}"
        already = qa.changes(folder)["files"]            # also checks that it is a git repository
        note = ""
        if already:                                      # in the reason, so the plan stays the open entry
            note = (f". {len(already)} files were already changed and will be verified with this task: "
                    + ", ".join(already[:20]))
        self._to(t, "planning", "waiting", "start", "read the plan and approve the start" + note)

    def _execute(self, t, feedback=""):
        self._to(t, "executing", "running")
        project, folder = self.project_of(t["project"])
        rule_list = coding_rules.load(self.home, t["project"])
        writer = self.writers.get(t["id"])
        if not writer or writer.state != "idle" or writer.cwd != folder:
            writer = self.writers[t["id"]] = self.make_session(t["agent"], folder, "edit")
        t["tries"] += 1
        text = self._ask(t, writer, EXECUTE.format(task=self._brief(t), plan=t["plan"], rules=coding_rules.guides(rule_list),
                                                  feedback="\n" + feedback if feedback else ""))
        self._log(t, t["agent"], text, attempt=t["tries"])
        self._verify(t)

    def _verify(self, t):
        self._to(t, "ai_verify", "running")
        project, folder = self.project_of(t["project"])
        change = qa.changes(folder)
        if not change["files"]:
            return self._to(t, "ai_verify", "waiting", "help", "the agent changed no files")

        def verifier(agent, cwd, mode):
            s = self.make_session(agent, cwd, mode)
            self.live.setdefault(t["id"], []).append(s)
            return s

        check = {"version": change["version"], "files": change["files"], "skipped": change["skipped"],
                 "truncated": change["truncated"], "evidence": change["evidence"],
                 "evidence_problem": change["evidence_problem"]}
        goal = f"{t['title']}: {t['goal']}" + (f"\nDone when: {t['done']}" if t["done"] else "")
        goal += "".join(f"\n{a}" for a in t["answers"])
        qa.verify(check, folder, t["verifier"], project["test"], goal, change, verifier,
                  coding_rules.load(self.home, t["project"]), self.env)
        if t.get("stop"):
            raise RuntimeError("stopped by you")
        t["check"], t["approved"] = check, ""
        self._log(t, "server", f"{check['outcome']}: {check['reason'] or 'all checks passed'}", check=check)
        if check["outcome"] == "pass":
            return self._to(t, "review", "waiting", "review", "verified; waiting for your review")
        if check["outcome"] == "redo" and t["tries"] < MAX_TRIES:
            failed = [f"Rule \"{r['title']}\": {r['detail']}" for r in check["rules"] if not r["passed"]]
            if check["tests"] and not check["tests"]["passed"]:
                failed.append("Test output:\n" + check["tests"]["output"][-4000:])
            if check["review"]:
                failed.append("Verifier:\n" + check["review"]["text"][-8000:])
            return self._execute(t, "Verification failed. Fix these, then rewrite the evidence:\n" + "\n\n".join(failed))
        why = check["reason"] if check["outcome"] == "human" else f"still failing after {MAX_TRIES} tries: {check['reason']}"
        self._to(t, "ai_verify", "waiting", "help", why)

    def _qa(self, t):
        self._to(t, "qa_verify", "running")
        folder = self.project_of(t["project"])[1]
        rule_list = coding_rules.load(self.home, t["project"])
        checked = coding_rules.evaluate(rule_list, folder, qa.changes(folder), None,
                                        lambda c: qa.run_tests(folder, c, self.env), stage="qa_verify")
        if not checked:
            return self._to(t, "qa_verify", "waiting", "qa", "try it yourself: no automatic QA rule for this project")
        self._log(t, "server", "QA " + ("passed" if all(r["passed"] for r in checked) else "failed"), rules=checked)
        if not all(r["passed"] for r in checked):
            return self._to(t, "qa_verify", "waiting", "qa", "automatic QA failed")
        if qa.changes(folder)["version"] != t["approved"]:
            return self._verify(t)
        self._deploy(t)

    def _deploy(self, t):
        self._to(t, "deploying", "running")
        self._log(t, "server", "no deployment target is set up: nothing was committed or deployed")
        self._to(t, "done", "done")
        w = self.writers.pop(t["id"], None)
        if w:
            w.stop()

    def stop_all(self):
        for sessions in list(self.live.values()):
            for s in list(sessions):
                s.stop()
        for s in list(self.writers.values()):
            s.stop()
