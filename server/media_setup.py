#!/usr/bin/env python3
"""Choose the video production folder and create it from the template.

  media_setup.py use <folder>      # remember the folder; an empty or new one gets the template
  media_setup.py check <episode>   # check an episode's files, e.g. check E01-1
  media_setup.py show
"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.environ.get("TASKS_HOME", os.path.expanduser("~/.ai-tasks"))
TEMPLATES = (os.path.join(HERE, "..", "templates", "video-project"),
             os.path.join(HERE, "templates", "video-project"))          # inside the built app


def _config():
    try:
        with open(os.path.join(HOME, "media.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def current():
    return _config().get("root", "")


def setup(folder):
    folder = os.path.abspath(os.path.expanduser(folder))
    if os.path.exists(folder) and not os.path.isdir(folder):
        raise ValueError(f"{folder} is not a folder")
    existing = [n for n in os.listdir(folder) if n not in (".git", ".DS_Store")] if os.path.isdir(folder) else []
    if not existing:                                    # never write into a folder that has files
        template = next(t for t in TEMPLATES if os.path.isdir(t))
        shutil.copytree(template, folder, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        message = f"created from the template: {folder}"
    elif os.path.isdir(os.path.join(folder, "videos")):
        message = f"using your folder: {folder}"
    else:
        raise ValueError(f"{folder} has files but no videos/ folder. Choose an empty folder or a video project")
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    settings = {**_config(), "root": folder}            # read before the file is replaced
    fd, tmp = tempfile.mkstemp(dir=HOME)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(HOME, "media.json"))
    return message


def check(episode):
    """Problems with an episode's files; an empty list means it is ready for the frame stage."""
    sys.path.insert(0, os.path.join(HERE, "..", "workers", "media"))
    import gemini_frames
    import paths
    videos = paths.videos_dir()
    ep = os.path.join(videos, episode) if videos else ""
    if not os.path.isdir(ep):
        return [f"no episode folder {ep or '(no video folder set)'}"]
    problems, cuts = [], []
    try:
        with open(os.path.join(ep, "episode.json"), encoding="utf-8") as f:
            data = json.load(f)
        cuts = [c["cut"] for c in data["timeline"]]
        for lang, cfg in data["languages"].items():
            extra = sorted({v["cut"] for v in cfg.get("voice_lines", [])} - set(cuts))
            if extra:
                problems.append(f"episode.json {lang}: voice lines for cuts not in the timeline: {extra}")
    except (OSError, ValueError, KeyError, TypeError) as ex:
        problems.append(f"episode.json: {type(ex).__name__} {ex}")
    try:
        frames = gemini_frames.parse_keyframes(os.path.join(ep, "keyframes.md"))
        if set(cuts) - set(frames):
            problems.append(f"keyframes.md: no prompt for cuts {sorted(set(cuts) - set(frames))}")
        for spec in frames.values():
            if spec["ref"] and not os.path.exists(os.path.join(paths.flow_root(), "characters", spec["ref"])):
                problems.append(f"characters/{spec['ref']} is missing")
    except (OSError, RuntimeError) as ex:
        problems.append(f"keyframes.md: {ex}")
    try:
        with open(os.path.join(ep, "veo-prompts.md"), encoding="utf-8") as f:
            found = {int(n) for n in re.findall(r"^### Cut (\d+) \| Start Frame: \S+ \| Output: \S+", f.read(), re.M)}
        if set(cuts) - found:
            problems.append(f"veo-prompts.md: no prompt for cuts {sorted(set(cuts) - found)}")
    except OSError as ex:
        problems.append(f"veo-prompts.md: {ex}")
    return list(dict.fromkeys(problems))


def main(argv):
    try:
        if len(argv) == 2 and argv[0] == "use":
            print(setup(argv[1]))
        elif len(argv) == 2 and argv[0] == "check":
            problems = check(argv[1])
            print("\n".join(problems) or "ok")
            return 1 if problems else 0
        elif argv == ["show"]:
            print(current() or "not set")
        else:
            print(__doc__)
            return 2
    except ValueError as ex:
        print(ex)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
