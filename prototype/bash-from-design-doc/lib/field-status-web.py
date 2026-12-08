#!/usr/bin/env python3
"""Phone status page for the On the GO Backup rig.

Serves the same status the 2.8" screen shows:
  /              the page (polls /status.json every 2 s)
  /status.json   the backup script's status file
  /history.json  the last 20 runs from DUMPS/history.tsv

Read-only by design: nothing here can start, stop, format or delete.
Reachable at http://10.42.0.1 on the rig's hotspot, or over Tailscale.
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import foconfig  # noqa: E402

CONF = foconfig.load()
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            with open(PAGE, "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/status.json":
            body = json.dumps(foconfig.read_status(CONF)).encode()
            self._send(200, body, "application/json")
        elif path == "/history.json":
            body = json.dumps(foconfig.read_history(CONF)).encode()
            self._send(200, body, "application/json")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, *args):
        pass


def main():
    port = int(os.environ.get("WEB_PORT", CONF.get("WEB_PORT", "80")))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
