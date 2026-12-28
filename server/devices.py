"""Device pairing and tokens (SRS FR-34). Only hashes of codes and tokens are stored."""
import hashlib
import json
import os
import secrets
import tempfile
import threading
import time

CODE_TTL = 600
MAX_FAILS = 5
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Devices:
    def __init__(self, home):
        self.home = home
        self.lock = threading.Lock()
        self.fails = []                     # times of recent wrong codes, across all clients

    def _load(self, name):
        try:
            with open(os.path.join(self.home, name), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def _save(self, name, obj):
        os.makedirs(self.home, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.home)        # created with mode 0600
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1)
        os.replace(tmp, os.path.join(self.home, name))

    def pair(self, name):
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        with self.lock:
            codes = {k: v for k, v in self._load("codes.json").items() if v["expires"] > time.time()}
            codes[_sha(code)] = {"name": name, "expires": time.time() + CODE_TTL}
            self._save("codes.json", codes)
        return code

    def register(self, code):
        """Returns (http status, body)."""
        with self.lock:
            self.fails = [t for t in self.fails if t > time.time() - CODE_TTL]
            if len(self.fails) >= MAX_FAILS:
                return 429, {"error": "too_many_attempts"}
            codes = self._load("codes.json")
            entry = codes.pop(_sha(str(code).strip().upper()), None)
            if not entry or entry["expires"] < time.time():
                self.fails.append(time.time())
                return 400, {"error": "invalid_or_expired_code"}
            self._save("codes.json", codes)
            token, did = secrets.token_urlsafe(32), "dev-" + secrets.token_hex(4)
            devs = self._load("devices.json")
            devs[did] = {"name": entry["name"], "token_hash": _sha(token), "revoked": False}
            self._save("devices.json", devs)
            return 201, {"device_id": did, "token": token}

    def check(self, header):
        if not header.startswith("Bearer "):
            return None
        h = _sha(header[7:].strip())
        for did, d in self._load("devices.json").items():
            if secrets.compare_digest(d["token_hash"], h) and not d["revoked"]:
                return did
        return None

    def all(self):
        return self._load("devices.json")

    def revoke(self, did):
        with self.lock:
            devs = self._load("devices.json")
            if did not in devs:
                return False
            devs[did]["revoked"] = True
            self._save("devices.json", devs)
            return True
