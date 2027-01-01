"""Turns the project list and GitHub data into the three lists (SRS FR-28, FR-30)."""
import datetime as dt
import hashlib
import threading
import time

LISTS = ("in_progress", "todo", "pending_approval")
ACTIVE_LIMIT = 3
STALE_DAYS = 14


def short(text, n=24):
    return text if len(text) <= n else text[: n - 1] + "…"


def _task(project, key, title, lst, **extra):
    return {"id": f"{project['id']}:{key}", "project_id": project["id"], "title": title,
            "short": short(f"{key} {title}"), "list": lst, "priority": project["priority"], **extra}


def tasks_of(project, data):
    """Open PR that is ready and not failing CI -> pending_approval. Draft, CI running or failed,
    or changes requested -> in_progress. Open issue and the 'next' note -> todo."""
    out = []
    for pr in (data or {}).get("pullRequests", {}).get("nodes", []):
        commits = pr["commits"]["nodes"]
        rollup = commits[0]["commit"]["statusCheckRollup"] if commits else None
        ci = rollup["state"] if rollup else None          # None: the repository has no checks
        waiting = not pr["isDraft"] and ci in (None, "SUCCESS") and pr["reviewDecision"] != "CHANGES_REQUESTED"
        out.append(_task(project, f"pr-{pr['number']}", pr["title"], "pending_approval" if waiting else "in_progress",
                         url=pr["url"], version=pr["headRefOid"], ci=ci, draft=pr["isDraft"],
                         updated=pr["updatedAt"]))
    for issue in (data or {}).get("issues", {}).get("nodes", []):
        out.append(_task(project, f"issue-{issue['number']}", issue["title"], "todo",
                         url=issue["url"], updated=issue["updatedAt"]))
    if project["next"]:
        out.append(_task(project, "next", project["next"], "todo"))
    return out


def commits_of(data):
    ref = (data or {}).get("defaultBranchRef")
    return ref["target"]["history"]["nodes"] if ref else []


def last_activity(data):
    """The latest commit, issue or PR change on GitHub as an ISO time, or None."""
    if data is None:
        return None
    stamps = [c["committedDate"] for c in commits_of(data)]
    stamps += [n["updatedAt"] for k in ("issues", "pullRequests") for n in data[k]["nodes"]]
    return max(stamps, key=lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00")), default=None)


def is_stale(project, data, today=None):
    """True when an active project has had no commit, PR or issue activity for STALE_DAYS."""
    if project["status"] != "active" or data is None:
        return False
    stamp = last_activity(data)
    if not stamp:
        return True
    today = today or dt.datetime.now(dt.timezone.utc)
    return (today - dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))).days >= STALE_DAYS


class Board:
    """Caches GitHub data. A failed fetch keeps the last good data and records the error (FR-35)."""

    def __init__(self, load_projects, fetch, ttl=60):
        self.load_projects, self.fetch, self.ttl = load_projects, fetch, ttl
        self.cache = {}                     # repo -> {data, fetched_at, tried_at, error}
        self.lock = threading.Lock()

    def _repo(self, repo):
        e = self.cache.setdefault(repo, {"data": None, "fetched_at": None, "tried_at": 0, "error": None})
        if time.time() - e["tried_at"] >= self.ttl:
            e["tried_at"] = time.time()
            try:
                e.update(data=self.fetch(repo), fetched_at=int(time.time()), error=None)
            except Exception as ex:         # shown to the owner, the other projects still load
                e["error"] = str(ex)[:200]
        return e

    def snapshot(self):
        with self.lock:
            out = []
            for p in sorted(self.load_projects(), key=lambda p: (-p["priority"], p["id"])):
                e = self._repo(p["repo"]) if p["repo"] and p["status"] != "closed" else None
                data = e and e["data"]
                tasks = tasks_of(p, data) if p["status"] != "closed" else []
                out.append({**p, "tasks": tasks, "stale": is_stale(p, data), "last_activity": last_activity(data),
                            "error": e and e["error"], "fetched_at": e and e["fetched_at"],
                            "counts": {k: sum(t["list"] == k for t in tasks) for k in LISTS},
                            "recent_commits": [c["messageHeadline"] for c in commits_of(data)]})
            return out


def listed(snapshot):
    """Tasks that count toward the overall lists: active projects only."""
    return [t for p in snapshot if p["status"] == "active" for t in p["tasks"]]


def approvals(snapshot):
    """FR-59 (3). Stage 0 is read-only: nothing can be approved from a device yet."""
    return [{"task": t["id"], "project_id": t["project_id"], "short": t["short"], "gate": "approval",
             "summary": t["title"], "url": t["url"], "target": t["version"], "command": None,
             "cost_estimate_credits": 0, "can_approve": False}
            for t in listed(snapshot) if t["list"] == "pending_approval"]


def summary(snapshot):
    tasks = listed(snapshot)
    active = [p for p in snapshot if p["status"] == "active"]
    warnings = []
    if len(active) > ACTIVE_LIMIT:
        warnings.append(f"{len(active)} active projects, limit {ACTIVE_LIMIT}: put one on hold")
    warnings += [f"{p['id']}: GitHub data may be out of date ({p['error']})" for p in snapshot if p["error"]]
    return {"projects": sum(p["status"] != "closed" for p in snapshot),
            "counts": {k: sum(t["list"] == k for t in tasks) for k in LISTS},
            "approvals": [{k: a[k] for k in ("task", "short", "can_approve")} for a in approvals(snapshot)[:3]],
            "warnings": warnings}


def version_of(task):
    return task.get("version") or hashlib.sha256(f"{task['id']}|{task['title']}".encode()).hexdigest()[:16]
