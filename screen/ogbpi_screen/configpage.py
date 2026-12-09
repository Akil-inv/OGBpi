"""Config page (A2): users and settings, reached only through SSH.

Listens on the Pi's localhost only. From a Mac:

    ssh -L 8080:localhost:8080 <user>@<pi>      then open http://localhost:8080

The SSH key is the login. The page never writes the setup file: it sends the
edited file to the core (`config-apply`), which checks it, keeps the old one and
replaces it. The settings list comes from the core (`config-schema`), so new
settings appear here without page changes.

Started on demand by systemd (socket activation) and exits after 10 idle minutes.
"""

import html
import json
import os
import socket
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

from .model import Gate

IDLE_EXIT = 600

STYLE = """body{font:16px -apple-system,Segoe UI,sans-serif;max-width:40em;margin:2em auto;padding:0 1em;
background:#0c0f14;color:#f0f4f8}h1{font-size:1.4em}label{display:block;margin-top:1.2em;font-weight:600}
small{color:#8b96a8;font-weight:400}input,textarea{width:100%;font:inherit;padding:.5em;margin-top:.3em;
background:#181d25;color:#f0f4f8;border:1px solid #343d4b;border-radius:8px;box-sizing:border-box}
button{margin-top:1.5em;font:inherit;font-weight:600;padding:.6em 1.4em;border:0;border-radius:10px;
background:#3b82f6;color:white}.err{background:#601014;padding:.8em;border-radius:8px}
.ok{background:#084a28;padding:.8em;border-radius:8px}"""


def toml_str(s):
    return json.dumps(s, ensure_ascii=False)


def build_toml(users, values, schema):
    lines = ["# OGBpi setup file. Edited on the config page; checked by the core.",
             "users = [" + ", ".join(toml_str(u) for u in users) + "]", "", "[settings]"]
    for s in schema.get("settings", []):
        v = values.get(s["key"], "")
        if s["type"] == "int":
            lines.append(f"{s['key']} = {int(v)}")
        else:
            lines.append(f"{s['key']} = {toml_str(v)}")
    return "\n".join(lines) + "\n"


def page(schema, msg=None, ok=False, users=None, values=None):
    users = users if users is not None else schema.get("users", {}).get("current", [])
    out = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>OGBpi setup</title>"
           f"<meta name='viewport' content='width=device-width'><style>{STYLE}</style></head><body>",
           "<h1>On the GO Backup: setup</h1>"]
    if msg:
        out.append(f"<p class='{'ok' if ok else 'err'}'>{html.escape(msg)}</p>")
    out.append("<form method='post'>")
    out.append("<label>Users <small>one per line; shown in “Whose photos?”. Removing a user never "
               "touches photos: their sessions keep the name.</small></label>")
    out.append(f"<textarea name='users' rows='4'>{html.escape(chr(10).join(users))}</textarea>")
    for s in schema.get("settings", []):
        cur = (values or {}).get(s["key"], s.get("current", ""))
        rng = f" ({s['min']}–{s['max']} {s.get('unit', '')})" if s["type"] == "int" else \
            f" ({' or '.join(s['options'])})" if s.get("options") else f" ({s.get('pattern', '')})"
        out.append(f"<label>{html.escape(s['key'].replace('_', ' '))}<small> · {html.escape(s.get('help', ''))}"
                   f"{html.escape(rng)}</small></label>")
        kind = "number" if s["type"] == "int" else "text"
        out.append(f"<input type='{kind}' name='{html.escape(s['key'])}' value='{html.escape(str(cur))}'>")
    out.append("<button>Save</button><p><small>Changes apply from the next backup, never in the middle of one."
               "</small></p></form></body></html>")
    return "".join(out).encode()


def make_handler(gate, touch):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, body, code=200):
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def schema(self):
            r = gate.call("config-schema")
            return r.get("result") if r.get("ok") else None

        def do_GET(self):
            touch()
            sc = self.schema()
            if sc is None:
                return self.send(b"<p>The core is not reachable.</p>", 503)
            self.send(page(sc))

        def do_POST(self):
            touch()
            # Only same-origin form posts (the page itself, over the SSH tunnel).
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlparse(origin).hostname not in ("localhost", "127.0.0.1"):
                return self.send(b"<p>Refused.</p>", 403)
            sc = self.schema()
            if sc is None:
                return self.send(b"<p>The core is not reachable.</p>", 503)
            n = int(self.headers.get("Content-Length", "0") or 0)
            form = urllib.parse.parse_qs(self.rfile.read(min(n, 65536)).decode(errors="replace"))
            users = [u.strip() for u in form.get("users", [""])[0].splitlines() if u.strip()]
            values = {s["key"]: form.get(s["key"], [""])[0].strip() for s in sc.get("settings", [])}
            try:
                text = build_toml(users, values, sc)
            except ValueError as e:
                return self.send(page(sc, f"Not saved: {e}", users=users, values=values))
            r = gate.call("config-apply", text=text)
            if r.get("ok"):
                self.send(page(self.schema() or sc, "Saved. Applies from the next backup.", ok=True))
            else:
                self.send(page(sc, f"Not saved: {r.get('error')}", users=users, values=values))

    return H


def main():
    gate = Gate()
    last = [time.time()]

    def touch():
        last[0] = time.time()

    handler = make_handler(gate, touch)
    if os.environ.get("LISTEN_FDS") == "1" and os.environ.get("LISTEN_PID") == str(os.getpid()):
        srv = HTTPServer(("127.0.0.1", 0), handler, bind_and_activate=False)
        srv.socket = socket.socket(fileno=3)
    else:
        srv = HTTPServer(("127.0.0.1", int(os.environ.get("OGBPI_CONFIG_PORT", "8080"))), handler)

    def idle_exit():
        while time.time() - last[0] < IDLE_EXIT:
            time.sleep(10)
        srv.shutdown()

    threading.Thread(target=idle_exit, daemon=True).start()

    # While this page is open the rig stays awake (a busy heartbeat for the core).
    hb = os.path.join(os.environ.get("OGBPI_RUN", "/run/ogbpi"), "hb", "config.json")

    def heartbeat():
        while True:
            try:
                with open(hb + ".tmp", "w") as f:
                    json.dump({"at": int(time.time()), "busy": True}, f)
                os.replace(hb + ".tmp", hb)
            except OSError:
                pass
            time.sleep(20)

    threading.Thread(target=heartbeat, daemon=True).start()
    print("config page on localhost", file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    finally:
        try:
            os.remove(hb)
        except OSError:
            pass


if __name__ == "__main__":
    main()
