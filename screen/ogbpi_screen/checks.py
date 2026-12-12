"""Shot checks, first pass: the light ones (docs/DECISIONS.md, Module 2).

Reads the camera's own data with exiftool, never decodes a photo. Per session:
  - manual focus: photos the camera recorded in manual focus
  - JPEG only: the camera was set to JPEG without RAW (from the camera's Quality
    setting, never guessed from missing files: one slot may hold the RAWs)
  - camera clock ahead: photos dated after the backup (only when the rig's clock
    is trusted; a clock that is behind can't be told from photos taken earlier)
  - bursts: 3 or more frames less than a second apart
  - frame numbers per camera, so gaps between cards can be found
Across sessions: a gap between the last frame of one card and the first of the
next from the same camera ("a card not backed up?"). Card health and the space
forecast come from the run history (no photo is read for them).

Runs as its own low-priority process, started by the screen when nothing is
copying and stopped when a card goes in:
    python3 -m ogbpi_screen.checks VAULT_PATH OUT_DIR [--clock-ok]
Reads the vault only. Results: OUT_DIR/<session folder>.json on the boot card.
A failure here never changes green / red.
"""

import calendar
import json
import os
import re
import subprocess
import sys
import time

from . import geotag, imagecheck
from .model import session_files

VERSION = 4
RAW_EXT = (".nef", ".nrw", ".dng")
BURST_GAP_S = 1.0
BURST_MIN = 3
CLOCK_AHEAD_S = 600
BATCH = 200
EXIF_TAGS = ["-Model", "-SerialNumber", "-FocusMode", "-Quality", "-DateTimeOriginal", "-SubSecTimeOriginal",
             "-OffsetTimeOriginal"]
FRAME = re.compile(r"(\d{4})$")
FOLDER = re.compile(r"^(\d{3})")


# ---- reading ----------------------------------------------------------------------------

def exiftool(paths):
    """{path: tags} for the files, read in batches. Raises OSError if exiftool is missing."""
    out = {}
    for i in range(0, len(paths), BATCH):
        part = paths[i:i + BATCH]
        r = subprocess.run(["exiftool", "-j", "-fast", "-q", "-q", *EXIF_TAGS, *part],
                           capture_output=True, timeout=600)
        try:
            rows = json.loads(r.stdout.decode("utf-8", "replace") or "[]")
        except ValueError:
            rows = []
        for row in rows:
            out[row.get("SourceFile")] = row
    return out


def frame_key(rel):
    """DCIM/100NCZ_8/DSC_3458.NEF -> (100, 3458): folder and file number, or None when
    the file isn't where a camera puts it (DCIM/<3 digits>...)."""
    parts = rel.replace("\\", "/").split("/")
    m = FRAME.search(os.path.splitext(parts[-1])[0])
    if not m or len(parts) < 3 or parts[-3].upper() != "DCIM":
        return None
    f = FOLDER.match(parts[-2])
    return (int(f.group(1)), int(m.group(1))) if f else None


def taken_at(tags):
    """DateTimeOriginal (+ sub-seconds) as seconds, in the rig's local time, or None."""
    s = str(tags.get("DateTimeOriginal") or "")
    try:
        t = time.mktime(time.strptime(s[:19], "%Y:%m:%d %H:%M:%S"))
    except ValueError:
        return None
    sub = str(tags.get("SubSecTimeOriginal") or "")
    if sub.isdigit():
        t += float("0." + sub)
    return t


# ---- one session --------------------------------------------------------------------------

def utc_of(tags):
    """When the photo was taken, as UTC seconds: from the camera's own zone when it records
    one (OffsetTimeOriginal), else the rig's zone. None without a date."""
    s = str(tags.get("DateTimeOriginal") or "")
    off = str(tags.get("OffsetTimeOriginal") or "")
    m = re.match(r"^([+-])(\d\d):(\d\d)$", off)
    if not m:
        return taken_at(tags)
    try:
        t = calendar.timegm(time.strptime(s[:19], "%Y:%m:%d %H:%M:%S"))
    except ValueError:
        return None
    sign = 1 if m.group(1) == "+" else -1
    return t - sign * (int(m.group(2)) * 3600 + int(m.group(3)) * 60)


