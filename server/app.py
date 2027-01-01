#!/usr/bin/env python3
"""Menu bar app. 'app.py --run <service> ...' runs one service; without it, the menu bar starts."""
import fcntl
import os
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import quote

import agents
import appcore
import blog_setup
import media_setup
import relay
import serve
from devices import Devices


def run_service(name, args):
    parent = os.getppid()

    def watch():                        # do not outlive an app that was force-quit
        while os.getppid() == parent:
            time.sleep(2)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=watch, daemon=True).start()
    {"status": serve.main, "relay": relay.main, "agents": agents.main}[name](args)


def paired_devices():
    """Devices registered on the relay: [{"id", "name"}]."""
    url, token = relay.settings()
    return relay.call(url, token, "GET", "/api/devices")["devices"]


def remove_device(device_id):
    """The device loses access at once, and its waiting orders are removed."""
    url, token = relay.settings()
    relay.call(url, token, "DELETE", f"/api/devices?id={quote(device_id)}")


def fill_device_menu(rumps, menu, devices, on_remove, on_refresh, note=""):
    """Rebuilds the submenu. Titles carry the id: two devices may have the same name."""
    if len(menu):
        menu.clear()
    for d in devices:
        menu.add(rumps.MenuItem(f"Remove {d['name']}  ({d['id']})…", callback=on_remove(d)))
    if not devices:
        menu.add(rumps.MenuItem(note or "No paired devices"))       # no callback: greyed out
    menu.add(rumps.separator)
    menu.add(rumps.MenuItem("Refresh list", callback=on_refresh))


