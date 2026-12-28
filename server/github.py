"""Read-only GitHub access (SRS FR-27). Only GraphQL queries are sent, never mutations."""
import json
import os
import subprocess
import urllib.request

API = "https://api.github.com/graphql"
QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    issues(states: OPEN, first: 50, orderBy: {field: UPDATED_AT, direction: DESC}) {
      totalCount nodes { number title url updatedAt }
    }
    pullRequests(states: OPEN, first: 50, orderBy: {field: UPDATED_AT, direction: DESC}) {
      totalCount
      nodes { number title url updatedAt isDraft headRefOid reviewDecision
              commits(last: 1) { nodes { commit { statusCheckRollup { state } } } } }
    }
    defaultBranchRef { target { ... on Commit {
      history(first: 3) { nodes { oid messageHeadline committedDate } } } } }
  }
}
"""


def token():
    """Prefer a dedicated read-only token; fall back to the gh CLI login."""
    t = os.environ.get("TASKS_GITHUB_TOKEN")
    if t:
        return t
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        r = None
    if r is None or r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError("no GitHub token: set TASKS_GITHUB_TOKEN or run 'gh auth login'")
    return r.stdout.strip()


def fetch(repo, auth=None):
    owner, name = repo.split("/", 1)
    body = json.dumps({"query": QUERY, "variables": {"owner": owner, "name": name}}).encode()
    req = urllib.request.Request(API, data=body, headers={
        "Authorization": f"Bearer {auth or token()}", "User-Agent": "ai-tasks-status"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    if data.get("errors") or not (data.get("data") or {}).get("repository"):
        msg = "; ".join(e.get("message", "") for e in data.get("errors", [])) or "repository not found"
        raise RuntimeError(msg)
    return data["data"]["repository"]
