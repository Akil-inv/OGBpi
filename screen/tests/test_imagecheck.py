"""Image checks (second pass): exposure, sharpness, shake, best frame; geotag; marks."""

import json
import os
import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image, ImageFilter

from ogbpi_screen import checks, geotag, imagecheck as ic, marks


def texture(seed, h=683, w=1024, mean=120, spread=45):
    """A natural-looking picture: detail at every scale, in every direction (1/f noise)."""
    rng = np.random.default_rng(seed)
    f = np.fft.fft2(rng.standard_normal((h, w)))
    k = np.sqrt(np.fft.fftfreq(w)[None, :] ** 2 + np.fft.fftfreq(h)[:, None] ** 2)
    k[0, 0] = 1
    a = np.real(np.fft.ifft2(f / k))
    a = (a - a.mean()) / a.std() * spread + mean
    return Image.fromarray(np.clip(a, 0, 255).astype("uint8"))


def shaken(im, n=9, horizontal=True):
    k = [0.0] * 25
    for i in range(5):
        k[10 + i if horizontal else i * 5 + 2] = 0.2
    for _ in range(max(1, n // 4)):
        im = im.filter(ImageFilter.Kernel((5, 5), k))
    return im


def measure(im):
    return ic.measure(np.asarray(im.convert("L"), dtype=np.float32))


def test_burst_best_soft_and_shake():
    base = texture(1)
    ph = {"a": measure(base), "defocus": measure(base.filter(ImageFilter.GaussianBlur(2))),
          "shake_h": measure(shaken(base)), "shake_v": measure(shaken(base, horizontal=False)),
          "ok": measure(base.filter(ImageFilter.GaussianBlur(0.3)))}
    f = ic.flags({"photos": ph}, [list(ph)])
    assert f == {"a": ["best"], "defocus": ["soft"], "shake_h": ["shake"], "shake_v": ["shake"]}


def scene(seed, w=3000, h=2000):
    """A full-size frame with hard edges (leaves, feathers, a beak) on texture."""
    rng = np.random.default_rng(seed)
    a = np.asarray(texture(seed, h, w, spread=20), dtype=np.float32).copy()
    for _ in range(150):
        x, y = rng.integers(0, w - 200), rng.integers(0, h - 200)
        s = int(rng.integers(20, 200))
        a[y:y + s, x:x + s] = rng.uniform(30, 220)
    return Image.fromarray(np.clip(a, 0, 255).astype("uint8"))


def measure_full(big, blur=0):
    if blur:
        big = big.filter(ImageFilter.GaussianBlur(blur))
    big = big.convert("L")
    small = big.copy()
    small.thumbnail(ic.SIZE)
    return ic.measure(np.asarray(small, dtype=np.float32), (0.5, 0.5), big)


def test_a_burst_soft_throughout_has_no_best():
    im = scene(5)
    sharp = {"a": measure_full(im), "b": measure_full(im, 1.5), "c": measure_full(im, 3)}
    assert sharp["a"]["edge"] < 3 < ic.SOFT_EDGE < sharp["c"]["edge"]
    assert ic.flags({"photos": sharp}, [list(sharp)])["a"] == ["best"]
    # Missed focus on every frame: the sharpest of them is still soft, so not "best".
    soft = {"a": measure_full(im, 2.5), "b": measure_full(im, 3), "c": measure_full(im, 4)}
    f = ic.flags({"photos": soft}, [list(soft)])
    assert not any("best" in v for v in f.values())
    assert all("soft" in f[k] for k in soft)


def test_exposure_and_soft_outside_bursts_needs_enough_photos():
    ph = {f"p{i}": measure(texture(i)) for i in range(8)}
    ph["blown"] = measure(texture(20, mean=245, spread=30))
    ph["dark"] = measure(texture(21, mean=12, spread=10))
    ph["blurry"] = measure(texture(22).filter(ImageFilter.GaussianBlur(3)))
    f = ic.flags({"photos": ph}, [])
    assert "blown" in f["blown"] and "dark" in f["dark"]
    assert f["blurry"] == ["soft"]            # single photos: soft, never "shake?"
    assert not any(f.get(f"p{i}") for i in range(8))
    few = {k: ph[k] for k in ("p0", "p1", "blurry")}
    assert "blurry" not in ic.flags({"photos": few}, [])   # too few to know what sharp is here


def test_af_point_is_used_when_the_camera_has_one():
    im = texture(3)
    g = np.asarray(im, dtype=np.float32)
    m = ic.measure(g, af=(0.9, 0.1))
    assert m["af"] is True and m["box"][0] > 0.6 and m["box"][1] < 0.2
    assert ic.measure(g)["af"] is False


def test_raw_jpeg_pairs_are_measured_once_from_the_jpeg():
    assert ic.stems(["D/A.NEF", "D/A.JPG", "D/B.NEF"]) == {"D/A": "D/A.JPG", "D/B": "D/B.NEF"}


def test_gpx_places_photos_within_two_minutes(tmp_path):
    g = tmp_path / "t.gpx"
    g.write_text('<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
                 '<trkpt lat="1.30" lon="103.80"><time>2026-12-18T01:00:00Z</time></trkpt>'
                 '<trkpt lat="1.31" lon="103.81"><time>2026-12-18T01:05:00Z</time></trkpt>'
                 '</trkseg></trk></gpx>')
    t = geotag.Track(geotag.read_gpx(str(g)))
    base = geotag.parse_time("2026-12-18T09:00:30+08:00")
    assert base == geotag.parse_time("2026-12-18T01:00:30Z")
    assert t.at(base)[:2] == (1.30, 103.80)
    assert t.at(base + 140) is None                 # over 2 min from either point: no place
    # The camera's own zone decides the photo's UTC time.
    tags = {"DateTimeOriginal": "2026:12:18 09:04:50", "OffsetTimeOriginal": "+08:00"}
    assert t.at(checks.utc_of(tags))[:2] == (1.31, 103.81)


def test_marks_are_kept_on_the_boot_card(tmp_path):
    m = marks.toggle({}, "DCIM/100/DSC_1", marks.REJECT)
    marks.save(str(tmp_path), "v1", "DUMPS/s", m)
    assert marks.load(str(tmp_path), "v1", "DUMPS/s") == {"DCIM/100/DSC_1": "reject"}
    assert marks.toggle(m, "DCIM/100/DSC_1", marks.REJECT) == {}


@pytest.mark.skipif(not shutil.which("exiftool"), reason="exiftool not installed")
def test_run_measures_every_photo_places_them_and_never_writes_to_the_vault(tmp_path):
    vault, out = tmp_path / "vault", tmp_path / "out"
    sess = vault / "DUMPS" / "2026-12-18_0900_Z8_ABCD"
    (sess / "DCIM" / "100NZ8__").mkdir(parents=True)
    (sess / "GPS").mkdir()
    (sess / ".offload").mkdir()
    base = texture(5)
    frames = [base, base.filter(ImageFilter.GaussianBlur(2)), shaken(base), base]
    lines = []
    for n, im in enumerate(frames, 1):
        rel = f"DCIM/100NZ8__/NZ8_{n:04d}.JPG"
        im.convert("RGB").save(sess / rel, quality=92)
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-Model=NIKON Z 8", "-Quality=RAW + FINE",
                        "-DateTimeOriginal=2026:12:18 09:00:01", f"-SubSecTimeOriginal={n * 20}",
                        "-OffsetTimeOriginal=+08:00", str(sess / rel)], check=True)
        lines.append(f"{'0' * 32}  {rel}")
    (sess / "GPS" / "track.gpx").write_text(
        '<gpx><trk><trkseg><trkpt lat="1.3" lon="103.8"><time>2026-12-18T01:00:30Z</time></trkpt>'
        '</trkseg></trk></gpx>')
    lines.append(f"{'0' * 32}  GPS/track.gpx")
    (sess / ".offload" / "manifest.xxh128").write_text("\n".join(lines) + "\n")
    before = {p: p.stat().st_mtime_ns for p in vault.rglob("*") if p.is_file()}
    assert checks.run(str(vault), str(out), clock_ok=False) == 0
    rel = "DUMPS/2026-12-18_0900_Z8_ABCD"
    light = checks.load_results(str(out))[rel]
    img = ic.load(str(out), rel)
    assert ic.complete(img, checks.session_files(str(vault), rel))
    f = ic.flags(img, light["burst_stems"])
    s = "DCIM/100NZ8__/NZ8_"
    assert f[s + "0002"] == ["soft"] and f[s + "0003"] == ["shake"]
    assert "best" in f[s + "0001"] or "best" in f[s + "0004"]
    assert len(geotag.load(str(out), rel)["places"]) == 4
    assert before == {p: p.stat().st_mtime_ns for p in vault.rglob("*") if p.is_file()}
    # Stopped half-way, a run carries on where it was.
    res = json.loads(open(ic.result_path(str(out), rel)).read())
    res["photos"].pop(s + "0004")
    ic.save(str(out), rel, res)
    assert not ic.complete(ic.load(str(out), rel), checks.session_files(str(vault), rel))
    checks.run(str(vault), str(out), clock_ok=False)
    assert ic.complete(ic.load(str(out), rel), checks.session_files(str(vault), rel))
    assert os.path.exists(geotag.result_path(str(out), rel))