def menu_bar(quiet=False):
    import rumps

    os.makedirs(appcore.HOME, mode=0o700, exist_ok=True)
    lock = open(os.path.join(appcore.HOME, "app.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return                          # already running

    settings = appcore.load_settings()
    first_run = not settings["path"]
    if first_run:
        settings["path"] = appcore.login_path()
        appcore.save_settings(settings)
    services = appcore.Services(settings)
    projects_file = os.path.join(appcore.HOME, "projects.yaml")
    titles = {"status": "Device status server", "relay": "Send status to relay"}

    def alert(title, message):
        rumps.alert(title=title, message=message)

    def ask(title, message, default="", secure=False):
        w = rumps.Window(title=title, message=message, default_text=default, ok="OK", cancel="Cancel",
                         dimensions=(320, 24), secure=secure)
        r = w.run()
        return r.text.strip() if r.clicked else None

    def guarded(fn):
        def callback(sender):
            try:
                fn(sender)
            except SystemExit as ex:
                alert("Could not do that", str(ex))
            except Exception as ex:
                alert("Could not do that", str(ex)[:300])
            refresh(None)
        return callback

    def toggle(name):
        def fn(_):
            on = not services.running(name)
            if on and name == "relay":
                relay.settings()                                    # fails if no address is set
            if on and name == "agents" and not os.path.isdir(os.path.expanduser(settings["root"])):
                raise ValueError("set the agent folder first")
            services.start(name) if on else services.stop(name)
            enabled = set(settings["enabled"]) - {name} | ({name} if on else set())
            settings["enabled"] = [s for s in appcore.SERVICES if s in enabled]
            appcore.save_settings(settings)
        return guarded(fn)

    def open_dashboard(_):
        services.start("agents")
        if not services.wait_ready("agents"):
            raise ValueError(f"the dashboard did not start; see {appcore.HOME}/logs/agents.log")
        subprocess.run(["open", services.url("agents")])

    def open_status(_):
        if not services.running("status"):
            raise ValueError("turn on 'Device status server' first")
        subprocess.run(["open", services.url("status")])

    def edit_projects(_):
        if not os.path.exists(projects_file):
            with open(projects_file, "w") as f:
                f.write("# Add projects here. Example:\n#   - id: my-app\n#     repo: owner/my-app\n"
                        "#     status: active\nprojects: []\n")
        subprocess.run(["open", "-t", projects_file])

    def github_login(_):
        t = ask("GitHub token", "A fine-grained, read-only token. It is stored in your Keychain.", secure=True)
        if t:
            appcore.set_github_token(t)
            for name in appcore.SERVICES:
                if services.running(name):
                    services.stop(name)
                    services.start(name)
            alert("Saved", "The token is in your Keychain.")

    def relay_address(_):
        url = ask("Relay address", "https://<project>.vercel.app", default="https://")
        if url and url != "https://":
            relay.init(url)
            alert("Saved", f"Set the contents of {appcore.HOME}/relay-token as RELAY_MAC_TOKEN in Vercel.")

    def pair_local(_):
        code = Devices(appcore.HOME).pair("local")
        alert("Code for the status page", f"{code}\n\nValid for 10 minutes.")

    def pair_phone(_):
        alert("Code for your phone", f"{relay.pair('phone')}\n\nValid for 10 minutes.")

    devices_menu = rumps.MenuItem("Paired devices (relay)")

    def show_devices(devices, note=""):
        fill_device_menu(rumps, devices_menu, devices, on_remove, guarded(load_devices), note)

    def load_devices(_):
        try:
            show_devices(paired_devices())
        except SystemExit:
            show_devices([], "No relay address set")
        except Exception:
            show_devices([], "Could not read the list")
            raise

    def on_remove(d):
        def fn(_):
            if rumps.alert(title=f"Remove {d['name']}?", ok="Remove", cancel="Cancel",
                           message=f"{d['id']} loses access now. To use it again, pair it again.") != 1:
                return
            remove_device(d["id"])
            load_devices(None)
        return guarded(fn)

    def agent_folder(_):
        root = ask("Agent folder", "Agents can only start in folders inside this one.", default=settings["root"])
        if root:
            if not os.path.isdir(os.path.expanduser(root)):
                raise ValueError("that folder does not exist")
            settings["root"] = root
            appcore.save_settings(settings)
            if services.running("agents"):
                alert("Saved", "Quit and reopen AI Tasks to use the new folder.")

    def video_folder(_):
        folder = ask("Video folder", "The folder (your video repository) used for video production. "
                     "An empty folder is filled from the template.", default=media_setup.current() or "~/")
        if folder and folder != "~/":
            alert("Saved", media_setup.setup(folder))

    def blog_folder(_):
        folder = ask("Blog folder", "The folder (your blog repository) with posts written in Markdown. "
                     "An empty folder is filled from the template.", default=blog_setup.current() or "~/")
        if folder and folder != "~/":
            alert("Saved", blog_setup.setup(folder))

    def check_tools(_):
        settings["path"] = appcore.login_path()
        appcore.save_settings(settings)
        found = appcore.find_tools(settings["path"])
        alert("Tools", "\n".join(f"{k}: {v or 'not found'}" for k, v in found.items()))

    def login_item(_):
        appcore.set_login_item(not appcore.login_item_enabled())

    def quit_app(_):
        services.stop_all()
        rumps.quit_application()

    items = {n: rumps.MenuItem(titles[n], callback=toggle(n)) for n in titles}
    login = rumps.MenuItem("Start at login", callback=guarded(login_item))

    def refresh(_):
        for n, item in items.items():
            item.state = services.running(n)
        login.state = appcore.login_item_enabled()

    icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", "menubar.png")
    app = rumps.App("AI Tasks", icon=icon, template=True, quit_button=None)
    def item(title, fn):
        return rumps.MenuItem(title, callback=guarded(fn))

    app.menu = [
        item("Open AI Tasks", open_dashboard), None,
        {"Phone and devices": [
            *items.values(), None,
            item("Open device status page", open_status),
            item("Pairing code for that page", pair_local),
            item("Pairing code for phone (relay)", pair_phone),
            devices_menu,
            item("Set relay address…", relay_address)]},
        {"Settings": [
            item("Set GitHub token…", github_login),
            item("Set agent folder…", agent_folder),
            item("Set video folder…", video_folder),
            item("Set blog folder…", blog_folder),
            item("Edit project list file", edit_projects),
            item("Check tools", check_tools)]},
        login, None, rumps.MenuItem("Quit", callback=quit_app),
    ]
    signal.signal(signal.SIGTERM, lambda *a: (services.stop_all(), os._exit(0)))
    for name in dict.fromkeys(["agents", *settings["enabled"]]):
        try:
            services.start(name)
        except OSError:
            pass
    refresh(None)
    rumps.Timer(refresh, 3).start()
    show_devices([], "Choose Refresh list")

    def first_devices(timer):
        timer.stop()
        try:
            load_devices(None)
        except Exception:               # offline at start: the menu says so, no dialog
            pass

    rumps.Timer(first_devices, 1).start()
    if first_run:
        missing = [k for k, v in appcore.find_tools(settings["path"]).items() if not v]
        if missing:
            alert("Some tools were not found", ", ".join(missing) + "\n\nSee Settings → Check tools.")

    # clicking the app again in Finder or the Dock opens the dashboard
    def reopen(self, sender, has_windows):
        guarded(open_dashboard)(None)
        return False

    rumps.rumps.NSApp.applicationShouldHandleReopen_hasVisibleWindows_ = reopen
    if not quiet:                       # opened by hand: show the dashboard once it is ready
        def first_open(timer):
            timer.stop()
            guarded(open_dashboard)(None)

        rumps.Timer(first_open, 0.5).start()
    try:
        app.run()
    finally:
        services.stop_all()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--run"] and len(argv) > 1 and argv[1] in appcore.SERVICES:
        return run_service(argv[1], argv[2:])
    return menu_bar(quiet="--login" in argv)


if __name__ == "__main__":
    main()
