"""KEEP / REJECT marks, kept on the boot card (never on the photos, never deletes anything).

<data>/screen/apps/photos/marks/<vault id>/<session>.json: {stem: "keep" | "reject"}.
A reject is only a mark: the photo stays on the vault and is still backed up; the NAS
(or the XMP sidecars, when written) decides what to do with it.
"""

import json
import os

KEEP, REJECT = "keep", "reject"


def path(root, vault_id, rel):
    return os.path.join(root, vault_id or "none", rel.replace("/", "__") + ".json")


def load(root, vault_id, rel):
    try:
        with open(path(root, vault_id, rel)) as f:
            m = json.load(f)
        return {k: v for k, v in m.items() if v in (KEEP, REJECT)} if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def save(root, vault_id, rel, m):
    p = path(root, vault_id, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w") as f:
        json.dump(m, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(p + ".tmp", p)


def toggle(m, stem, value):
    """Set the mark, or clear it if it is already that."""
    if m.get(stem) == value:
        m.pop(stem)
    else:
        m[stem] = value
    return m
