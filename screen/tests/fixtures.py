"""Status fixtures for screen tests: what fo-core writes in status.json."""

import copy
import os
import struct
import time

NOW = int(time.time())

BASE = {
    "version": 1, "updated": NOW, "stopping": False,
    "vault": {"dev": "/dev/sda1", "label": "GEIL1TB", "vault_id": "v1", "size": 1_000_000_000_000,
              "free": 422_000_000_000, "reserve": 10_000_000_000, "usable": 412_000_000_000,
              "path": None, "fs_type": "exfat"},
    "questions": [], "cards": [], "ignored": {}, "queue": [], "run": None, "last": [], "alerts": [],
    "users": ["Akilan", "Son"],
    "flight": {"on": False, "confirmed": True, "radios": ["phy0 wlan"], "wrong": []},
    "health": {"core": {"state": "OK", "reason": "", "since": NOW}},
    "system": {"temp_c": 52.0, "throttled": 0, "power_dip": False, "slowed": False, "uptime_s": 7200,
               "governor": "ondemand", "mem_used_mb": 900, "data_used_pct": 12},
    "history": [
        {"at": NOW - 3600, "kind": "backup", "label": "NIKON Z 8", "card_id": "exfat-1A2B3C4D-64000000000",
         "result": "verified", "files": 412, "copied": 412, "bytes": 60_400_000_000, "failed": 0,
         "session": "DUMPS/x", "note": None}],
    "vault_check": {"running": False, "last": {"started": NOW - 40000, "finished": NOW - 39000, "files_total": 18204,
                                                "checked": 18204, "ok": 18204, "damaged": [], "missing": [],
                                                "complete": True, "stopped": None}},
    "settings": {"vault_min_size_gb": 512, "vault_reserve_gb": 10, "idle_shutdown_min": 15,
                 "vault_check_window": "02:00-04:00"},
}

CARD = {"dev": "/dev/sdb1", "label": "NIKON Z 8", "card_id": "exfat-1A2B3C4D-64000000000", "state": "running"}

RUN = {"kind": "backup", "session": "DUMPS/2026-12-20_0614_NIKON-Z-8_1A2B3C4D", "started": NOW - 120,
       "card_usb_mbps": 5000, "dev": "/dev/sdb1", "card_id": CARD["card_id"], "label": "NIKON Z 8",
       "phase": "copying", "files_on_card": 412, "to_copy": 412, "bytes_to_copy": 60_400_000_000, "skipped": 0,
       "read_bytes": 38_200_000_000, "verified_bytes": 35_100_000_000, "verified_files": 260, "failed": [],
       "recopies": 0}

OUTCOME = {"verdict": "Green", "files_on_card": 412, "bytes_on_card": 60_400_000_000, "copied": 412,
           "copied_bytes": 60_400_000_000, "already_verified": 0, "failed": [], "recon_left": 0, "changed": [],
           "session": "DUMPS/2026-12-20_0614_NIKON-Z-8_1A2B3C4D", "card_removed": False,
           "vault_reserve_reached": False, "read_back": "Direct", "recovered_parts": 0, "ignored_ledger_lines": 0}


def status(**kw):
    s = copy.deepcopy(BASE)
    s.update(kw)
    return s