class CoreGate:
    """Stands in for the core: keeps the review notes it was sent, per session."""

    def __init__(self, ok=True):
        self.notes, self.ok = {}, ok

    def call(self, cmd, **a):
        assert cmd == "review-note"
        if not self.ok:
            return {"ok": False, "error": "no vault"}
        self.notes.setdefault(a["session"], []).extend(a["notes"])
        return {"ok": True}


def test_review_notes_send_only_what_changed(tmp_path):
    from ogbpi_screen import review
    vault, out, mroot = tmp_path / "v", tmp_path / "o", tmp_path / "m"
    rel = "DUMPS/2026-12-18_0900_Z8"
    sess = vault / rel
    (sess / ".offload").mkdir(parents=True)
    files = [f"DCIM/100/DSC_{i}.JPG" for i in range(3)]
    (sess / ".offload" / "manifest.xxh128").write_text("".join(f"{'0' * 32}  {f}\n" for f in files))
    out.mkdir()
    with open(checks.result_path(str(out), rel), "w") as f:
        json.dump({"version": checks.VERSION, "session": rel, "burst_stems": []}, f)
    photos = {f"DCIM/100/DSC_{i}": measure(texture(i)) for i in range(3)}
    ic.save(str(out), rel, {"version": ic.VERSION, "session": rel, "photos": photos})
    g = CoreGate(ok=False)
    assert review.sync(g, str(vault), str(out), str(mroot), "v1") == 0   # no vault: nothing marked as sent
    g.ok = True
    assert review.sync(g, str(vault), str(out), str(mroot), "v1") == 4   # 3 photos + the session
    sent = g.notes["2026-12-18_0900_Z8"]
    assert {n["kind"] for n in sent} == {"checks", "session"}
    p = next(n for n in sent if n.get("file") == "DCIM/100/DSC_1")
    assert p["files"] == ["DCIM/100/DSC_1.JPG"] and p["manual_focus"] is False and "measure" in p
    assert review.sync(g, str(vault), str(out), str(mroot), "v1") == 0   # nothing changed
    marks.save(str(mroot), "v1", rel, {"DCIM/100/DSC_1": "reject"})
    assert review.sync(g, str(vault), str(out), str(mroot), "v1", only=rel) == 1
    marks.save(str(mroot), "v1", rel, {})
    assert review.sync(g, str(vault), str(out), str(mroot), "v1") == 1
    last = g.notes["2026-12-18_0900_Z8"][-1]
    assert last == {"kind": "mark", "file": "DCIM/100/DSC_1", "mark": None}
    assert review.sync(g, str(vault), str(out), str(mroot), "v1") == 0


def test_zoom_drag_moves_the_view(tmp_path):
    from ogbpi_screen.apps.photos.app import App

    class Api:
        status = {}
    a = App(Api())
    a.mode, a.files, a.index = "zoom", ["x.JPG"], 0
    a.zoom = ("x.JPG", 100, Image.new("RGB", (4000, 3000)))
    a.zoom_at = (0.5, 0.5)
    assert a.drag(300, 150, 200, 150)            # finger moved left: the view moves right
    assert a.zoom_at[0] > 0.5 and a.zoom_at[1] == 0.5
    a.mode = "viewer"
    assert not a.drag(0, 0, 100, 100)            # nothing to drag outside the zoom
