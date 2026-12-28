"""Where the episode files live. Set on the Mac, so no personal path is committed.

PRODUCE_FLOW_ROOT   folder that holds videos/, characters/, scenario/ and scripts/
PRODUCE_VIDEOS_DIR  optional: videos folder, if it is not <root>/videos (the root is then its parent)
"""
import os
import sys


def _env(name):
    v = os.environ.get(name, "").rstrip("/")
    return os.path.expanduser(v) if v else ""


def videos_dir():
    """"" when nothing is configured, so device commands such as revoke still work."""
    root = _env("PRODUCE_FLOW_ROOT")
    return _env("PRODUCE_VIDEOS_DIR") or (os.path.join(root, "videos") if root else "")


def flow_root():
    videos = _env("PRODUCE_VIDEOS_DIR")
    root = _env("PRODUCE_FLOW_ROOT") or (os.path.dirname(videos) if videos else "")
    if not root:
        sys.exit("PRODUCE_FLOW_ROOT is not set (see workers/media/README.md)")
    return root + "/"
