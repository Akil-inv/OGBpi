"""Read /etc/field-offload.conf (simple KEY=value lines) for the Python parts."""

import os
import shlex

DEFAULTS = {
    "STATUS_DIR": "/run/field-offload",
    "VAULT_MOUNT": "/mnt/vault",
    "WEB_PORT": "80",
    "SCREEN_DIM_AFTER": "60",
}


def load(path=None):
    path = path or os.environ.get("FO_CONFIG", "/etc/field-offload.conf")
    conf = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                if value.startswith("("):  # bash arrays are not needed here
                    continue
                try:
                    parts = shlex.split(value, comments=True)
                except ValueError:
                    continue
                conf[key.strip()] = parts[0] if parts else ""
    except OSError:
        pass
    return conf


def read_status(conf):
    import json

    try:
        with open(os.path.join(conf["STATUS_DIR"], "status.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"state": "idle"}


def read_history(conf, limit=20):
    """Last `limit` runs from DUMPS/history.tsv, newest first."""
    path = os.path.join(conf["VAULT_MOUNT"], "DUMPS", "history.tsv")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    if not lines:
        return []
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]
    return rows[::-1][:limit]
