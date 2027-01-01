#!/usr/bin/env python3
"""Local dashboard: projects, and chat with the agy and claude CLIs. It runs agents on this Mac, so it
listens on 127.0.0.1 only and needs a secret link. It is not connected to the relay.

  agents.py [--port 8771] [--root ~/github] [--no-open]
"""
import argparse
import json
import os
import secrets
import signal
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import github
import projects
import qa
import relay
import rules
import status
import tasks

HERE = os.path.dirname(os.path.abspath(__file__))
AGENTS = ("claude", "agy")
MODES = ("plan", "edit")                     # no mode that skips permission checks
MAX_SESSIONS = 4
MAX_MESSAGES = 500


def command(agent, mode):
    if mode == "verify":                        # no memory, project instructions, tools or saved session
        if agent == "claude":
            return ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                    "--safe-mode", "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
        return ["agy", "--input-format", "stream-json", "--output-format", "stream-json", "--mode", "plan",
                "--new-project", "--no-server", "--sandbox", "--disable-slash-commands",
                "--print-timeout", "0", "--print", ""]
    if agent == "claude":
        return ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--permission-mode", "plan" if mode == "plan" else "acceptEdits"]
    return ["agy", "--input-format", "stream-json", "--output-format", "stream-json",
            "--mode", "plan" if mode == "plan" else "accept-edits", "--print-timeout", "0", "--print", ""]


def user_line(agent, text):
    key = "type" if agent == "claude" else "event"
    return json.dumps({key: "user", "message": {"role": "user", "content": text}}) + "\n"


def evidence_rules():
    """The work-evidence skill, without its header. Given to every agent that may edit files."""
    for path in (os.path.join(HERE, "..", ".claude", "skills", "work-evidence", "SKILL.md"),
                 os.path.join(HERE, "skills", "SKILL.md")):               # inside the built app
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                return f.read().split("---", 2)[-1].strip()
    raise FileNotFoundError("the work-evidence skill is missing")


def child_env(env=None):
    """When this server is started from inside a Claude Code session, drop that session's variables."""
    env = dict(os.environ if env is None else env)
    if env.get("CLAUDECODE"):
        for k in list(env):
            if k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_JOB_DIR", "CLAUDE_PID", "CLAUDE_EFFORT"):
                del env[k]
    return env


def detect():
    """Interactive agy and claude processes on this Mac (those attached to a terminal). Read-only."""
    out = subprocess.run(["ps", "-axo", "pid=,tty=,command="], capture_output=True, text=True).stdout
    found = []
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3 or parts[1] == "??":
            continue
        name = os.path.basename(parts[2])
        if name not in AGENTS or (len(parts) > 3 and parts[3].startswith(("bg-", "-p "))):
            continue
        r = subprocess.run(["lsof", "-a", "-d", "cwd", "-p", parts[0], "-Fn"], capture_output=True, text=True)
        cwd = next((x[1:] for x in r.stdout.splitlines() if x.startswith("n")), "")
        found.append({"pid": int(parts[0]), "agent": name, "tty": parts[1], "cwd": cwd})
    return found


_seen = {"at": 0.0, "list": []}


def detected():
    if time.time() - _seen["at"] > 5:
        _seen.update(at=time.time(), list=detect())
    return _seen["list"]


