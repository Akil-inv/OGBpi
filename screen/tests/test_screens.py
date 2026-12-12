"""Screen tests: every safety screen renders from a status, taps do the right thing,
and PNG snapshots are written to screen/tests/snapshots/ for a look by eye."""

import io
import json
import os
import struct
import time
import urllib.request

import fixtures
import pytest
from PIL import Image

from ogbpi_screen import outputs, thumbs
from ogbpi_screen.shell import Shell
from ogbpi_screen.thumbs import Cache

APPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ogbpi_screen", "apps")
SNAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshots")


class FakeGate:
    def __init__(self, reply=None):
        self.calls = []
        self.reply = reply or {"ok": True, "result": {}}

    def call(self, cmd, **args):
        self.calls.append((cmd, args))
        return self.reply


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    fixtures.make_vault(str(root))
    return str(root)


def make_shell(tmp_path, gate=None):
    return Shell(gate or FakeGate(), Cache(str(tmp_path / "thumbs")), APPS, str(tmp_path),
                 clock=lambda: ("IST", "14:32"))


def pixel(sh, x, y):
    return sh.canvas.final().getpixel((x, y))


def test_every_screen_renders_and_is_snapshotted(tmp_path, vault):
    os.makedirs(SNAP, exist_ok=True)
    for name, st in fixtures.scenarios(vault).items():
        sh = make_shell(tmp_path)
        sh.update(st)
        img = sh.render().final()
        assert img.size == (480, 320)
        img.save(os.path.join(SNAP, f"{name}.png"))


def test_verdict_colours_come_from_the_core(tmp_path, vault):
    sc = fixtures.scenarios(vault)
    sh = make_shell(tmp_path)
    sh.update(sc["S07-verified"])
    sh.render()
    r, g, b = pixel(sh, 4, 200)
    assert g > r and g > b, "green background"
    sh = make_shell(tmp_path)
    sh.update(sc["S08-failed"])
    sh.render()
    r, g, b = pixel(sh, 4, 200)
    assert r > g and r > b, "red background"


def test_pulling_the_card_leaves_green_and_vault_full_not_red(tmp_path, vault):
    sc = fixtures.scenarios(vault)
    sh = make_shell(tmp_path)
    sh.update(sc["S09-vault-full"])
    sh.render()
    r, g, b = pixel(sh, 4, 200)
    assert r > g and r > b, "red while the card is in"
    sh.update(dict(sc["S09-vault-full"], cards=[]))
    sh.render()
    assert pixel(sh, 4, 200) != (r, g, b), "home once the card is gone"
    # Green: home once the card is pulled. Red: stays until Home is tapped.
    sh = make_shell(tmp_path)
    sh.update(dict(sc["S07-verified"], cards=[]))
    sh.render()
    r, g, b = pixel(sh, 4, 200)
    assert not (g > r and g > b)
    sh = make_shell(tmp_path)
    sh.update(dict(sc["S08-failed"], cards=[]))
    sh.render()
    r, g, b = pixel(sh, 4, 200)
    assert r > g and r > b


def test_vault_answer_needs_double_tap(tmp_path):
    gate = FakeGate()
    sh = make_shell(tmp_path, gate)
    sh.update(fixtures.scenarios()["S03-question"])
    sh.render()
    sh.tap(390, 170)            # Vault: arms only
    assert gate.calls == []
    sh.render()
    sh.tap(390, 170)            # again: confirmed
    assert gate.calls == [("answer", {"id": 1, "choice": "vault", "confirm": True})]
    sh.render()
    sh.tap(390, 100)            # Camera card: one tap
    assert gate.calls[-1] == ("answer", {"id": 1, "choice": "camera", "confirm": False})


def test_double_tap_runs_out(tmp_path):
    gate = FakeGate()
    sh = make_shell(tmp_path, gate)
    sh.update(fixtures.scenarios()["S01-home"])
    sh.render()
    sh.tap(440, 290)  # Power
    sh.armed_at -= 5
    sh.render()
    sh.tap(440, 290)  # too late: arms again, no shutdown
    assert gate.calls == []


def test_shutdown_and_flight_double_tap(tmp_path):
    gate = FakeGate({"ok": True, "result": {"vault_closed": True}})
    sh = make_shell(tmp_path, gate)
    sh.update(fixtures.scenarios()["S01-home"])
    sh.render()
    flight_chip = next(t for t in sh.canvas.taps if t[4] == ("arm", "flight"))
    fx, fy = (flight_chip[0] + flight_chip[2]) / 2, 15
    sh.tap(fx, fy)
    sh.render()
    sh.tap(fx, fy)
    assert gate.calls[-1] == ("flight", {"mode": "on"})
    sh.render()
    sh.tap(440, 290)
    sh.render()
    sh.tap(440, 290)
    assert gate.calls[-1] == ("shutdown", {"force": True})
    sh.render()
    assert sh.shutting == {"vault_closed": True}


