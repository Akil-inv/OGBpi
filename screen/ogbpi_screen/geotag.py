"""Geotag: where each photo was taken, from GPX tracks on the vault.

A track gets onto the vault like anything else: put the .gpx file on any card (or the
GPS logger's own card) and back it up. Every .gpx in any backup is read.

A photo gets the nearest track point within MAX_GAP_S of when it was taken (UTC, from
the camera's own zone when it records one: see checks.utc_of). Nothing is written to
the photos; the places are kept on the boot card (<session>.geo.json) and shown in the
viewer; they go into the XMP sidecars when those are written.
"""

import bisect
import calendar
import json
import os
import re
import time
import xml.etree.ElementTree as ET

VERSION = 1
MAX_GAP_S = 120
_TIME = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?$")


def parse_time(s):
    """GPX time (ISO 8601, UTC or with an offset) as UTC seconds, or None."""
    m = _TIME.match((s or "").strip())
    if not m:
        return None
    t = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
    if m.group(2):
        t += float(m.group(2))
    z = m.group(3)
    if z and z != "Z":
        sign = 1 if z[0] == "+" else -1
        t -= sign * (int(z[1:3]) * 3600 + int(z[4:6]) * 60)
    return t


def read_gpx(path):
    """[(utc, lat, lon)] of every track and route point with a time."""
    out = []
    try:
        for _ev, el in ET.iterparse(path):
            tag = el.tag.rsplit("}", 1)[-1]
            if tag in ("trkpt", "rtept", "wpt"):
                t = None
                for ch in el:
                    if ch.tag.rsplit("}", 1)[-1] == "time":
                        t = parse_time(ch.text)
                try:
                    lat, lon = float(el.get("lat")), float(el.get("lon"))
                except (TypeError, ValueError):
                    lat = None
                if t is not None and lat is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
                    out.append((t, lat, lon))
                el.clear()
    except (OSError, ET.ParseError):
        pass
    return out


def gpx_files(vault):
    """Every .gpx in the backups (from the manifests: only proven copies)."""
    out = []
    dumps = os.path.join(vault, "DUMPS")
    try:
        names = sorted(os.listdir(dumps))
    except OSError:
        return out
    for n in names:
        man = os.path.join(dumps, n, ".offload", "manifest.xxh128")
        try:
            with open(man, encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if "  " in line and line.lower().endswith(".gpx"):
                        out.append(os.path.join(dumps, n, line.split("  ", 1)[1]))
        except OSError:
            continue
    return out


class Track:
    def __init__(self, points):
        self.points = sorted(points)
        self.times = [p[0] for p in self.points]

    def __len__(self):
        return len(self.points)

    def at(self, t):
        """(lat, lon, gap_s) of the nearest point within MAX_GAP_S, or None."""
        if not self.points or t is None:
            return None
        i = bisect.bisect_left(self.times, t)
        best = None
        for j in (i - 1, i):
            if 0 <= j < len(self.points):
                gap = abs(self.points[j][0] - t)
                if gap <= MAX_GAP_S and (best is None or gap < best[2]):
                    best = (self.points[j][1], self.points[j][2], round(gap, 1))
        return best


def signature(paths):
    sig = []
    for p in paths:
        try:
            st = os.stat(p)
            sig.append([p, st.st_size, st.st_mtime_ns])
        except OSError:
            continue
    return sig


def result_path(out_dir, rel):
    return os.path.join(out_dir, rel.replace("/", "__") + ".geo.json")


def load(out_dir, rel):
    try:
        with open(result_path(out_dir, rel)) as f:
            r = json.load(f)
        return r if r.get("version") == VERSION else None
    except (OSError, ValueError):
        return None


def run(vault, out_dir, light):
    """Place every session's photos on the tracks. light: {session: light check result}
    (for the photo times). Redone when the set of tracks changes."""
    paths = gpx_files(vault)
    sig = signature(paths)
    track = None
    for rel, res in light.items():
        old = load(out_dir, rel)
        if old and old.get("gpx") == sig and old.get("photos_n") == len(res.get("utc") or {}):
            continue
        if track is None:
            pts = []
            for p in paths:
                pts.extend(read_gpx(p))
            track = Track(pts)
        places = {}
        for stem, t in (res.get("utc") or {}).items():
            hit = track.at(t)
            if hit:
                places[stem] = list(hit)
        out = {"version": VERSION, "session": rel, "gpx": sig, "photos_n": len(res.get("utc") or {}),
               "places": places}
        p = result_path(out_dir, rel)
        with open(p + ".tmp", "w") as f:
            json.dump(out, f)
        os.replace(p + ".tmp", p)