class Session:
    """One agent process that this server started."""

    def __init__(self, agent, cwd, mode, argv=None):
        self.id, self.agent, self.cwd, self.mode = secrets.token_hex(4), agent, cwd, mode
        self.state, self.messages, self.version = "idle", [], 0
        self.lock = threading.Lock()
        self.turn, self.streams, self.title = 0, {}, ""
        self.proc = subprocess.Popen(argv or command(agent, mode), cwd=cwd, env=child_env(), text=True,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        threading.Thread(target=self._read, daemon=True).start()

    def _add(self, role, text):
        self.messages.append({"role": role, "text": text[:20000]})
        del self.messages[:-MAX_MESSAGES]
        self.version += 1
        return self.messages[-1]

    def _read(self):
        for line in self.proc.stdout:
            with self.lock:
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError
                except ValueError:
                    if line.strip():
                        self._add("notice", line.strip())
                    continue
                try:
                    (self._claude if self.agent == "claude" else self._agy)(event)
                except (KeyError, TypeError, AttributeError):
                    self._add("notice", "unreadable event from " + self.agent)
        code = self.proc.wait()
        with self.lock:
            for pipe in (self.proc.stdin, self.proc.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            self.state = "exited"
            self._add("notice", f"{self.agent} ended (code {code})")

    def _claude(self, e):
        if e.get("type") == "assistant":
            for block in e["message"]["content"]:
                if block.get("type") == "text" and block["text"].strip():
                    self._add("agent", block["text"])
                elif block.get("type") == "tool_use":
                    self._add("tool", f"{block['name']} {json.dumps(block.get('input'), ensure_ascii=False)[:300]}")
        elif e.get("type") == "result":
            for d in e.get("permission_denials") or []:
                self._add("notice", f"not permitted here: {d.get('tool_name')}")
            if e.get("is_error"):
                self._add("notice", str(e.get("result") or e.get("subtype")))
            self.state = "idle"

    def _agy(self, e):
        if e.get("event") == "step_update":
            s = e["step_update"]
            key = (self.turn, s.get("step_index"))
            if s.get("step_type") == "tool" and s.get("state") == "ACTIVE":
                info = s.get("tool_info") or {}
                self._add("tool", f"{s.get('tool_name')} {json.dumps(info.get('parameters'), ensure_ascii=False)[:300]}")
            elif s.get("text_delta"):
                if key not in self.streams:
                    self.streams[key] = self._add("agent", "")
                self.streams[key]["text"] = (self.streams[key]["text"] + s["text_delta"])[:20000]
                self.version += 1
        elif e.get("event") == "result":
            r = e["result"]
            if not any(k[0] == self.turn for k in self.streams) and r.get("response"):
                self._add("agent", r["response"])
            if r.get("status") != "SUCCESS":
                self._add("notice", str(r.get("error") or r.get("status")))
            self.state = "idle"

    def send(self, text):
        with self.lock:
            if self.state != "idle":
                return False
            self.turn += 1
            self.streams = {}
            self.title = self.title or " ".join(text.split())[:60]
            self._add("you", text)
            self.state = "working"
            try:
                if self.mode == "edit" and self.turn == 1:        # the owner sees only their own words
                    text = f"{text}\n\n---\nAlways follow this while working:\n\n{evidence_rules()}"
                self.proc.stdin.write(user_line(self.agent, text))
                self.proc.stdin.flush()
            except (OSError, ValueError):
                self.state = "exited"
                return False
            return True

    def stop(self):
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(timeout=5)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)

    def info(self):
        return {"id": self.id, "agent": self.agent, "cwd": self.cwd, "mode": self.mode, "state": self.state,
                "version": self.version, "title": self.title}


class Manager:
    def __init__(self, root, factory=Session):
        self.root, self.factory = os.path.realpath(root), factory
        self.sessions = {}
        self.lock = threading.Lock()

    def folders(self):
        if not os.path.isdir(self.root):
            return []
        names = sorted(n for n in os.listdir(self.root)
                       if not n.startswith(".") and os.path.isdir(os.path.join(self.root, n)))
        return [os.path.join(self.root, n) for n in names]

    def start(self, agent, cwd, mode):
        if agent not in AGENTS or mode not in MODES:
            raise ValueError("unknown agent or mode")
        real = os.path.realpath(str(cwd))
        if not real.startswith(self.root + os.sep) or not os.path.isdir(real):
            raise ValueError(f"the folder must be inside {self.root}")
        with self.lock:
            live = {k: s for k, s in self.sessions.items() if s.state != "exited"}
            if len(live) >= MAX_SESSIONS:
                raise ValueError(f"at most {MAX_SESSIONS} sessions; stop one first")
            s = self.factory(agent, real, mode)
            self.sessions = {**live, s.id: s}
        return s

    def remove(self, sid):
        with self.lock:
            s = self.sessions.get(sid)
            if s:
                s.stop()
                self.sessions = {k: v for k, v in self.sessions.items() if k != sid}

    def folder_of(self, path):
        """A project's path as a folder an agent may start in, or ""."""
        real = os.path.realpath(os.path.expanduser(path)) if path else ""
        return real if real.startswith(self.root + os.sep) and os.path.isdir(real) else ""

    def stop_all(self):
        for s in list(self.sessions.values()):
            s.stop()


def make_handler(manager, token, board=None, projects_file=None, checks=None, work=None):
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json; charset=utf-8"):
            raw = (json.dumps(body, ensure_ascii=False) if isinstance(body, dict) else body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(raw)

        def allowed(self):
            port = self.server.server_port               # the Host check blocks DNS rebinding
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return False
            if urlparse(self.path).path == "/":
                return True
            return secrets.compare_digest(self.headers.get("Authorization", "").encode(),
                                          f"Bearer {token}".encode())

        def project(self, pid):
            p = next((p for p in board.load_projects() if p["id"] == pid), None)
            if not p:
                raise ValueError("no such project")
            folder = manager.folder_of(p["path"])
            if not folder:
                raise ValueError("set the project's folder (inside the agent folder) first")
            return p, folder

        def check_of(self, pid):
            result = checks.latest(pid)
            if result and result["state"] == "done":
                try:                                     # a result only counts for the code it looked at
                    result = {**result, "outdated": qa.changes(self.project(pid)[1])["version"] != result["version"]}
                except (ValueError, OSError, subprocess.TimeoutExpired):
                    result = {**result, "outdated": True}
            return result

        def do_GET(self):
            if not self.allowed():
                return self.send(401, {"error": "unauthorized"})
            parts = urlparse(self.path).path.strip("/").split("/")
            if parts == [""]:
                with open(os.path.join(HERE, "agents.html"), encoding="utf-8") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if parts == ["api", "state"]:
                return self.send(200, {"detected": detected(), "folders": manager.folders(),
                                       "sessions": [s.info() for s in list(manager.sessions.values())]})
            if parts == ["api", "projects"] and board:
                try:
                    snap = board.snapshot()
                except Exception as ex:                  # usually a mistake in projects.yaml
                    return self.send(500, {"error": str(ex)[:200]})
                shown = [{**p, "folder": manager.folder_of(p["path"])} for p in snap]
                return self.send(200, {"projects": shown, "warnings": status.summary(snap)["warnings"]})
            if parts == ["api", "tasks"] and work:
                return self.send(200, {"tasks": work.list()})
            if parts == ["api", "devices"]:
                try:
                    return self.send(200, {"configured": True, "devices": relay.devices()})
                except SystemExit:                       # no relay set up
                    return self.send(200, {"configured": False, "devices": []})
                except Exception as ex:
                    return self.send(502, {"error": f"could not read the devices from the relay: {ex}"[:200]})
            if len(parts) == 3 and parts[:2] == ["api", "tasks"] and work and parts[2] in work.items:
                t = work.view(parts[2])
                return self.send(200, {**t, "plan_version": work.plan_version(t)})
            if len(parts) == 3 and parts[:2] == ["api", "checks"] and checks:
                return self.send(200, {"check": self.check_of(parts[2])})
            if len(parts) == 3 and parts[:2] == ["api", "sessions"] and parts[2] in manager.sessions:
                s = manager.sessions[parts[2]]
                with s.lock:
                    return self.send(200, {**s.info(), "messages": s.messages})
            return self.send(404, {"error": "not_found"})

        def do_POST(self):
            if not self.allowed():
                return self.send(401, {"error": "unauthorized"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 <= n <= 100_000:
                    raise ValueError
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self.send(400, {"error": "invalid_request"})
            parts = urlparse(self.path).path.strip("/").split("/")
            if parts == ["api", "projects"] and projects_file:
                fields = {k: body[k] for k in projects.FIELDS if k != "test" and body.get(k) not in (None, "")}
                try:
                    return self.send(200, {"result": projects.upsert(projects_file, fields)})
                except (ValueError, OSError) as ex:
                    return self.send(400, {"error": str(ex)})
            if parts == ["api", "tasks"] and work:
                try:
                    fields = {k: body[k] for k in ("project", "title", "goal", "done", "agent", "verifier", "quick")
                              if k in body}
                    return self.send(201, {"id": work.create(**fields)})
                except (ValueError, TypeError, OSError) as ex:
                    return self.send(400, {"error": str(ex)})
            if len(parts) == 4 and parts[:2] == ["api", "tasks"] and work and parts[2] in work.items:
                try:
                    work.act(parts[2], parts[3], body.get("note", ""), body.get("version", ""))
                    return self.send(202, {"ok": True})
                except (ValueError, OSError, subprocess.TimeoutExpired) as ex:
                    return self.send(409, {"error": str(ex)})
            if len(parts) == 3 and parts[:2] == ["api", "checks"] and checks:
                agent = body.get("agent")
                if agent not in AGENTS:
                    return self.send(400, {"error": "unknown agent"})
                try:
                    p, folder = self.project(parts[2])
                    return self.send(202, {"check": checks.start(p["id"], folder, agent, p["test"],
                                                                str(body.get("goal") or p["next"]))})
                except (ValueError, OSError, subprocess.TimeoutExpired) as ex:
                    return self.send(400, {"error": str(ex)})
            if len(parts) == 4 and parts[:2] == ["api", "devices"] and parts[3] == "feed":
                try:
                    return self.send(200, relay.set_access(parts[2], **{k: body[k] is True for k in ("feed", "mail", "done") if k in body}))
                except SystemExit as ex:
                    return self.send(409, {"error": str(ex)})
                except Exception as ex:
                    return self.send(502, {"error": f"not changed: {ex}"[:200]})
            if len(parts) == 4 and parts[:2] == ["api", "devices"] and parts[3] == "remove":
                try:
                    relay.revoke(parts[2])
                    return self.send(200, {"removed": parts[2]})
                except SystemExit as ex:
                    return self.send(409, {"error": str(ex)})
                except Exception as ex:
                    return self.send(502, {"error": f"not removed: {ex}"[:200]})
            if parts == ["api", "sessions"]:
                try:
                    s = manager.start(body.get("agent"), body.get("cwd"), body.get("mode", "plan"))
                except (ValueError, OSError) as ex:
                    return self.send(400, {"error": str(ex)})
                return self.send(201, s.info())
            if len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[2] in manager.sessions:
                s = manager.sessions[parts[2]]
                if parts[3] == "message":
                    text = body.get("text")
                    if not isinstance(text, str) or not text.strip():
                        return self.send(400, {"error": "empty message"})
                    if not s.send(text):
                        return self.send(409, {"error": f"the agent is {s.state}"})
                    return self.send(202, s.info())
                if parts[3] == "stop":
                    s.stop()
                    return self.send(200, s.info())
                if parts[3] == "remove":
                    manager.remove(s.id)
                    return self.send(200, {"removed": s.id})
            return self.send(404, {"error": "not_found"})

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8771)
    ap.add_argument("--root", default="~/github", help="agents may only be started in folders inside this one")
    ap.add_argument("--no-open", action="store_true", help="do not open the browser")
    ap.add_argument("--projects", default=os.path.join(os.environ.get("TASKS_HOME", os.path.expanduser("~/.ai-tasks")),
                                                       "projects.yaml"))
    a = ap.parse_args(argv)
    gh = os.environ.pop("TASKS_GITHUB_TOKEN", None)          # popped so agents never inherit it
    board = status.Board(lambda: projects.load(a.projects), lambda repo: github.fetch(repo, gh))
    manager = Manager(os.path.expanduser(a.root))
    given = os.environ.pop("AGENTS_TOKEN", None)     # popped so agents never inherit it
    token = given or secrets.token_urlsafe(24)
    reviewers = []

    def reviewer(agent, cwd, mode):
        reviewers.append(Session(agent, cwd, mode))
        return reviewers[-1]

    home = os.environ.get("TASKS_HOME", os.path.expanduser("~/.ai-tasks"))
    checks = qa.Checks(home, reviewer, child_env(), rules=lambda pid: rules.load(home, pid))

    def project_of(pid):
        p = next((p for p in projects.load(a.projects) if p["id"] == pid), None)
        if not p or not manager.folder_of(p["path"]):
            raise ValueError("the project needs a folder inside the agent folder")
        return p, manager.folder_of(p["path"])

    work = tasks.Tasks(home, Session, project_of, child_env())
    threading.Thread(target=relay.watch_orders, args=(work,), daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(manager, token, board, a.projects, checks, work))
    signal.signal(signal.SIGTERM, lambda *x: (_ for _ in ()).throw(KeyboardInterrupt()))
    link = "" if given else f"/#{token}"
    print(f"Open (keep this link private): http://127.0.0.1:{a.port}{link}", flush=True)
    if not given and not a.no_open:
        webbrowser.open(f"http://127.0.0.1:{a.port}{link}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        manager.stop_all()
        work.stop_all()
        for s in reviewers:
            s.stop()


if __name__ == "__main__":
    main()
