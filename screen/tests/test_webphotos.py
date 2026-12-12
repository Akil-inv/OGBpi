"""Photos on a phone: served by the mirror, read-only, only proven copies, marks go where the rig's go."""

import json
import socket
import subprocess
import shutil
import urllib.parse
import urllib.request

import pytest
from PIL import Image

import fixtures
from ogbpi_screen import marks, outputs, webphotos
from test_screens import make_shell


class Gate:
    def __init__(self):
        self.calls = []

    def call(self, cmd, **a):
        self.calls.append((cmd, a))
        return {"ok": True}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served(tmp_path):
    vault = tmp_path / "vault"
    rel = "DUMPS/2026-12-18_0900_NIKON-Z8_ABCD"
    sess = vault / rel
    (sess / "DCIM/100NZ8__").mkdir(parents=True)
    (sess / ".offload").mkdir()
    names = []
    for n in range(1, 4):
        r = f"DCIM/100NZ8__/NZ8_{n:04d}.JPG"
        Image.new("RGB", (1200, 800), (40 * n, 90, 160)).save(sess / r, quality=90)
        names.append(r)
    (sess / "DCIM/100NZ8__/NOT_PROVEN.JPG").write_bytes((sess / names[0]).read_bytes())
    (sess / ".offload/manifest.xxh128").write_text("".join(f"{'0' * 32}  {r}\n" for r in names))
    (sess / "SESSION.txt").write_text("Owner:     Akilan\n")
    gate = Gate()
    sh = make_shell(tmp_path, gate)
    st = fixtures.scenarios(str(vault))["S01-home"]
    sh.update(dict(st, vault=dict(st["vault"], path=str(vault))))
    port = free_port()
    m = outputs.Mirror(port, "code", host="127.0.0.1", trust=lambda a: True)
    m.photos = webphotos.PhotoSource(sh)
    yield f"http://127.0.0.1:{port}", rel, names, sh, gate, vault
    m.stop()


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, None, b""


def test_pages_list_backups_and_serve_full_size_photos(served):
    base, rel, names, sh, gate, vault = served
    code, ctype, body = get(base + "/photos")
    assert code == 200 and b"pinch to zoom" in body          # /photos redirects to /photos/
    ss = json.loads(get(base + "/photos/api/sessions")[2])
    assert [s["rel"] for s in ss] == [rel]
    sess = json.loads(get(base + "/photos/api/session?" + urllib.parse.urlencode({"s": rel}))[2])
    assert [p["stem"] for p in sess["photos"]] == [n[:-4] for n in names]
    q = lambda f, k: base + "/photos/img?" + urllib.parse.urlencode({"s": rel, "f": f, "k": k})
    code, ctype, body = get(q(names[0], "full"))
    assert code == 200 and ctype == "image/jpeg" and Image.open(__import__("io").BytesIO(body)).size == (1200, 800)
    assert get(q(names[0], "grid"))[0] == 200
    # Only proven copies, only inside the backup.
    for bad in ("DCIM/100NZ8__/NOT_PROVEN.JPG", "../../../etc/passwd", "/etc/passwd", ".offload/manifest.xxh128"):
        assert get(q(bad, "full"))[0] == 404
    assert get(base + "/photos/api/session?s=DUMPS/../..")[0] == 404


def test_marks_from_the_phone_are_kept_like_the_rigs(served):
    base, rel, names, sh, gate, vault = served
    stem = names[1][:-4]
    def post(body):
        req = urllib.request.Request(base + "/photos/api/mark", data=json.dumps(body).encode(), method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    assert post({"s": rel, "stem": stem, "mark": "reject"})["ok"]
    root = webphotos.PhotoSource(sh).marks_root()
    assert marks.load(root, "v1", rel) == {stem: "reject"}
    assert post({"s": rel, "stem": stem, "mark": None})["ok"]
    assert marks.load(root, "v1", rel) == {}
    assert not post({"s": rel, "stem": stem, "mark": "delete"})["ok"]
    assert not post({"s": rel, "stem": "../x", "mark": "keep"})["ok"]
    assert any(c[0] == "review-note" for c in gate.calls) or sh.checks_dir() is None
