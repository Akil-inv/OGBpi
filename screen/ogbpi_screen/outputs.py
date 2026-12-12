"""The shell's three outputs for the same screen (docs/DECISIONS.md §12):

1. the real 480x320 screen (a Linux framebuffer),
2. HDMI (another framebuffer, the screen enlarged),
3. the mirror: the live screen in a tablet or phone browser over the local
   network, taking taps. Off by default; `ogbpi-maint mirror on` (SSH, root)
   writes /run/ogbpi/mirror.json with a one-time code and opens the port. Off
   again at every reboot (/run is RAM) and while flight mode is on.
   Access: devices on the owner's Tailscale network need no code (Tailscale has
   already authenticated them); any other device enters the code once and is then
   remembered (a long-lived cookie, its hash kept in `paired_file`) across mirror
   off/on and reboots. `ogbpi-maint mirror forget` clears the remembered devices.

Framebuffers are found by size: one that is 480x320 (or 320x480) is the small
screen, any other is HDMI. Both can be named instead (`--fb`, `--hdmi`).
"""

import glob
import hashlib
import html
import http.cookies
import ipaddress
import io
import json
import os
import queue
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageChops

from .kit import H, W

# --- framebuffers --------------------------------------------------------------------


def fb_info(dev):
    n = os.path.basename(dev)
    base = f"/sys/class/graphics/{n}"
    rd = lambda f: open(os.path.join(base, f)).read().strip()  # noqa: E731
    w, h = (int(x) for x in rd("virtual_size").split(","))
    return {"w": w, "h": h, "bpp": int(rd("bits_per_pixel")), "stride": int(rd("stride")), "name": rd("name")}


def find_framebuffers():
    """(small screen, hdmi) device paths, either may be None."""
    small = hdmi = None
    for dev in sorted(glob.glob("/dev/fb[0-9]*")):
        try:
            i = fb_info(dev)
        except (OSError, ValueError):
            continue
        if {i["w"], i["h"]} == {W, H}:
            small = small or dev
        else:
            hdmi = hdmi or dev
    return small, hdmi


def rgb565(img):
    """RGB image → little-endian RGB565 bytes, using Pillow's C operations only."""
    r, g, b = img.split()
    low = ImageChops.add(g.point(lambda v: ((v >> 2) & 7) << 5), b.point(lambda v: v >> 3))
    high = ImageChops.add(r.point(lambda v: v & 0xF8), g.point(lambda v: v >> 5))
    return Image.merge("LA", (low, high)).tobytes()


