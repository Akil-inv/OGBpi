"""Shot checks, first pass (light): camera data only, read-only on the vault."""

import json
import os
import shutil
import subprocess
import time

import pytest

from ogbpi_screen import checks

T0 = time.mktime((2026, 12, 18, 9, 0, 0, 0, 0, -1))


def tags(t, focus="AF-C", quality="RAW + FINE", sub="00", serial="3012345"):
    return {"Model": "NIKON D750", "SerialNumber": serial, "FocusMode": focus, "Quality": quality,
            "DateTimeOriginal": time.strftime("%Y:%m:%d %H:%M:%S", time.localtime(t)), "SubSecTimeOriginal": sub}


def test_one_session_manual_focus_jpeg_only_bursts_and_frames():
    files = [f"DCIM/100ND750/DSC_{n:04d}.JPG" for n in range(1, 9)]
    tg = {files[0]: tags(T0, focus="MANUAL"), files[1]: tags(T0 + 30, focus="Manual"),
          files[2]: tags(T0 + 60, quality="FINE"),
          # a burst of four, 0.2 s apart
          files[3]: tags(T0 + 100, sub="00"), files[4]: tags(T0 + 100, sub="20"),
          files[5]: tags(T0 + 100, sub="40"), files[6]: tags(T0 + 100, sub="60"),
          files[7]: tags(T0 + 200)}
    r = checks.check_session(files, tg, copied_at=T0 + 3600, clock_ok=True)
    assert r["manual_focus"] == files[:2]
    assert r["jpeg_only"] == [files[2]]           # only where the camera said JPEG without RAW
    assert r["bursts"] == [[files[3], 4]]
    assert r["frames"] == {"NIKON D750 3012345": [1000001, 1000008, 8]}
    assert r["clock_ahead_s"] is None


def test_unknown_quality_is_never_called_jpeg_only_and_clock_ahead_needs_a_trusted_clock():
    files = ["DCIM/100ND750/DSC_0001.JPG"]
    tg = {files[0]: {"Model": "NIKON D750", "DateTimeOriginal": time.strftime("%Y:%m:%d %H:%M:%S",
                                                                             time.localtime(T0 + 7200))}}
    assert checks.check_session(files, tg, T0, clock_ok=True)["jpeg_only"] == []
    assert checks.check_session(files, tg, T0, clock_ok=True)["clock_ahead_s"] == 7200
    assert checks.check_session(files, tg, T0, clock_ok=False)["clock_ahead_s"] is None


def test_gap_between_cards_of_one_camera_is_found():
    a = {"frames": {"NIKON D750 1": [1000001, 1000100, 100]}}
    b = {"frames": {"NIKON D750 1": [1000121, 1000150, 30], "NIKON Z 8 2": [1000001, 1000010, 10]}}
    gaps = checks.card_gaps({"DUMPS/2026-12-18_0900_A": a, "DUMPS/2026-12-18_1500_B": b})
    assert gaps == [("NIKON D750 1", 1000100, 1000121, "DUMPS/2026-12-18_1500_B")]
    f = checks.findings({"DUMPS/2026-12-18_0900_A": a, "DUMPS/2026-12-18_1500_B": b}, [])
    assert any("Frames 101–120 of the NIKON D750" in text for _k, text, _d in f)


def test_card_health_and_space_forecast():
    h = [{"kind": "backup", "at": 1, "card_id": "c1", "label": "Z8", "bytes": 60e9, "card_read_mb_s": 250,
          "card_usb_mbps": 5000},
         {"kind": "backup", "at": 2, "card_id": "c1", "label": "Z8", "bytes": 1e6, "card_read_mb_s": 2,
          "card_usb_mbps": 5000},  # a small top-up says nothing
         {"kind": "backup", "at": 3, "card_id": "c1", "label": "Z8", "bytes": 50e9, "card_read_mb_s": 120,
          "card_usb_mbps": 5000, "recopies": 1}]
    out = checks.card_health(h)
    assert len(out) == 2 and "re-read" in out[0][2] and "120" in out[1][2]
    assert checks.space_forecast(h, 300e9) == 5        # 300 GB / 55 GB average


@pytest.mark.skipif(not shutil.which("exiftool"), reason="exiftool not installed")
def test_run_reads_the_vault_and_writes_results_on_the_boot_card(tmp_path):
    from PIL import Image
    vault, out = tmp_path / "vault", tmp_path / "out"
    sess = vault / "DUMPS" / "2026-12-18_0900_D750_ABCD"
    (sess / "DCIM" / "100ND750").mkdir(parents=True)
    (sess / ".offload").mkdir()
    lines = []
    for n in range(1, 5):
        rel = f"DCIM/100ND750/DSC_{n:04d}.JPG"
        Image.new("RGB", (16, 16)).save(sess / rel)
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-Model=NIKON D750",
                        f"-DateTimeOriginal=2026:12:18 09:00:0{n}", "-SubSecTimeOriginal=10", str(sess / rel)],
                       check=True)
        lines.append(f"{'0' * 32}  {rel}")
    (sess / ".offload" / "manifest.xxh128").write_text("\n".join(lines) + "\n")
    before = {p: p.stat().st_mtime_ns for p in vault.rglob("*") if p.is_file()}
    assert checks.run(str(vault), str(out), clock_ok=False) == 0
    r = checks.load_results(str(out))["DUMPS/2026-12-18_0900_D750_ABCD"]
    assert r["read"] == 4 and r["bursts"] == [["DCIM/100ND750/DSC_0001.JPG", 4]]
    assert r["frames"] == {"NIKON D750": [1000001, 1000004, 4]}
    # The vault is untouched; a second run has nothing to do.
    assert before == {p: p.stat().st_mtime_ns for p in vault.rglob("*") if p.is_file()}
    assert checks.pending(str(vault), str(out)) == []


def test_shell_raises_each_finding_once(tmp_path):
    from ogbpi_screen.shell import Shell
    import fixtures
    st = json.loads(json.dumps(fixtures.scenarios(None)["S01-home"]))
    sh = Shell(None, None, None, str(tmp_path))
    sh.update(st)
    d = sh.checks_dir()
    os.makedirs(d)
    with open(os.path.join(d, "x.json"), "w") as f:
        json.dump({"session": "DUMPS/x", "cameras": {"NIKON D750 1": 3}, "manual_focus": ["a", "b"]}, f)
    sh.load_checks()
    assert [a["text"] for a in sh.local_alerts] == ["2 photos in manual focus (NIKON D750)"]
    sh.load_checks()
    assert len(sh.local_alerts) == 1


def test_a_jpeg_with_its_raw_beside_it_is_not_jpeg_only():
    files = ["DCIM/101NZ8W_/NZ8_0032.NEF", "DCIM/101NZ8W_/NZ8_0032.JPG", "DCIM/101NZ8W_/NZ8_0033.JPG"]
    tg = {f: {"Model": "NIKON Z 8", "Quality": "Fine"} for f in files}
    assert checks.check_session(files, tg, T0, clock_ok=False)["jpeg_only"] == [files[2]]
