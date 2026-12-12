"""Image checks (second pass): exposure, sharpness, shake, best frame of a burst.

Each photo's embedded preview is decoded at about 1000 px wide (libjpeg scaling, as
for the thumbnails) and measured around the focus point: from the camera's AF data
when it has it, else the sharpest part of the frame (usually the subject).

Measures, per photo:
  sharp   variance of the Laplacian in the focus region (higher = more detail)
  dir     gradient energy in 4 directions (across, down, two diagonals); compared with
          the best frame of the same burst, a frame that lost much more detail in one
          direction than in the others was shaken (defocus loses about evenly)
  hi, lo  share of the frame that is clipped white / crushed black
  hi_af   share clipped white in the focus region
  mean    mean brightness of the frame (0-255)

"Soft" is never an absolute number (it depends on the subject, lens and ISO): a frame
is soft when it is much less sharp than the best frame of its burst, or, outside a
burst, than most photos of the same backup. "Shake?" only within a burst (it needs the
same scene, sharp, to compare with), and only as a hint.

Results on the boot card next to the light checks: <session>.img.json, written as the
work goes, so a run stopped at any moment carries on where it was.
"""

import io
import json
import os
import subprocess
import time

from PIL import Image

from . import thumbs

VERSION = 1
SIZE = (1024, 1024)
SAVE_EVERY = 20
RAW_EXT = (".nef", ".nrw", ".dng", ".cr2", ".cr3", ".arw", ".raf", ".orf", ".rw2")
AF_TAGS = ["-AFAreaXPosition", "-AFAreaYPosition", "-AFImageWidth", "-AFImageHeight"]

# Thresholds (a frame is flagged only when clearly off).
BLOWN_FRAME = 0.10      # 10% of the frame clipped white
BLOWN_AF = 0.05         # or 5% of the subject
DARK_MEAN = 30          # frame mean below this (0-255) ...
DARK_LO = 0.25          # ... with a quarter of it crushed black
SOFT_IN_BURST = 0.40    # below 40% of the burst's best
SOFT_IN_SESSION = 0.25  # below 25% of the session's median (needs SESSION_MIN photos)
SESSION_MIN = 8
SHAKE_RATIO = 1.6       # detail lost in the worst direction / in the best direction


def _np():
    import numpy  # noqa: PLC0415 - optional: only the image pass needs it
    return numpy


def grey(path):
    """The photo's preview as a float grey array about 1000 px wide, or None."""
    data = thumbs.preview_bytes(path)
    if not data:
        return None
    im = Image.open(io.BytesIO(data))
    im.draft("L", SIZE)
    im = im.convert("L")
    im.thumbnail(SIZE, Image.Resampling.BILINEAR)
    np = _np()
    return np.asarray(im, dtype=np.float32)


def _lap(g):
    return g[1:-1, :-2] + g[1:-1, 2:] + g[:-2, 1:-1] + g[2:, 1:-1] - 4 * g[1:-1, 1:-1]