def test_locked_while_copying_owner_picker_works(tmp_path, vault):
    gate = FakeGate()
    sh = make_shell(tmp_path, gate)
    sh.update(fixtures.scenarios(vault)["S04-copying"])
    sh.render()
    assert sh.canvas.hit(440, 240) is None, "Photos locked"
    assert sh.canvas.hit(350, 290) is None, "Menu locked"
    sh.tap(380, 140)  # first profile
    assert gate.calls[-1][0] == "set-owner"
    assert gate.calls[-1][1]["user"] == "Akilan"
    assert gate.calls[-1][1]["session"] == "2026-12-20_0614_NIKON-Z-8_1A2B3C4D"


def test_events_bring_the_live_view_back(tmp_path, vault):
    sc = fixtures.scenarios(vault)
    sh = make_shell(tmp_path)
    sh.update(sc["S01-home"])
    sh.render()
    sh.open_app("history")
    assert sh.view == "history"
    sh.update(sc["S04-copying"])
    assert sh.view is None
    sh.update(sc["S07-verified"])
    c = sh.render()
    assert c.hit(350, 240) == ("nav", "home")
    sh.tap(350, 240)  # Home: verdict seen
    sh.render()
    assert sh.view is None


def test_photos_browse(tmp_path, vault):
    sh = make_shell(tmp_path)
    sh.update(fixtures.scenarios(vault)["S01-home"])
    sh.render()
    sh.tap(440, 240)  # Photos
    assert sh.view == "photos"
    sh.render()
    sh.act(("app", "open", 0))
    sh.render()
    sh.tap(40, 90)  # first thumbnail
    app = sh.apps["photos"].instance
    assert app.mode == "viewer"
    sh.render()
    sh.tap(470, 160)  # right half: next
    assert app.index == 1
    sh.render()
    sh.tap(100, 160)  # left half: previous
    assert app.index == 0 and app.mode == "viewer"
    sh.render()
    sh.tap(40, 25)  # Grid button
    assert app.mode == "grid"
    # A file that left the vault is not drawn.
    os.remove(os.path.join(vault, app.session, app.files[2]))
    assert sh.thumb(os.path.join(vault, app.session, app.files[2])) is None


def test_failing_app_is_contained(tmp_path, vault):
    sh = make_shell(tmp_path)
    sh.update(fixtures.scenarios(vault)["S01-home"])
    sh.render()
    sh.open_app("history")

    def boom(c):
        raise RuntimeError("boom")

    for _ in range(3):
        sh.open_app("history")
        sh.apps["history"].instance.draw = boom
        c = sh.render()
        assert sh.view is None and c.hit(350, 240) == ("nav", "home"), "back on Home"
    assert sh.apps["history"].disabled
    assert any("History app failed" in a["text"] for a in sh.local_alerts)


def test_rgb565():
    im = Image.new("RGB", (2, 1))
    im.putpixel((0, 0), (255, 0, 0))
    im.putpixel((1, 0), (0, 0, 255))
    assert outputs.rgb565(im) == struct.pack("<HH", 0xF800, 0x001F)


def _fake_nef(path, jpeg):
    """Little-endian TIFF with a SubIFD holding a JPEG preview, like a NEF."""
    ifd0_off = 8
    sub_off = ifd0_off + 2 + 12 + 4
    data_off = sub_off + 2 + 24 + 4
    b = b"II*\0" + struct.pack("<I", ifd0_off)
    b += struct.pack("<H", 1) + struct.pack("<HHII", 0x014A, 4, 1, sub_off) + struct.pack("<I", 0)
    b += struct.pack("<H", 2) + struct.pack("<HHII", 0x0201, 4, 1, data_off) + \
        struct.pack("<HHII", 0x0202, 4, 1, len(jpeg)) + struct.pack("<I", 0)
    open(path, "wb").write(b + jpeg)


def test_raw_preview_is_found(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), (10, 200, 30)).save(buf, "JPEG")
    p = tmp_path / "DSC_0001.NEF"
    _fake_nef(str(p), buf.getvalue())
    im = thumbs.make(str(p), (192, 128))
    assert im is not None and im.width <= 192
    assert im.getpixel((5, 5))[1] > 150


