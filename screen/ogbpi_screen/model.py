"""What the screen reads: status.json from the core, session folders on the vault
(read only), and the gate (the core's socket) for actions.

The screen never writes to the vault and never decides green/red: it shows what
the core wrote in status.json.
"""

import json
import os
import socket
import time

RUN = os.environ.get("OGBPI_RUN", "/run/ogbpi")
DATA = os.environ.get("OGBPI_DATA", "/var/lib/ogbpi")
PROTOCOL = 1

PHOTO_EXT = {".nef", ".nrw", ".jpg", ".jpeg", ".cr2", ".cr3", ".arw", ".raf", ".orf", ".rw2", ".dng", ".hif", ".heic"}


def read_status(path=None):
    path = path or os.path.join(RUN, "status.json")
    try:
        with open(path, "rb") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class Gate:
    """Client for the core's socket (same protocol as fo-ctl)."""

    def __init__(self, sock=None, log=None):
        self.sock = sock or os.environ.get("FO_SOCKET", os.path.join(RUN, "core.sock"))
        self.log = log or (lambda *a: None)

    def call(self, cmd, **args):
        req = dict(args, cmd=cmd, v=PROTOCOL)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(10)
                s.connect(self.sock)
                s.sendall((json.dumps(req) + "\n").encode())
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
            reply = json.loads(buf or b"{}")
        except (OSError, ValueError) as e:
            reply = {"ok": False, "error": f"core not reachable: {e}"}
        self.log(cmd, args, reply.get("ok"), reply.get("error"))
        return reply


def clock():
    """("IST", "14:32") in the rig's time zone."""
    t = time.localtime()
    return time.strftime("%Z", t), time.strftime("%H:%M", t)


def hm(ts):
    return time.strftime("%H:%M", time.localtime(ts)) if ts else ""


def day_label(ts):
    if not ts:
        return ""
    d = time.localtime(ts)
    today = time.localtime()
    if d.tm_yday == today.tm_yday and d.tm_year == today.tm_year:
        return "Today"
    y = time.localtime(time.time() - 86400)
    if d.tm_yday == y.tm_yday and d.tm_year == y.tm_year:
        return "Yesterday"
    return time.strftime("%d %b", d)


# --- sessions on the vault (read only) -------------------------------------------

def _session_txt(path):
    info = {}
    try:
        with open(os.path.join(path, "SESSION.txt"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if ":" in line and not line.startswith(" "):
                    k, v = line.split(":", 1)
                    info[k.strip().lower()] = v.strip()
    except OSError:
        pass
    return info


def _owner(path):
    try:
        with open(os.path.join(path, ".offload", "owner.jsonl"), encoding="utf-8", errors="replace") as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
        for ln in reversed(lines):
            try:
                return json.loads(ln)["owner"]
            except (ValueError, KeyError):
                continue
    except OSError:
        pass
    return None


def session_files(vault, rel):
    """Photos of a session in card order (from the manifest, so only proven copies)."""
    base = os.path.join(vault, rel)
    out = []
    try:
        with open(os.path.join(base, ".offload", "manifest.xxh128"), encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                if "  " not in line or line.startswith("\\"):
                    continue
                name = line.split("  ", 1)[1]
                if os.path.splitext(name)[1].lower() in PHOTO_EXT:
                    out.append(name)
    except OSError:
        pass
    return out


def sessions(vault):
    """Sessions on the vault, newest first: dicts with rel, name, owner, card, files, at."""
    out = []
    dumps = os.path.join(vault, "DUMPS")
    try:
        names = os.listdir(dumps)
    except OSError:
        return out
    for n in names:
        p = os.path.join(dumps, n)
        if not os.path.isdir(os.path.join(p, ".offload")):
            continue
        info = _session_txt(p)
        try:
            at = os.stat(os.path.join(p, ".offload")).st_mtime
        except OSError:
            at = 0
        files = info.get("files", "").split(" ")[0]
        out.append({
            "rel": f"DUMPS/{n}",
            "name": n,
            "owner": _owner(p) or info.get("owner", "Unassigned"),
            "card": info.get("card", "").split(" (")[0],
            "files": int(files) if files.isdigit() else None,
            "inserted": info.get("inserted", ""),
            "at": at,
        })
    out.sort(key=lambda x: x["name"], reverse=True)
    return out


def session_proof(vault, rel):
    """What the backup recorded for each photo of a session: {name: hash}, {name: damaged record}."""
    base = os.path.join(vault, rel, ".offload")
    hashes, damaged = {}, {}
    try:
        with open(os.path.join(base, "manifest.xxh128"), encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                if "  " in line and not line.startswith("\\"):
                    h, name = line.split("  ", 1)
                    hashes[name] = h
    except OSError:
        pass
    try:
        with open(os.path.join(base, "damaged.jsonl"), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("file"):
                    damaged[d["file"]] = d
    except OSError:
        pass
    return hashes, damaged
