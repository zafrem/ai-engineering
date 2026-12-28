"""Settings, login item, Keychain and child processes for the menu bar app. No GUI code here."""
import json
import os
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import time
import socket

HOME = os.environ.get("TASKS_HOME", os.path.expanduser("~/.ai-tasks"))
LABEL = "com.ai-tasks.menubar"
LAUNCH_DIR = os.path.expanduser("~/Library/LaunchAgents")
KEYCHAIN_SERVICE = "ai-tasks"
TOOLS = ("claude", "agy", "gh")
SERVICES = ("status", "relay", "agents")
PORTS = {"status": 8770, "agents": 8771}
DEFAULTS = {"path": "", "root": "~/github", "enabled": []}
TOKEN_RE = re.compile(r"^[A-Za-z0-9_]{20,255}$")


def load_settings():
    try:
        with open(os.path.join(HOME, "app.json")) as f:
            return {**DEFAULTS, **json.load(f)}
    except (FileNotFoundError, ValueError):
        return dict(DEFAULTS)


def save_settings(settings):
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    tmp = os.path.join(HOME, "app.json.tmp")
    with open(tmp, "w") as f:
        json.dump(settings, f, indent=1)
    os.replace(tmp, os.path.join(HOME, "app.json"))


def login_path():
    """Apps opened from Finder get a short PATH, so ask the user's login shell for theirs."""
    shell = os.environ.get("SHELL", "/bin/zsh")
    try:
        out = subprocess.run([shell, "-ilc", 'printf "\\n__PATH__%s\\n" "$PATH"'], capture_output=True,
                             text=True, timeout=15, stdin=subprocess.DEVNULL).stdout
        found = next((x[8:] for x in out.splitlines() if x.startswith("__PATH__")), "")
    except (OSError, subprocess.TimeoutExpired):
        found = ""
    # fnm and similar add per-shell temporary folders that disappear later
    parts = [p for p in found.split(":") if p and "fnm_multishells" not in p]
    parts += ["/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/.local/bin"), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return ":".join(dict.fromkeys(parts))


def find_tools(path):
    return {t: shutil.which(t, path=path) for t in TOOLS}


def set_github_token(token, run=subprocess.run):
    if not TOKEN_RE.match(token):
        raise ValueError("that does not look like a GitHub token")
    # through stdin, so the token never appears in the process list
    r = run(["security", "-i"], text=True, capture_output=True,
            input=f'add-generic-password -U -s {KEYCHAIN_SERVICE} -a github -w "{token}"\n')
    if r.returncode != 0:
        raise ValueError("the Keychain did not accept the token")


def github_token(run=subprocess.run):
    r = run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", "github", "-w"],
            capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def program():
    """How to run this program again, frozen into an .app or from source."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")]


def _plist_path(folder):
    return os.path.join(folder, LABEL + ".plist")


def login_command():
    return program() + ["--login"]           # started at login: stay quiet, open no window


def login_item_enabled(folder=LAUNCH_DIR):
    try:
        with open(_plist_path(folder), "rb") as f:
            return plistlib.load(f).get("ProgramArguments") == login_command()
    except (FileNotFoundError, plistlib.InvalidFileException):
        return False


def set_login_item(on, folder=LAUNCH_DIR):
    """Takes effect at the next login. It is not loaded now, which would start a second copy."""
    if not on:
        if os.path.exists(_plist_path(folder)):
            os.remove(_plist_path(folder))
        return
    os.makedirs(folder, exist_ok=True)
    with open(_plist_path(folder), "wb") as f:
        plistlib.dump({"Label": LABEL, "ProgramArguments": login_command(), "RunAtLoad": True,
                       "ProcessType": "Interactive"}, f)


def child_env(service, settings, base=None, token=github_token):
    env = dict(os.environ if base is None else base)
    env["PATH"] = settings["path"] or env.get("PATH", "")
    env["TASKS_HOME"] = HOME
    env.pop("TASKS_GITHUB_TOKEN", None)
    if service in SERVICES:                         # the dashboard pops it before starting agents
        t = token()
        if t:
            env["TASKS_GITHUB_TOKEN"] = t
    if os.path.exists("/etc/ssl/cert.pem"):         # a bundled Python may not find the system roots
        env.setdefault("SSL_CERT_FILE", "/etc/ssl/cert.pem")
    return env


class Services:
    """Each service is a child process running this same program with --run <name>."""

    def __init__(self, settings):
        self.settings, self.procs, self.agents_token = settings, {}, ""

    def command(self, name):
        cmd = program() + ["--run", name]
        if name == "status":
            cmd += ["serve", "--port", str(PORTS[name])]
        elif name == "relay":
            cmd += ["push"]
        else:
            cmd += ["--port", str(PORTS[name]), "--root", self.settings["root"], "--no-open"]
        return cmd

    def running(self, name):
        p = self.procs.get(name)
        return bool(p and p.poll() is None)

    def start(self, name):
        if self.running(name):
            return
        env = child_env(name, self.settings)
        if name == "agents":
            self.agents_token = env["AGENTS_TOKEN"] = secrets.token_urlsafe(24)
        logs = os.path.join(HOME, "logs")
        os.makedirs(logs, mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(logs, name + ".log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            self.procs[name] = subprocess.Popen(self.command(name), env=env, stdin=subprocess.DEVNULL,
                                                stdout=fd, stderr=fd)
        finally:
            os.close(fd)

    def stop(self, name):
        p = self.procs.pop(name, None)
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()

    def stop_all(self):
        for name in list(self.procs):
            self.stop(name)

    def wait_ready(self, name, timeout=15):
        """True once the service accepts connections, so the browser never opens too early."""
        end = time.time() + timeout
        while time.time() < end and self.running(name):
            try:
                socket.create_connection(("127.0.0.1", PORTS[name]), timeout=0.5).close()
                time.sleep(0.2)              # a port owned by someone else: our child exits
                return self.running(name)
            except OSError:
                time.sleep(0.2)
        return False

    def url(self, name):
        link = f"/#{self.agents_token}" if name == "agents" else ""
        return f"http://127.0.0.1:{PORTS[name]}{link}"
