"""Project list (SRS FR-26, FR-29). projects.yaml is the single source of truth."""
import os
import re
import tempfile

import yaml

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
STATUSES = ("active", "on_hold", "closed")
FIELDS = ("id", "name", "repo", "purpose", "status", "priority", "next", "process", "path", "test")


def validate(raw):
    out, seen = [], set()
    if not isinstance(raw, dict) or not isinstance(raw.get("projects"), list):
        raise ValueError("projects.yaml needs a top-level 'projects' list")
    for i, p in enumerate(raw["projects"], 1):
        if not isinstance(p, dict):
            raise ValueError(f"project #{i} is not a mapping")
        pid = str(p.get("id", ""))
        if not ID_RE.match(pid):
            raise ValueError(f"project #{i}: bad id {pid!r}")
        if pid in seen:
            raise ValueError(f"duplicate project id {pid!r}")
        seen.add(pid)
        repo = str(p.get("repo") or "")
        if repo and not REPO_RE.match(repo):
            raise ValueError(f"{pid}: repo must be owner/name")
        status = p.get("status", "active")
        if status not in STATUSES:
            raise ValueError(f"{pid}: status must be one of {', '.join(STATUSES)}")
        priority = p.get("priority", 0)
        if not isinstance(priority, int):
            raise ValueError(f"{pid}: priority must be a whole number")
        path = str(p.get("path") or "")
        if path:
            path = os.path.normpath(os.path.expanduser(path))
            if not os.path.isabs(path):
                raise ValueError(f"{pid}: path must be a full path or start with ~")
            home = os.path.expanduser("~")
            if path == home or path.startswith(home + os.sep):
                path = "~" + path[len(home):]            # keep the user name out of the file
        out.append({"id": pid, "name": str(p.get("name") or pid), "repo": repo,
                    "purpose": str(p.get("purpose") or ""), "status": status, "priority": priority,
                    "next": str(p.get("next") or ""), "process": str(p.get("process") or "code"), "path": path, "test": str(p.get("test") or "")})
    return out


def load(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return validate(yaml.safe_load(f) or {"projects": []})


def upsert(path, fields):
    """Add or update one project; used by the CLI so a launcher does not edit YAML itself.
    Comments in the file are not preserved."""
    current = load(path)
    given = {k: v for k, v in fields.items() if k in FIELDS and v is not None}
    old = next((p for p in current if p["id"] == given.get("id")), None)
    if old:
        old.update(given)
    else:
        current.append(given)
    clean = validate({"projects": current})
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        yaml.safe_dump({"projects": clean}, f, sort_keys=False, allow_unicode=True)
    os.replace(tmp, path)
    return "updated" if old else "added"
