#!/usr/bin/env python3
"""Mac side of the relay: outbound only (SRS FR-49).

`push` sends status. The dashboard (agents.py) calls `take_orders` to file orders from a phone in the Backlog.

  relay.py init --url https://<project>.vercel.app
  relay.py push [--once] [--interval 30]
  relay.py pair --name phone | devices | revoke <device_id>
"""
import argparse
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlparse

import github
import projects
import status
from devices import ALPHABET

HOME = os.environ.get("TASKS_HOME", os.path.expanduser("~/.ai-tasks"))


def stage_of(task):
    key = task["id"].split(":", 1)[1]
    if not key.startswith("pr-"):
        return "next" if key == "next" else "open"
    if task["draft"]:
        return "draft"
    if task["ci"] in ("FAILURE", "ERROR"):
        return "ci_failed"
    if task["list"] == "pending_approval":
        return "ready"
    return "ci_running" if task["ci"] in ("PENDING", "EXPECTED") else "changes_asked"


def snapshot_of(board_snapshot, now=None):
    """Only the fields of FR-50. updated_at is the age of the oldest GitHub data, 0 if a read never worked."""
    active = [p for p in board_snapshot if p["status"] == "active"]
    ages = [p["fetched_at"] or 0 for p in active if p["repo"]]
    return {
        "updated_at": min(ages) if ages else int(now or time.time()),
        "projects": [{"id": p["id"], "name": p["name"], "local": bool(p.get("path")), "tasks": [
            {"id": t["id"], "stage": stage_of(t), "list": t["list"], "progress": "", "short": t["short"]}
            for t in p["tasks"]]} for p in active],
        "approvals": [{"task": a["task"], "summary": status.short(" ".join(a["summary"].split()), 80)}
                      for a in status.approvals(board_snapshot)],
    }


def check_url(url):
    u = urlparse(url)
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname == "127.0.0.1"):
        raise SystemExit("the relay URL must use https")
    return url.rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):              # never forward the Mac token to another address
        return None


def call(url, token, method, path, body=None):
    req = urllib.request.Request(url + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "ai-tasks-relay",
                                          "Content-Type": "application/json"})
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=20) as r:
        return json.load(r)


def _write_private(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(content)


def init(url):
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    token_path = os.path.join(HOME, "relay-token")
    if not os.path.exists(token_path):
        _write_private(token_path, secrets.token_urlsafe(32))
    _write_private(os.path.join(HOME, "relay.json"), json.dumps({"url": check_url(url)}))
    print(f"saved. Set the contents of {token_path} as RELAY_MAC_TOKEN in Vercel.")


def settings():
    try:
        with open(os.path.join(HOME, "relay.json")) as f:
            url = json.load(f)["url"]
        with open(os.path.join(HOME, "relay-token")) as f:
            return check_url(url), f.read().strip()
    except FileNotFoundError:
        raise SystemExit("run 'relay.py init --url ...' first")


def take_orders(work, url, token):
    """Files each waiting order as a task in the Backlog. Nothing is started: the owner presses Begin."""
    for order in call(url, token, "GET", "/api/orders")["orders"]:
        try:
            if not any(t.get("order") == order["id"] for t in work.items.values()):    # filed, but not removed
                lines = order["text"].strip().splitlines()
                work.create(order["project"], lines[0][:80], order["text"],
                            order=order["id"], source=f"added from {order['device']} through the relay")
        except (ValueError, KeyError, IndexError) as ex:      # stays on the relay, where the phone shows it
            print(f"order {order.get('id')} not filed: {ex}", flush=True)
            continue
        call(url, token, "DELETE", f"/api/orders?id={quote(order['id'])}")


def watch_orders(work, interval=30):
    """Runs for as long as the dashboard does. Does nothing until a relay address is set."""
    while True:
        try:
            url, token = settings()
            take_orders(work, url, token)
        except SystemExit:
            pass                                             # no relay set up
        except Exception as ex:                              # offline: try again later
            print(f"orders not read: {ex}", flush=True)
        time.sleep(interval)


def pair(name):
    url, token = settings()
    code = "".join(secrets.choice(ALPHABET) for _ in range(8))
    call(url, token, "POST", "/api/pair", {"name": name, "code_hash": hashlib.sha256(code.encode()).hexdigest()})
    return code


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--projects", default=os.path.join(HOME, "projects.yaml"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").add_argument("--url", required=True)
    p = sub.add_parser("push")
    p.add_argument("--once", action="store_true")
    p.add_argument("--interval", type=int, default=30, choices=range(10, 301), metavar="10-300")
    sub.add_parser("pair").add_argument("--name", required=True)
    sub.add_parser("devices")
    sub.add_parser("revoke").add_argument("device_id")
    a = ap.parse_args(argv)
    if a.cmd == "init":
        return init(a.url)
    url, token = settings()

    if a.cmd == "pair":
        print(f"One-time code (10 minutes): {pair(a.name)}")
    elif a.cmd == "devices":
        for d in call(url, token, "GET", "/api/devices")["devices"]:
            print(d["id"], d["name"])
    elif a.cmd == "revoke":
        print(call(url, token, "DELETE", f"/api/devices?id={quote(a.device_id)}"))
    else:
        board = status.Board(lambda: projects.load(a.projects), github.fetch)
        while True:
            try:
                call(url, token, "PUT", "/api/status", snapshot_of(board.snapshot()))
                if a.once:
                    return print("pushed")
            except Exception as ex:                  # offline or a bad projects.yaml: try again later
                if a.once:
                    raise SystemExit(f"push failed: {ex}")
                print(f"push failed: {ex}", flush=True)
            time.sleep(a.interval)


if __name__ == "__main__":
    main()