def test_mirror_needs_the_one_time_code():
    m = outputs.Mirror(0, "123456", host="127.0.0.1", trust=lambda a: False)
    port = m.server.server_address[1]
    try:
        base = f"http://127.0.0.1:{port}"
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/")
        assert e.value.code == 403
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        assert opener.open(base + "/?code=123456").status == 200
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.build_opener(urllib.request.HTTPCookieProcessor()).open(base + "/?code=123456")
        m.show(Image.new("RGB", (480, 320), (1, 2, 3)))
        r = opener.open(base + "/frame?after=0")
        assert r.headers["Content-Type"] == "image/png"
        opener.open(urllib.request.Request(base + "/tap", data=b"100,200", method="POST"))
        assert m.taps.get(timeout=1) == (100, 200)
    finally:
        m.stop()
    _ = time


def test_flight_on_refused_from_the_mirror(tmp_path):
    # Flight ON cuts Wi-Fi: from the mirror it would lock the owner out.
    gate = FakeGate({"ok": True, "result": {}})
    sh = make_shell(tmp_path, gate)
    sh.update(fixtures.scenarios()["S01-home"])
    sh.render()
    chip = next(t for t in sh.canvas.taps if t[4] == ("arm", "flight"))
    fx = (chip[0] + chip[2]) / 2
    sh.tap(fx, 15, remote=True)
    sh.render()
    sh.tap(fx, 15, remote=True)
    assert not any(c[0] == "flight" for c in gate.calls)


def test_power_off_refused_from_the_mirror(tmp_path):
    gate = FakeGate({"ok": True, "result": {"vault_closed": True}})
    sh = make_shell(tmp_path, gate)
    sh.update(fixtures.scenarios()["S01-home"])
    sh.render()
    sh.tap(440, 290, remote=True)
    sh.render()
    sh.tap(440, 290, remote=True)
    assert not any(c[0] == "shutdown" for c in gate.calls)
    assert sh.shutting is None


def test_in_field_switch_only_with_the_mirror(tmp_path):
    import copy
    gate = FakeGate({"ok": True, "result": {"on": False}})
    sh = make_shell(tmp_path, gate)
    st = copy.deepcopy(fixtures.scenarios()["S01-home"])
    sh.update(st)
    sh.render()
    assert not any(t[4] == ("arm", "infield") for t in sh.canvas.taps)
    st["infield"] = {"on": True, "offered": True}
    sh.update(st)
    sh.render()
    chip = next(t for t in sh.canvas.taps if t[4] == ("arm", "infield"))
    fx = (chip[0] + chip[2]) / 2
    sh.tap(fx, 15, remote=True)
    sh.render()
    sh.tap(fx, 15, remote=True)
    assert ("infield", {"mode": "off"}) in gate.calls


def test_mirror_tailnet_needs_no_code_and_paired_devices_are_remembered(tmp_path):
    assert outputs.is_tailnet("100.95.196.57") and outputs.is_tailnet("::ffff:100.101.1.2")
    assert not outputs.is_tailnet("192.168.68.105") and not outputs.is_tailnet("127.0.0.1")
    # Tailscale device: straight in.
    m = outputs.Mirror(0, "111111", host="127.0.0.1", trust=lambda a: True)
    try:
        assert urllib.request.urlopen(f"http://127.0.0.1:{m.server.server_address[1]}/").status == 200
    finally:
        m.stop()
    # Home Wi-Fi device: code once, then remembered by a new mirror with a new code.
    paired = str(tmp_path / "paired.json")
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
    m = outputs.Mirror(0, "222222", host="127.0.0.1", paired_file=paired, trust=lambda a: False)
    try:
        assert opener.open(f"http://127.0.0.1:{m.server.server_address[1]}/?code=222222").status == 200
    finally:
        m.stop()
    m = outputs.Mirror(0, "333333", host="127.0.0.1", paired_file=paired, trust=lambda a: False)
    try:
        base = f"http://127.0.0.1:{m.server.server_address[1]}"
        assert opener.open(base + "/").status == 200
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/")  # a new device still needs the code
    finally:
        m.stop()


def test_in_field_refused_from_the_mirror_allowed_on_the_rig(tmp_path):
    import copy
    gate = FakeGate({"ok": True, "result": {"on": True}})
    sh = make_shell(tmp_path, gate)
    st = copy.deepcopy(fixtures.scenarios()["S01-home"])
    st["infield"] = {"on": False, "offered": True}
    sh.update(st)
    sh.render()
    chip = next(t for t in sh.canvas.taps if t[4] == ("arm", "infield"))
    fx = (chip[0] + chip[2]) / 2
    for _ in range(2):
        sh.tap(fx, 15, remote=True)
        sh.render()
    assert not any(c[0] == "infield" for c in gate.calls)
    for _ in range(2):
        sh.tap(fx, 15)
        sh.render()
    assert ("infield", {"mode": "on"}) in gate.calls


