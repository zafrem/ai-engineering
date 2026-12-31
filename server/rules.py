"""Coding rules (SRS FR-71, FR-72). Rule files live outside project folders, so a writing agent
cannot loosen the rules it is checked against."""
import ast
import os
import re
import subprocess

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKS = ("tests", "evidence", "new_function_needs_test", "command")
TEST_FILE = re.compile(r"(^|/)(test_[^/]*\.py|[^/]*_test\.py|tests?/.*\.py)$")


def load(home, pid=""):
    merged = {}
    paths = [os.path.join(HERE, "rules.default.yaml"), os.path.join(home, "rules.yaml")]
    if pid:
        paths.append(os.path.join(home, "rules", pid + ".yaml"))
    for path in paths:
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for r in data.get("rules") or []:
            if not isinstance(r, dict) or not r.get("id"):
                raise ValueError(f"{path}: every rule needs an id")
            merged[r["id"]] = {**merged.get(r["id"], {}), **r}
    out = []
    for r in merged.values():
        if r.get("disabled"):
            continue
        if not r.get("guide") and r.get("check") not in CHECKS:
            raise ValueError(f"rule {r['id']}: needs a guide, or check: {' | '.join(CHECKS)}")
        if r.get("check") == "command" and not r.get("run"):
            raise ValueError(f"rule {r['id']}: a command rule needs run:")
        if r.get("on_fail", "redo") not in ("redo", "human"):
            raise ValueError(f"rule {r['id']}: on_fail is redo or human")
        out.append({"title": r["id"], "on_fail": "redo", "stage": "ai_verify", **r})
    return out


def guides(rules, checked=()):
    """The rules as text for the writer and the verifier; checked holds what the server already ran."""
    results = {c["id"]: "passed" if c["passed"] else "FAILED" for c in checked}
    return "\n".join(f"- {r['guide'] if r.get('guide') else r['title']}"
                     + (f" (checked by the server: {results[r['id']]})" if r["id"] in results else "") for r in rules)


def functions(source):
    """Public functions and methods, as 'name' or 'Class.name'."""
    found = set()

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not child.name.startswith("_"):
                    found.add(prefix + child.name)
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)

    walk(ast.parse(source), "")
    return found


def _read(folder, name):
    path = os.path.join(folder, name)
    if os.path.islink(path) or not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _untested(folder, change):
    tests = "\n".join(_read(folder, f) for f in change["files"] if TEST_FILE.search(f))
    missing, broken = [], []
    for name in change["files"]:
        if not name.endswith(".py") or TEST_FILE.search(name):
            continue
        old = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", folder, "show", "--no-textconv",
                              f"{change['base']}:{name}"], capture_output=True, timeout=30)
        try:
            before = functions(old.stdout.decode(errors="replace")) if old.returncode == 0 else set()
            added = functions(_read(folder, name)) - before
        except SyntaxError:
            broken.append(name)
            continue
        missing += [f"{name}: {f}" for f in sorted(added) if not re.search(rf"\b{re.escape(f.split('.')[-1])}\b", tests)]
    return missing, broken


def evaluate(rules, folder, change, tests, run_command, stage="ai_verify"):
    """Server-checked rules of one stage, as [{id, title, passed, detail, on_fail}]."""
    out = []
    for r in rules:
        if not r.get("check") or r["stage"] != stage:
            continue
        kind, passed, detail = r["check"], True, ""
        if kind == "tests":
            passed = bool(tests and tests["passed"])
            detail = "" if passed else ("the tests failed" if tests else "no test command for this project")
        elif kind == "evidence":
            passed, detail = bool(change["evidence"]), change["evidence_problem"]
        elif kind == "new_function_needs_test":
            missing, broken = _untested(folder, change)
            passed = not missing and not broken
            detail = "; ".join([f"no test for {m}" for m in missing] + [f"cannot parse {b}" for b in broken])
        elif kind == "command":
            result = run_command(r["run"])
            passed, detail = result["passed"], "" if result["passed"] else result["output"][-4000:]
        out.append({"id": r["id"], "title": r["title"], "passed": passed, "detail": detail, "on_fail": r["on_fail"]})
    return out
