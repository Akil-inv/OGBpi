"""Review notes onto the vault: marks and check results, as metadata that travels with
the photos (`<session>/.offload/review.jsonl`, written by the core, append-only).

What goes there, one JSON line per photo and change:
  {"kind": "mark", "file": "<stem>", "mark": "keep" | "reject" | null, "at": ...}
  {"kind": "checks", "v": 1, "file": "<stem>", "flags": [...], "measure": {...},
   "place": [lat, lon, gap_s] | null, "at": ...}
<stem> is the photo's path in the session without the extension (a RAW+JPEG pair is
one photo). The last line about a file is the current one. Nothing is ever rewritten;
what to make of it (XMP sidecars for Bridge, a catalogue on the NAS) is decided later.

Only changes are sent: what was sent is remembered on the boot card
(<checks dir>/published.json).
"""

import json
import os

from . import checks, geotag, imagecheck, marks

NOTE_V = 1
BATCH_BYTES = 48_000  # the core reads requests up to 64 KB


def _load(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, d):
    with open(path + ".tmp", "w") as f:
        json.dump(d, f)
    os.replace(path + ".tmp", path)


def _key(note):
    return json.dumps({k: v for k, v in note.items() if k != "at"}, sort_keys=True)


def wanted(vault, checks_dir, marks_root, vault_id, only=None):
    """{session rel: {state key: note}}: what the vault should say now."""
    out = {}
    light = checks.load_results(checks_dir)
    for rel, res in light.items():
        if only and rel != only:
            continue
        img = imagecheck.load(checks_dir, rel)
        if not imagecheck.complete(img, checks.session_files(vault, rel)):
            continue  # results go out once the session is measured
        flags = imagecheck.flags(img, res.get("burst_stems"))
        places = (geotag.load(checks_dir, rel) or {}).get("places") or {}
        notes = out.setdefault(rel, {})
        for stem, m in sorted((img.get("photos") or {}).items()):
            notes["c:" + stem] = {"kind": "checks", "v": NOTE_V, "file": stem, "flags": flags.get(stem, []),
                                  "measure": m, "place": places.get(stem)}
    root = os.path.join(marks_root, vault_id or "none")
    try:
        names = os.listdir(root)
    except OSError:
        names = []
    for n in names:
        if n.endswith(".json"):
            rel = n[:-5].replace("__", "/")
            if only and rel != only:
                continue
            for stem, mark in marks.load(marks_root, vault_id, rel).items():
                out.setdefault(rel, {})["m:" + stem] = {"kind": "mark", "file": stem, "mark": mark}
    return out


def sync(gate, vault, checks_dir, marks_root, vault_id, only=None):
    """Send what changed. Returns the number of notes written (stops at the first refusal)."""
    if not (vault and checks_dir and vault_id):
        return 0
    state_path = os.path.join(checks_dir, "published.json")
    state = _load(state_path)
    want = wanted(vault, checks_dir, marks_root, vault_id, only)
    # A mark that was cleared is sent once as null.
    for rel, sent in state.items():
        if only and rel != only:
            continue
        for k in sent:
            if k.startswith("m:") and k not in want.get(rel, {}):
                want.setdefault(rel, {})[k] = {"kind": "mark", "file": k[2:], "mark": None}
    written = 0
    for rel, notes in sorted(want.items()):
        sent = state.setdefault(rel, {})
        todo = [(k, n) for k, n in sorted(notes.items()) if sent.get(k) != _key(n)]
        while todo:
            batch, size = [], 0
            while todo and (not batch or size + len(json.dumps(todo[0][1])) < BATCH_BYTES):
                batch.append(todo.pop(0))
                size += len(json.dumps(batch[-1][1])) + 2
            r = gate.call("review-note", session=rel.split("/", 1)[-1], notes=[n for _k, n in batch])
            if not r.get("ok"):
                _save(state_path, state)
                return written
            for k, n in batch:
                if n["kind"] == "mark" and n["mark"] is None:
                    sent.pop(k, None)
                else:
                    sent[k] = _key(n)
            written += len(batch)
    os.makedirs(checks_dir, exist_ok=True)
    _save(state_path, state)
    return written