def focus_box(g, af=None):
    """(y0, y1, x0, x1, from_af) of the focus region."""
    h, w = g.shape
    bw, bh = max(16, w // 5), max(16, h // 5)
    if af:
        cx, cy = af
        x0 = int(min(max(cx * w - bw / 2, 0), w - bw))
        y0 = int(min(max(cy * h - bh / 2, 0), h - bh))
        return y0, y0 + bh, x0, x0 + bw, True
    # No AF data: the sharpest tile of a 5 x 5 grid.
    np = _np()
    lap = np.abs(_lap(g))
    best, box = -1.0, (0, bh, 0, bw)
    for ty in range(5):
        for tx in range(5):
            y0, x0 = ty * h // 5, tx * w // 5
            v = float(lap[y0:min(y0 + bh, lap.shape[0]), x0:min(x0 + bw, lap.shape[1])].mean())
            if v > best:
                best, box = v, (y0, y0 + bh, x0, x0 + bw)
    return (*box, False)


def measure(g, af=None):
    np = _np()
    y0, y1, x0, x1, from_af = focus_box(g, af)
    r = g[y0:y1, x0:x1]
    lap = _lap(r)
    gx = np.abs(r[:, 1:] - r[:, :-1]).mean()
    gy = np.abs(r[1:, :] - r[:-1, :]).mean()
    gd = np.abs(r[1:, 1:] - r[:-1, :-1]).mean() / 1.4142
    ga = np.abs(r[1:, :-1] - r[:-1, 1:]).mean() / 1.4142
    e = [float(v) for v in (gx, gy, gd, ga)]
    return {
        "sharp": round(float(lap.var()), 2),
        "dir": [round(v, 3) for v in e],
        "hi": round(float((g >= 250).mean()), 4),
        "lo": round(float((g <= 5).mean()), 4),
        "hi_af": round(float((r >= 250).mean()), 4),
        "mean": round(float(g.mean()), 1),
        "af": from_af,
        "box": [round(x0 / g.shape[1], 3), round(y0 / g.shape[0], 3),
                round(x1 / g.shape[1], 3), round(y1 / g.shape[0], 3)],
    }


def af_points(paths):
    """{path: (x, y) as fractions of the frame} from the camera's AF data (exiftool, numbers)."""
    out = {}
    if not paths:
        return out
    try:
        r = subprocess.run(["exiftool", "-j", "-n", "-fast", "-q", "-q", *AF_TAGS, *paths],
                           capture_output=True, timeout=600)
        rows = json.loads(r.stdout.decode("utf-8", "replace") or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        return out
    for row in rows:
        try:
            x, y = float(row["AFAreaXPosition"]), float(row["AFAreaYPosition"])
            w, h = float(row["AFImageWidth"]), float(row["AFImageHeight"])
        except (KeyError, TypeError, ValueError):
            continue
        if w > 0 and h > 0 and 0 <= x <= w and 0 <= y <= h:
            out[row.get("SourceFile")] = (x / w, y / h)
    return out


# ---- which file stands for a photo ----------------------------------------------------------

def stems(files):
    """{stem: the file to analyse}: one per photo; of a RAW+JPEG pair, the JPEG (no TIFF to parse)."""
    out = {}
    for name in files:
        stem, ext = os.path.splitext(name)
        ext = ext.lower()
        if stem not in out or (ext in (".jpg", ".jpeg") and os.path.splitext(out[stem])[1].lower() in RAW_EXT):
            out[stem] = name
    return out


# ---- running ------------------------------------------------------------------------------------

def result_path(out_dir, rel):
    return os.path.join(out_dir, rel.replace("/", "__") + ".img.json")


def load(out_dir, rel):
    try:
        with open(result_path(out_dir, rel)) as f:
            r = json.load(f)
        return r if r.get("version") == VERSION else None
    except (OSError, ValueError):
        return None


def save(out_dir, rel, res):
    p = result_path(out_dir, rel)
    with open(p + ".tmp", "w") as f:
        json.dump(res, f)
    os.replace(p + ".tmp", p)


def complete(res, files):
    return bool(res) and set(stems(files)) <= set(res.get("photos") or {})


def analyse_session(vault, rel, files, out_dir, should_stop=lambda: False, on_photo=None):
    """Measure every photo not measured yet. Returns the result (possibly partial)."""
    res = load(out_dir, rel) or {"version": VERSION, "session": rel, "photos": {}}
    todo = [(s, n) for s, n in sorted(stems(files).items()) if s not in res["photos"]]
    base = os.path.join(vault, rel)
    total = len(stems(files))
    for i in range(0, len(todo), SAVE_EVERY):
        part = todo[i:i + SAVE_EVERY]
        af = af_points([os.path.join(base, n) for _s, n in part])
        for stem, name in part:
            if should_stop():
                save(out_dir, rel, res)
                return res
            p = os.path.join(base, name)
            try:
                g = grey(p)
                m = measure(g, af.get(p)) if g is not None and min(g.shape) >= 32 else None
            except (OSError, ValueError, MemoryError) as e:
                m = {"error": str(e)[:200]}
            res["photos"][stem] = m or {"error": "no preview"}
            if on_photo:
                on_photo(len(res["photos"]), total)
        res["updated"] = int(time.time())
        save(out_dir, rel, res)
    return res


# ---- flags (cheap: worked out when shown) --------------------------------------------------------

def flags(img, bursts):
    """{stem: [flags]} from a session's measures. bursts: [[stem, ...], ...] (light checks).

    Flags: best (sharpest of its burst), soft, shake, blown, dark.
    """
    photos = {s: m for s, m in ((img or {}).get("photos") or {}).items() if m and "sharp" in m}
    out = {s: [] for s in photos}
    for s, m in photos.items():
        if m["hi"] >= BLOWN_FRAME or m["hi_af"] >= BLOWN_AF:
            out[s].append("blown")
        elif m["mean"] < DARK_MEAN and m["lo"] >= DARK_LO:
            out[s].append("dark")
    in_burst = set()
    for b in bursts or []:
        members = [s for s in b if s in photos]
        in_burst.update(members)
        if len(members) < 2:
            continue
        ok = [s for s in members if "blown" not in out[s]] or members
        best = max(ok, key=lambda s: photos[s]["sharp"])
        out[best].insert(0, "best")
        top = photos[best]["sharp"]
        for s in members:
            if s != best and photos[s]["sharp"] < SOFT_IN_BURST * top:
                out[s].append("soft")
    sharp = sorted(m["sharp"] for m in photos.values())
    if len(sharp) >= SESSION_MIN:
        median = sharp[len(sharp) // 2]
        for s, m in photos.items():
            if s not in in_burst and m["sharp"] < SOFT_IN_SESSION * median:
                out[s].append("soft")
    for b in bursts or []:
        members = [s for s in b if s in photos]
        best = next((s for s in members if "best" in out.get(s, [])), None)
        if not best:
            continue
        ref = photos[best].get("dir") or []
        for s in members:
            d = photos[s].get("dir") or []
            if "soft" in out[s] and len(d) == 4 == len(ref) and min(ref) > 0:
                kept = [d[i] / ref[i] for i in range(4)]  # share of the best frame's detail kept, per direction
                if max(kept) / max(min(kept), 1e-3) >= SHAKE_RATIO:
                    out[s][out[s].index("soft")] = "shake"
    return {s: f for s, f in out.items() if f}