def check_session(files, tags, copied_at, clock_ok):
    """files: names in the session (card order); tags: {name: exiftool row}."""
    manual, jpeg_only, frames, times = [], [], {}, []
    cameras = {}
    newest = None
    # A JPEG with a RAW of the same name next to it is never "JPEG only", whatever
    # its Quality tag says (not yet seen how each camera marks RAW+JPEG).
    raws = {os.path.splitext(n)[0].lower() for n in files
            if os.path.splitext(n)[1].lower() in RAW_EXT}
    last_raw = {}  # camera -> newest RAW's time: JPEGs before it are old settings, not today's
    for name in files:
        t = tags.get(name) or {}
        if os.path.splitext(name)[1].lower() in RAW_EXT:
            cam = " ".join(str(t.get(k) or "") for k in ("Model", "SerialNumber")).strip() or "camera"
            ts = taken_at(t)
            last_raw[cam] = max(last_raw.get(cam, float("-inf")), ts if ts is not None else float("inf"))
    for name in files:
        t = tags.get(name) or {}
        cam = " ".join(str(t.get(k) or "") for k in ("Model", "SerialNumber")).strip() or "camera"
        cameras[cam] = cameras.get(cam, 0) + 1
        focus = str(t.get("FocusMode") or "").strip().lower()
        if focus in ("manual", "mf") or focus.startswith("manual"):
            manual.append(name)
        q = str(t.get("Quality") or "").strip().lower()
        ext = os.path.splitext(name)[1].lower()
        ts = taken_at(t)
        after_raw = cam not in last_raw or (ts is not None and ts > last_raw[cam])
        if (q and "raw" not in q and ext in (".jpg", ".jpeg") and after_raw
                and os.path.splitext(name)[0].lower() not in raws):
            jpeg_only.append(name)
        k = frame_key(name)
        if k is not None and cam != "camera":
            frames.setdefault(f"{cam}\t{k[0]}", []).append(k[1])
        if ts is not None:
            times.append((ts, name))
            newest = ts if newest is None else max(newest, ts)
    # Bursts: runs of frames less than a second apart (RAW+JPEG pairs count once).
    seen, bursts, members, run = set(), [], [], []
    for ts, name in sorted(times):
        stem = os.path.splitext(name)[0]
        if stem in seen:
            continue
        seen.add(stem)
        if run and ts - run[-1][0] <= BURST_GAP_S:
            run.append((ts, name))
        else:
            if len(run) >= BURST_MIN:
                bursts.append([run[0][1], len(run)])
                members.append([os.path.splitext(n)[0] for _t, n in run])
            run = [(ts, name)]
    if len(run) >= BURST_MIN:
        bursts.append([run[0][1], len(run)])
        members.append([os.path.splitext(n)[0] for _t, n in run])
    utc, cam_of = {}, {}
    for name in files:
        t = tags.get(name) or {}
        cam = " ".join(str(t.get(k) or "") for k in ("Model", "SerialNumber")).strip()
        if cam:
            cam_of.setdefault(os.path.splitext(name)[0], cam)
        u = utc_of(tags.get(name) or {})
        if u is not None:
            utc.setdefault(os.path.splitext(name)[0], round(u, 2))
    ahead = None
    if clock_ok and newest is not None and copied_at and newest - copied_at > CLOCK_AHEAD_S:
        ahead = int(newest - copied_at)
    return {
        "version": VERSION,
        "files": len(files),
        "read": sum(1 for n in files if n in tags),
        "cameras": cameras,
        "manual_focus": manual,
        "jpeg_only": jpeg_only,
        "clock_ahead_s": ahead,
        "bursts": bursts,
        "burst_stems": members,
        "utc": utc,
        "cameras_of": cam_of,
        "frames": {cam: [min(v), max(v), len(set(v))] for cam, v in frames.items()},
    }


# ---- across sessions ----------------------------------------------------------------------------