def test_menu_lists_places_once_and_history_pages_stop_at_the_ends(tmp_path, vault):
    sh = make_shell(tmp_path)
    st = fixtures.scenarios(vault)["S01-home"]
    day = 24 * 3600
    st = dict(st, history=[{"at": 1765300000 - i * day, "kind": "backup", "label": "CARD", "copied": 10,
                            "result": "verified"} for i in range(12)])
    sh.update(st)
    sh.view = "menu"
    c = sh.render()
    opened = [t[4] for t in c.taps if t[4][0] == "open"]
    assert ("open", "photos") not in opened and ("open", "settings") not in opened
    sh.open_app("history")
    app = sh.apps["history"].instance
    sh.render()
    assert app.day is None
    sh.act(("app", "page", -1))  # Prev on page 1 is off
    sh.render()
    assert app.page == 0
    for _ in range(5):
        sh.act(("app", "page", 1))
        sh.render()
    assert app.page == 2  # 12 days, 5 a page: stops at the last
    sh.act(("app", "day", "2025-12-09"))
    sh.render()
    assert app.day == "2025-12-09"



def test_viewer_shows_what_the_backup_recorded(tmp_path, vault):
    import json as _json
    sh = make_shell(tmp_path)
    sh.update(fixtures.scenarios(vault)["S01-home"])
    sh.open_app("photos")
    sh.act(("app", "open", 0))
    app = sh.apps["photos"].instance
    hashes, damaged = app.proof
    assert set(app.files) <= set(hashes) and not damaged
    off = os.path.join(vault, app.session, ".offload", "damaged.jsonl")
    with open(off, "a") as f:
        f.write(_json.dumps({"file": app.files[0], "recorded": "a", "found": "b", "at": 1765300000}) + "\n")
    sh.act(("app", "sessions"))
    sh.act(("app", "open", 0))
    assert app.files[0] in app.proof[1]
    sh.act(("app", "view", 0))
    sh.render()


def test_eject_vault_is_a_double_tap_and_then_says_unplug(tmp_path, vault):
    sc = fixtures.scenarios(vault)
    gate = FakeGate()
    sh = make_shell(tmp_path, gate)
    sh.update(sc["S01-home"])
    sh.view = "menu"
    sh.render()
    taps = [t for t in sh.canvas.taps if t[4] == ("arm", "eject")]
    assert taps, "Eject vault in the Menu"
    x, y = (taps[0][0] + taps[0][2]) / 2, (taps[0][1] + taps[0][3]) / 2
    sh.tap(x, y)
    assert gate.calls == []
    sh.render()
    sh.tap(x, y)
    assert gate.calls[-1][0] == "eject-vault"
    sh.update(sc["vault-ejected"])
    sh.render()
    assert not any(t[4] == ("arm", "eject") for t in sh.canvas.taps)
    # The Vault full screen offers it too.
    sh = make_shell(tmp_path)
    sh.update(sc["S09-vault-full"])
    sh.render()
    assert any(t[4] == ("arm", "eject") for t in sh.canvas.taps)


def test_home_shows_what_runs_in_the_background(tmp_path, vault):
    from ogbpi_screen.main import ChecksRunner
    sc = fixtures.scenarios(vault)
    sh = make_shell(tmp_path)
    st = dict(sc["S01-home"], vault=dict(sc["S01-home"]["vault"], path=vault))
    sh.update(st)
    r = ChecksRunner(sh, lambda *a: None)
    r.next_start = 1000 + 150
    assert r.describe(1000)[1] == "Background: photo checks start in 3 min"
    sh.update(dict(st, system=dict(st["system"], temp_c=72.0)))
    assert r.describe(1000)[1] == "Background: photo checks paused · rig hot (72 °C)"
    r.up_to_date = r.backups_key(sh.status)
    assert r.describe(1000)[1] == "Background: all photos checked"
    sh.update(dict(st, vault_check={"running": True}))
    assert "vault check" in r.describe(1000)[1]
    # While running: the progress the checks process writes.
    os.makedirs(sh.checks_dir(), exist_ok=True)
    with open(os.path.join(sh.checks_dir(), "progress.json"), "w") as f:
        json.dump({"stage": "images", "session": "DUMPS/2026-12-12_1942_NIKON-D750_F8F8230E",
                   "done": 12, "total": 24}, f)

    class Running:
        def poll(self):
            return None
    sh.update(st)
    r.proc = Running()
    assert r.describe(1000)[1] == "Background: checking photos 12/24 · 19:42"
    sh.background = lambda: r.describe(1000)
    sh.render()
    sh.canvas.final().save(os.path.join(SNAP, "home-background.png"))
    r.proc = None
