"""Where the episode files live and how this channel is set up. Nothing personal is committed.

The folder is set with `server/media_setup.py use <folder>` (saved in ~/.ai-tasks/media.json).
Channel settings (name, id, languages, characters) come from <folder>/media.json, and
~/.ai-tasks/media.json may override them. The environment variables below override the folder.

PRODUCE_FLOW_ROOT   folder that holds videos/, characters/, scenario/ and scripts/
                    short-form episodes live in videos/shorts/ (videos/ if there is no shorts/)
PRODUCE_VIDEOS_DIR  optional: episode folder, e.g. <root>/videos/longform
"""
import json
import os
import sys

DEFAULTS = {"id": "videos", "name": "Videos", "languages": ["en", "ko"], "characters": {}}


def _env(name):
    v = os.environ.get(name, "").rstrip("/")
    return os.path.expanduser(v) if v else ""


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError as ex:
        sys.exit(f"{path} is not valid JSON: {ex}")
    return data if isinstance(data, dict) else {}


def _local():
    home = os.environ.get("TASKS_HOME", os.path.expanduser("~/.ai-tasks"))
    return _json(os.path.join(home, "media.json"))


def _root():
    v = _env("PRODUCE_FLOW_ROOT") or str(_local().get("root") or "").rstrip("/")
    return os.path.expanduser(v) if v else ""


def settings():
    local, root = _local(), _root()
    project = _json(os.path.join(root, "media.json")) if root else {}
    return {**DEFAULTS, **project, **{k: v for k, v in local.items() if k != "root"}}


def videos_dir():
    """"" when nothing is configured, so device commands such as revoke still work."""
    root = _root()
    if _env("PRODUCE_VIDEOS_DIR") or not root:
        return _env("PRODUCE_VIDEOS_DIR")
    shorts = os.path.join(root, "videos", "shorts")
    return shorts if os.path.isdir(shorts) else os.path.join(root, "videos")


def scenario_dir(videos):
    """scenario/ folder that matches an episode folder (videos/ or videos/<form>/)."""
    parent, form = os.path.split(videos.rstrip("/"))
    if form in ("shorts", "longform"):
        return os.path.join(os.path.dirname(parent), "scenario", form)
    return os.path.join(parent, "scenario")


def flow_root():
    videos = _env("PRODUCE_VIDEOS_DIR")
    root = _root()
    if videos and not _env("PRODUCE_FLOW_ROOT"):
        parent, form = os.path.split(videos)
        root = os.path.dirname(parent) if form in ("shorts", "longform") else parent
    if not root:
        sys.exit("no video folder: run server/media_setup.py use <folder> (see workers/media/README.md)")
    return root + "/"