def card_gaps(results):
    """Gaps between cards of the same camera, within one DCIM folder:
    [(camera, folder, after_frame, before_frame, session_before)].

    results: {session: result}, sessions named so that they sort by time.
    """
    by_key = {}
    for sess in sorted(results):
        if (results[sess].get("version") or 0) < 2:
            continue  # frame numbers counted another way: wait for the re-check
        for key, (lo, hi, _n) in (results[sess].get("frames") or {}).items():
            by_key.setdefault(key, []).append((lo, hi, sess))
    out = []
    for key, spans in by_key.items():
        cam, _, folder = key.partition("\t")
        spans.sort()
        for (lo1, hi1, s1), (lo2, hi2, s2) in zip(spans, spans[1:]):
            if lo2 > hi1 + 1:
                out.append((cam, folder, hi1, lo2, s2))
    return out


def card_health(history):
    """Cards that read much slower than before, or needed re-copies. [(label, card_id, text)]."""
    out = []
    best = {}
    for h in sorted((h for h in history if h.get("kind") == "backup"), key=lambda h: h.get("at", 0)):
        cid = h.get("card_id")
        speed = h.get("card_read_mb_s")
        big = (h.get("bytes") or 0) >= 500e6  # small top-ups say nothing about speed
        usb = h.get("card_usb_mbps")
        if h.get("recopies"):
            out.append((h.get("label"), cid, f"needed {h['recopies']} re-read(s): the card may be failing"))
        if not (cid and speed and big):
            continue
        key = (cid, usb)
        if key in best and speed < 0.6 * best[key]:
            out.append((h.get("label"), cid, f"read at {speed:.0f} MB/s, was {best[key]:.0f}: the card may be wearing"))
        best[key] = max(best.get(key, 0), speed)
    return out


