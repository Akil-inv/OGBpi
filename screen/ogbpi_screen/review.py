"""Review notes onto the vault: marks and check results, as metadata that travels with
the photos (`<session>/.offload/review.jsonl`, written by the core, append-only).

What goes there, one JSON line per photo and change:
  {"kind": "mark", "file": "<stem>", "mark": "keep" | "reject" | null, "at": ...}
  {"kind": "checks", "v": 2, "file": "<stem>", "files": [names], "camera": "...",
   "taken_utc": ..., "manual_focus": bool, "jpeg_only": bool, "burst": [first, n] | null,
   "flags": [...], "measure": {...}, "place": [lat, lon, gap_s] | null, "at": ...}
  {"kind": "session", "v": 2, "cameras": {...}, "clock_ahead_s": ..., "bursts": n,
   "findings": [text, ...], "at": ...}
<stem> is the photo's path in the session without the extension (a RAW+JPEG pair is
one photo). The last line about a file is the current one. Nothing is ever rewritten;
what to make of it (XMP sidecars for Bridge, a catalogue on the NAS) is decided later.

Only changes are sent: what was sent is remembered on the boot card
(<checks dir>/published.json).
"""

import json
import os

from . import checks, geotag, imagecheck, marks

NOTE_V = 2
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


def wanted(vault, checks_dir, marks_root, vault_id, only=None, history=()):
    """{session rel: {state key: note}}: what the vault should say now."""
    out = {}
    light = checks.load_results(checks_dir)
    found = {}
    for key, text, detail in checks.findings(light, list(history)):
        rel = key.split(":", 1)[1] if key.split(":", 1)[0] in ("mf", "jpeg", "clock") else None
        if rel in light:
            found.setdefault(rel, []).append(f"{text}. {detail}" if detail else text)
    for cam, _folder, a, b, rel in checks.card_gaps(light):
        lo, hi = a + 1, b - 1
        found.setdefault(rel, []).append(
            f"{'Frame ' + str(lo) if lo == hi else f'Frames {lo}-{hi}'} of the {cam} not on the vault before this card")
    for rel, res in light.items():
        if only and rel != only:
            continue
        img = imagecheck.load(checks_dir, rel)
        if not imagecheck.complete(img, checks.session_files(vault, rel)):
            continue  # results go out once the session is measured
        files = checks.session_files(vault, rel)
        flags = imagecheck.flags(img, res.get("burst_stems"))
        places = (geotag.load(checks_dir, rel) or {}).get("places") or {}
        by_stem = {}
        for f in files:
            by_stem.setdefault(os.path.splitext(f)[0], []).append(f)
        mf = {os.path.splitext(f)[0] for f in res.get("manual_focus") or []}
        jpeg = {os.path.splitext(f)[0] for f in res.get("jpeg_only") or []}
        burst_of = {}
        for b in res.get("burst_stems") or []:
            for s in b:
                burst_of[s] = [b[0], len(b)]
        cams = res.get("cameras_of") or {}
        notes = out.setdefault(rel, {})
        notes["s:"] = {"kind": "session", "v": NOTE_V, "cameras": res.get("cameras") or {},
                       "clock_ahead_s": res.get("clock_ahead_s"), "bursts": len(res.get("burst_stems") or []),
                       "findings": found.get(rel, [])}
        for stem, m in sorted((img.get("photos") or {}).items()):
            notes["c:" + stem] = {"kind": "checks", "v": NOTE_V, "file": stem, "files": by_stem.get(stem, []),
                                  "camera": cams.get(stem), "taken_utc": (res.get("utc") or {}).get(stem),
                                  "manual_focus": stem in mf, "jpeg_only": stem in jpeg,
                                  "burst": burst_of.get(stem), "flags": flags.get(stem, []),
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


def sync(gate, vault, checks_dir, marks_root, vault_id, only=None, history=()):
    """Send what changed. Returns the number of notes written (stops at the first refusal)."""
    if not (vault and checks_dir and vault_id):
        return 0
    state_path = os.path.join(checks_dir, "published.json")
    state = _load(state_path)
    want = wanted(vault, checks_dir, marks_root, vault_id, only, history)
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