class Framebuffer:
    def __init__(self, dev, rotate=0):
        self.dev = dev
        self.i = fb_info(dev)
        self.rotate = rotate
        self.f = open(dev, "r+b", buffering=0)

    def pair(self, token_hash):
        """Remember a device (kept across mirror off/on and reboots)."""
        self.tokens.add(token_hash)
        if self.paired_file:
            tmp = self.paired_file + ".tmp"
            try:
                with open(tmp, "w") as f:
                    json.dump(sorted(self.tokens), f)
                os.replace(tmp, self.paired_file)
            except OSError:
                pass

    def show(self, frame_1x, frame_2x=None):
        i = self.i
        src = frame_2x if (frame_2x is not None and i["w"] > 2 * W) else frame_1x
        img = src.rotate(self.rotate, expand=True) if self.rotate else src
        if i["h"] > i["w"] and img.width > img.height and {i["w"], i["h"]} == {W, H}:
            img = img.rotate(90, expand=True)
        if (img.width, img.height) != (i["w"], i["h"]):
            scale = min(i["w"] / img.width, i["h"] / img.height)
            size = (int(img.width * scale), int(img.height * scale))
            canvas = Image.new("RGB", (i["w"], i["h"]))
            canvas.paste(img.resize(size, Image.Resampling.BILINEAR),
                         ((i["w"] - size[0]) // 2, (i["h"] - size[1]) // 2))
            img = canvas
        if i["bpp"] == 16:
            data, bpp = rgb565(img), 2
        elif i["bpp"] == 32:
            data, bpp = img.tobytes("raw", "BGRX"), 4
        else:
            return
        row = i["w"] * bpp
        if i["stride"] == row:
            os.pwrite(self.f.fileno(), data, 0)
        else:
            for y in range(i["h"]):
                os.pwrite(self.f.fileno(), data[y * row:(y + 1) * row], y * i["stride"])

    def blank(self):
        try:
            os.pwrite(self.f.fileno(), b"\0" * (self.i["stride"] * self.i["h"]), 0)
        except OSError:
            pass


# --- mirror ------------------------------------------------------------------------------

PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<title>OGBpi screen</title>
<style>html,body{margin:0;height:100%;background:#0c0f14;color:#8b96a8;font:14px -apple-system,sans-serif}
#w{display:flex;align-items:center;justify-content:center;height:100%}
img{width:min(100vw,150vh);height:auto;image-rendering:auto;touch-action:manipulation;border-radius:8px}
#s{position:fixed;bottom:6px;left:10px}</style></head>
<body><div id="w"><img id="i" alt="screen"></div><div id="s">connecting…</div>
<a href="/photos/" style="position:fixed;bottom:6px;right:10px;color:#5aa5ff">Photos (pinch to zoom) ›</a>
<script>
const img=document.getElementById('i'), st=document.getElementById('s');
let seq=0;
async function loop(){
  for(;;){
    try{
      const r=await fetch('frame?after='+seq,{cache:'no-store'});
      if(r.status==200){seq=+r.headers.get('X-Seq');const b=await r.blob();
        const u=URL.createObjectURL(b);const old=img.src;img.src=u;if(old)URL.revokeObjectURL(old);st.textContent='live';}
      else if(r.status==403){st.textContent='Not allowed: get a new code with ogbpi-maint mirror on';return;}
    }catch(e){st.textContent='reconnecting…';await new Promise(r=>setTimeout(r,1500));}
  }
}
img.addEventListener('click',e=>{const b=img.getBoundingClientRect();
  const x=Math.round((e.clientX-b.left)*480/b.width), y=Math.round((e.clientY-b.top)*320/b.height);
  fetch('tap',{method:'POST',body:x+','+y});});
loop();
</script></body></html>"""


# Tailscale's address ranges: only devices signed in to the owner's tailnet use them.
TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
COOKIE_AGE = 10 * 365 * 24 * 3600


def is_tailnet(addr):
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return any(ip in n for n in TAILNET if ip.version == n.version)


def _h(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


class Mirror:
    """HTTP server for the mirror page. Taps go to `taps` (a queue of (x, y))."""

    def __init__(self, port, code, host="0.0.0.0", paired_file=None, trust=is_tailnet):
        self.code = code
        self.code_used = False
        self.paired_file = paired_file
        self.tokens = set()  # sha256 of each paired device's cookie
        if paired_file:
            try:
                with open(paired_file) as f:
                    self.tokens = set(x for x in json.load(f) if isinstance(x, str))
            except (OSError, ValueError, TypeError):
                pass
        self.taps = queue.Queue()
        self.cond = threading.Condition()
        self.seq = 0
        self.png = b""
        self.photos = None  # webphotos.PhotoSource: the photos pages (set by the screen)
        mirror = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def allowed(self):
                if trust(self.client_address[0]):
                    return True
                c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
                return "ogbpi" in c and _h(c["ogbpi"].value) in mirror.tokens

            def deny(self):
                self.send_response(403)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<p style='font:16px sans-serif'>Not allowed. On the rig over SSH run "
                                 b"<b>sudo ogbpi-maint mirror on</b> and open the link it prints.</p>")

            def do_GET(self):
                path, _, q = self.path.partition("?")
                params = dict(p.split("=", 1) for p in q.split("&") if "=" in p)
                if path == "/" and params.get("code") and self.allowed():
                    self.send_response(303)  # already allowed: drop the code from the address
                    self.send_header("Location", "/")
                    self.end_headers()
                    return
                if path == "/" and params.get("code"):
                    if not mirror.code_used and secrets.compare_digest(params["code"], mirror.code):
                        mirror.code_used = True
                        tok = secrets.token_urlsafe(24)
                        mirror.pair(_h(tok))
                        self.send_response(303)
                        self.send_header("Set-Cookie", f"ogbpi={tok}; HttpOnly; SameSite=Strict; Path=/; "
                                                       f"Max-Age={COOKIE_AGE}")
                        self.send_header("Location", "/")
                        self.end_headers()
                        return
                    return self.deny()
                if not self.allowed():
                    return self.deny()
                if path == "/photos":
                    self.send_response(301)
                    self.send_header("Location", "/photos/")
                    self.end_headers()
                    return
                if path.startswith("/photos/") and mirror.photos is not None:
                    from . import webphotos
                    qs = {k: v[0] for k, v in urllib.parse.parse_qs(q).items()}
                    try:
                        r = webphotos.handle_get(mirror.photos, path, qs)
                    except Exception:  # noqa: BLE001 - one bad request must not stop the server
                        r = (500, "text/plain", b"error")
                    if r is not None:
                        return self.send(*r)
                if path == "/":
                    body = PAGE.encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/frame":
                    after = int(params.get("after", "0") or 0)
                    with mirror.cond:
                        mirror.cond.wait_for(lambda: mirror.seq != after, timeout=15)
                        seq, png = mirror.seq, mirror.png
                    if seq == after:
                        self.send_response(204)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("X-Seq", str(seq))
                    self.send_header("Content-Length", str(len(png)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(png)
                else:
                    self.send_response(404)
                    self.end_headers()

            def send(self, code, ctype, body):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "private, max-age=3600" if ctype == "image/jpeg" else "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if not self.allowed():
                    return self.deny()
                n = int(self.headers.get("Content-Length", "0") or 0)
                if self.path.startswith("/photos/") and mirror.photos is not None:
                    from . import webphotos
                    body = self.rfile.read(min(n, 4096)).decode(errors="replace")
                    try:
                        r = webphotos.handle_post(mirror.photos, self.path, body)
                    except Exception:  # noqa: BLE001
                        r = (500, "text/plain", b"error")
                    return self.send(*(r or (404, "text/plain", b"not found")))
                body = self.rfile.read(min(n, 64)).decode(errors="replace")
                try:
                    x, y = (int(v) for v in body.split(","))
                    if 0 <= x <= W and 0 <= y <= H:
                        mirror.taps.put((x, y))
                except ValueError:
                    pass
                self.send_response(204)
                self.end_headers()

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def pair(self, token_hash):
        """Remember a device (kept across mirror off/on and reboots)."""
        self.tokens.add(token_hash)
        if self.paired_file:
            tmp = self.paired_file + ".tmp"
            try:
                with open(tmp, "w") as f:
                    json.dump(sorted(self.tokens), f)
                os.replace(tmp, self.paired_file)
            except OSError:
                pass

    def show(self, frame_1x, frame_2x=None):
        buf = io.BytesIO()
        (frame_2x if frame_2x is not None else frame_1x).save(buf, "PNG", compress_level=1)
        with self.cond:
            self.seq += 1
            self.png = buf.getvalue()
            self.cond.notify_all()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def read_mirror_file(path):
    """{'code': ..., 'port': ...} or None."""
    try:
        with open(path) as f:
            m = json.load(f)
        if isinstance(m.get("code"), str) and int(m.get("port", 0)) > 0:
            return m
    except (OSError, ValueError, TypeError):
        pass
    return None


__all__ = ["Framebuffer", "Mirror", "find_framebuffers", "read_mirror_file", "rgb565", "html"]