def scenarios(vault_path=None):
    """name → status for every safety screen."""
    v = dict(BASE["vault"], path=vault_path)
    last_green = {"card_id": CARD["card_id"], "label": "NIKON Z 8", "verdict": "Green", "refused": None,
                  "outcome": OUTCOME, "finished_at": NOW, "kind": "backup", "reverify": None}
    failed_outcome = dict(OUTCOME, verdict="Red", copied=410, recon_left=2,
                          failed=[{"card_path": "DCIM/100NCZ_8/DSC_4471.NEF", "reason": "card read error: I/O error",
                                   "since": NOW},
                                  {"card_path": "DCIM/100NCZ_8/DSC_4472.NEF", "reason": "card read error: I/O error",
                                   "since": NOW}])
    return {
        "S01-home": status(vault=v),
        "S01-home-no-vault": status(vault=None),
        "S02-insert-vault": status(vault=None, cards=[dict(CARD, state="waiting_for_vault")]),
        "S03-question": status(vault=None, questions=[{
            "id": 1, "dev": "/dev/sda1", "label": "Samsung T7", "size": 1_000_000_000_000,
            "camera_bytes": 64_000_000_000, "suggest": "CameraCard",
            "indicator": {"LooksLikeCameraCard": 64_000_000_000}, "options": ["Vault", "CameraCard"]}]),
        "S04-copying": status(vault=v, cards=[CARD], run=RUN, queue=["/dev/sdc1"]),
        "S05-card-done": status(vault=v, cards=[CARD], run=dict(RUN, phase="card_done", read_bytes=60_400_000_000,
                                                                   verified_bytes=55_600_000_000, verified_files=380)),
        "S06-reverify": status(vault=v, cards=[CARD], run=dict(RUN, kind="reverify", phase="reverifying",
                                                                 session=None)),
        "S07-verified": status(vault=v, cards=[dict(CARD, state="done")], last=[last_green]),
        "S08-failed": status(vault=v, cards=[dict(CARD, state="done")],
                             last=[dict(last_green, verdict="Red", outcome=failed_outcome)],
                             alerts=[{"id": 3, "level": "red", "text": "2 files failed", "at": NOW}]),
        "S09-vault-full": status(vault=dict(v, usable=28_000_000_000, free=38_000_000_000),
                                 last=[dict(last_green, verdict="Red", outcome=None,
                                            refused="vault full: needs 60400000000 bytes, has 28000000000 above "
                                                    "the reserve")]),
        "S15-shutdown": status(vault=v, stopping=True),
        "hot-flight-alerts": status(vault=v, flight={"on": True, "confirmed": True, "radios": [], "wrong": []},
                                    system=dict(BASE["system"], temp_c=76.0, throttled=0x4),
                                    alerts=[{"id": 1, "level": "amber", "text": "Power dipped during the backup",
                                             "at": NOW}]),
    }


def make_vault(root, n=20):
    """A vault folder with one session of small JPEG 'photos' (for Photos tests)."""
    from PIL import Image

    from ogbpi_screen.kit import placeholder
    rel = "DUMPS/2026-12-20_0614_NIKON-Z-8_1A2B3C4D"
    d = os.path.join(root, rel, "DCIM", "100NCZ_8")
    os.makedirs(os.path.join(root, rel, ".offload"), exist_ok=True)
    os.makedirs(d, exist_ok=True)
    lines = []
    for i in range(n):
        name = f"DSC_{i:04d}.JPG"
        placeholder(i, 600, 400).save(os.path.join(d, name), "JPEG", quality=70)
        lines.append(f"{'0' * 32}  DCIM/100NCZ_8/{name}")
    with open(os.path.join(root, rel, ".offload", "manifest.xxh128"), "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(root, rel, "SESSION.txt"), "w") as f:
        f.write(f"OGBpi backup session\nSession:   x\nOwner:     Unassigned\nCard:      NIKON Z 8 (ID abc)\n"
                f"Inserted:  2026-12-20 06:14 IST\nFiles:     {n} (1 bytes)\n")
    _ = Image
    return rel
def tiny_nef(path):
    """A TIFF like a NEF: IFD0 (Make, Model, ExifIFD pointer) and an Exif IFD."""
    make, model = b"NIKON CORPORATION\0", b"NIKON Z 8\0"
    # layout: header 8 | IFD0 at 8 (3 entries) | Exif IFD | data
    ifd0 = 8; n0 = 3; ifd0_len = 2 + n0 * 12 + 4
    exif = ifd0 + ifd0_len; n1 = 4; exif_len = 2 + n1 * 12 + 4
    data = exif + exif_len
    blob = b""
    def put(b):
        nonlocal blob
        off = data + len(blob); blob += b; return off
    mk = put(make); md = put(model); et = put(struct.pack("<II", 1, 250)); fn = put(struct.pack("<II", 28, 10))
    e = lambda tag, typ, cnt, val: struct.pack("<HHII", tag, typ, cnt, val)
    out = b"II*\0" + struct.pack("<I", ifd0)
    out += struct.pack("<H", n0) + e(0x010F, 2, len(make), mk) + e(0x0110, 2, len(model), md) + e(0x8769, 4, 1, exif) + b"\0\0\0\0"
    out += struct.pack("<H", n1) + e(0x829A, 5, 1, et) + e(0x829D, 5, 1, fn) + struct.pack("<HHIHH", 0x8827, 3, 1, 400, 0) + e(0x9003, 2, 20, put(b"2026:12:10 08:18:22\0")) + b"\0\0\0\0"
    open(path, "wb").write(out + blob)