def space_forecast(history, free_bytes):
    """About how many more cards fit, from the size of recent real backups. None if unknown."""
    sizes = [h.get("bytes") for h in history if h.get("kind") == "backup" and (h.get("bytes") or 0) > 100e6][:10]
    if not sizes or free_bytes is None:
        return None
    avg = sum(sizes) / len(sizes)
    return int(max(0, free_bytes) // avg)


# ---- the process -----------------------------------------------------------------------------

def result_path(out_dir, rel):
    return os.path.join(out_dir, rel.replace("/", "__") + ".json")


def pending(vault, out_dir):
    """Sessions with no result yet, or one older than the session's manifest."""
    todo = []
    dumps = os.path.join(vault, "DUMPS")
    try:
        names = sorted(os.listdir(dumps), reverse=True)  # newest first
    except OSError:
        return todo
    for n in names:
        rel = f"DUMPS/{n}"
        try:
            mt = os.stat(os.path.join(vault, rel, ".offload", "manifest.xxh128")).st_mtime
        except OSError:
            continue
        try:
            done = os.stat(result_path(out_dir, rel)).st_mtime
        except OSError:
            done = 0
        if done and done >= mt:
            try:
                with open(result_path(out_dir, rel)) as f:
                    done = done if (json.load(f).get("version") or 0) >= VERSION else 0
            except (OSError, ValueError, AttributeError):
                done = 0
        if done < mt:
            todo.append(rel)
    return todo


def progress(out_dir, stage, rel="", done=0, total=0):
    """What the checks are doing now, for the screen's background line (boot card, tiny)."""
    p = os.path.join(out_dir, "progress.json")
    try:
        with open(p + ".tmp", "w") as f:
            json.dump({"stage": stage, "session": rel, "done": done, "total": total, "at": int(time.time())}, f)
        os.replace(p + ".tmp", p)
    except OSError:
        pass


def run(vault, out_dir, clock_ok):
    os.makedirs(out_dir, exist_ok=True)
    todo = pending(vault, out_dir)
    for i, rel in enumerate(todo):
        progress(out_dir, "camera data", rel, i, len(todo))
        files = session_files(vault, rel)
        base = os.path.join(vault, rel)
        try:
            rows = exiftool([os.path.join(base, f) for f in files])
        except (OSError, subprocess.SubprocessError) as e:
            print(f"checks: exiftool not usable: {e}", file=sys.stderr)
            return 2
        tags = {os.path.relpath(p, base): row for p, row in rows.items() if p}
        try:
            copied_at = os.stat(os.path.join(base, ".offload", "manifest.xxh128")).st_mtime
        except OSError:
            copied_at = None
        res = check_session(files, tags, copied_at, clock_ok)
        res["session"] = rel
        res["checked_at"] = int(time.time())
        p = result_path(out_dir, rel)
        with open(p + ".tmp", "w") as f:
            json.dump(res, f)
        os.replace(p + ".tmp", p)
    light = load_results(out_dir)
    progress(out_dir, "places")
    geotag.run(vault, out_dir, light)
    # Image checks last (the slow part), newest backup first; saved as they go.
    try:
        imagecheck._np()
    except ImportError:
        print("checks: numpy missing: image checks skipped", file=sys.stderr)
        return 3
    for rel in sorted(light, reverse=True):
        files = session_files(vault, rel)
        if not imagecheck.complete(imagecheck.load(out_dir, rel), files):
            imagecheck.analyse_session(vault, rel, files, out_dir,
                                       on_photo=lambda d, t, rel=rel: progress(out_dir, "images", rel, d, t))
    progress(out_dir, "done")
    return 0


def load_results(out_dir):
    """{session rel: result} from the boot card."""
    out = {}
    try:
        names = os.listdir(out_dir)
    except OSError:
        return out
    for n in names:
        # Only the per-session results ("DUMPS__....json"), not the bookkeeping files.
        if not n.startswith("DUMPS__") or not n.endswith(".json") or n.endswith((".img.json", ".geo.json")):
            continue
        try:
            with open(os.path.join(out_dir, n)) as f:
                r = json.load(f)
            out[r["session"]] = r
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def main(argv=None):
    a = argv if argv is not None else sys.argv[1:]
    if len(a) < 2:
        print("usage: python3 -m ogbpi_screen.checks VAULT OUT_DIR [--clock-ok]", file=sys.stderr)
        return 2
    return run(a[0], a[1], "--clock-ok" in a)


if __name__ == "__main__":
    sys.exit(main())


# ---- findings for the screen ---------------------------------------------------------------------

def _model(cam):
    """'NIKON D750 3012345' -> 'NIKON D750' (the serial is for telling two bodies apart)."""
    parts = cam.split()
    return " ".join(parts[:-1]) if len(parts) > 1 and parts[-1].isdigit() else cam


def findings(results, history):
    """(key, text, detail) for everything worth telling the user. Keys never repeat for the same thing."""
    out = []
    for sess in sorted(results):
        r = results[sess]
        cams = r.get("cameras") or {}
        cam = _model(max(cams, key=cams.get)) if cams else "Camera"
        n = len(r.get("manual_focus") or [])
        if n:
            out.append((f"mf:{sess}", f"{n} photo{'s' if n != 1 else ''} in manual focus ({cam})",
                        "If not on purpose: check the AF/M switch"))
        n = len(r.get("jpeg_only") or []) if (r.get("version") or 0) >= 2 else 0
        if n:
            out.append((f"jpeg:{sess}", f"{cam} is set to JPEG only ({n} photo{'s' if n != 1 else ''})",
                        "No RAW files: set image quality to RAW if you want them"))
        ahead = r.get("clock_ahead_s")
        if ahead:
            h = ahead / 3600
            span = f"{h:.0f} h" if h >= 1 else f"{ahead // 60} min"
            out.append((f"clock:{sess}", f"{cam} clock is {span} ahead",
                        "Set the camera's date, time and zone: photos are dated wrong"))
    for cam, folder, a, b, sess in card_gaps(results):
        lo, hi = a + 1, b - 1
        frames = f"Frame {lo}" if lo == hi else f"Frames {lo}–{hi}"
        out.append((f"gap:{cam}:{folder}:{a}:{b}", f"{frames} of the {_model(cam)} are not on the vault",
                    "On a card not backed up yet, or deleted in the camera"))
    for label, cid, text in card_health(history):
        out.append((f"card:{cid}:{text}", f"Card {label or cid}: {text.split(':')[0]}",
                    text.split(": ", 1)[1] if ": " in text else ""))
    return out
