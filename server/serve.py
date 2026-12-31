#!/usr/bin/env python3
"""Stage 0 status server: read-only device API and phone screen.

  serve.py serve [--host 127.0.0.1] [--port 8770]
  serve.py pair --name phone | devices | revoke <device_id>
  serve.py project <id> [--name .. --repo owner/name --status .. --priority N --next ..]
"""
import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import github
import projects
import status
from devices import Devices

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.environ.get("TASKS_HOME", os.path.expanduser("~/.ai-tasks"))


def make_handler(board, devices):
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, dict):
                body = json.dumps({"api": 1, "updated_at": int(time.time()), **body}, ensure_ascii=False)
            raw = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            url = urlparse(self.path)
            path = unquote(url.path)
            if path == "/":
                with open(os.path.join(HERE, "web.html"), encoding="utf-8") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if not devices.check(self.headers.get("Authorization", "")):
                return self.send(401, {"error": "unauthorized"})
            try:
                snap = board.snapshot()
            except Exception as ex:                      # usually a mistake in projects.yaml
                return self.send(500, {"error": str(ex)[:200]})
            parts = path.strip("/").split("/")
            if parts == ["v1", "summary"]:
                return self.send(200, status.summary(snap))
            if parts == ["v1", "projects"]:
                keys = ("id", "name", "purpose", "status", "priority", "next", "counts", "stale",
                        "error", "fetched_at", "recent_commits")
                return self.send(200, {"projects": [{k: p[k] for k in keys} for p in snap]})
            if len(parts) == 4 and parts[:2] == ["v1", "projects"] and parts[3] == "tasks":
                p = next((p for p in snap if p["id"] == parts[2]), None)
                if not p:
                    return self.send(404, {"error": "no_such_project"})
                lst = parse_qs(url.query).get("list", [None])[0]
                if lst not in (None,) + status.LISTS:
                    return self.send(400, {"error": "bad_list"})
                return self.send(200, {"project_id": p["id"], "tasks": [
                    t for t in p["tasks"] if lst in (None, t["list"])]})
            if parts == ["v1", "approvals"]:
                return self.send(200, {"approvals": status.approvals(snap)})
            if len(parts) == 3 and parts[:2] == ["v1", "tasks"]:
                t = next((t for p in snap for t in p["tasks"] if t["id"] == parts[2]), None)
                if t:
                    return self.send(200, {**t, "version": status.version_of(t), "allowed_commands": []})
            return self.send(404, {"error": "not_found"})

        def do_POST(self):
            if urlparse(self.path).path != "/v1/devices/register":
                return self.send(405, {"error": "read_only"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 <= n <= 1024:
                    raise ValueError
                code = json.loads(self.rfile.read(n))["code"]
            except (ValueError, KeyError, TypeError):
                return self.send(400, {"error": "invalid_request"})
            return self.send(*devices.register(code))

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--projects", default=os.path.join(HOME, "projects.yaml"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8770)
    sub.add_parser("pair").add_argument("--name", required=True)
    sub.add_parser("devices")
    sub.add_parser("revoke").add_argument("device_id")
    p = sub.add_parser("project")
    p.add_argument("id")
    for f in ("name", "repo", "purpose", "next", "process", "path", "test"):
        p.add_argument(f"--{f}")
    p.add_argument("--status", choices=projects.STATUSES)
    p.add_argument("--priority", type=int)
    a = ap.parse_args(argv)
    devices = Devices(HOME)

    if a.cmd == "pair":
        print(f"One-time code (10 minutes): {devices.pair(a.name)}")
    elif a.cmd == "devices":
        for did, d in devices.all().items():
            print(did, d["name"], "REVOKED" if d["revoked"] else "active")
    elif a.cmd == "revoke":
        if not devices.revoke(a.device_id):
            raise SystemExit("no such device")
        print("revoked")
    elif a.cmd == "project":
        try:
            print(projects.upsert(a.projects, vars(a)))
        except ValueError as ex:
            raise SystemExit(str(ex))
    else:
        board = status.Board(lambda: projects.load(a.projects), github.fetch)
        print(f"http://{a.host}:{a.port}  projects: {a.projects}", flush=True)
        if a.host not in ("127.0.0.1", "localhost"):
            print("Warning: plain HTTP. Tokens can be read on an untrusted network.", flush=True)
        ThreadingHTTPServer((a.host, a.port), make_handler(board, devices)).serve_forever()


if __name__ == "__main__":
    main()
