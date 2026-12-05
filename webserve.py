"""The local HTTP server the windows load from: an allowlist of web/, previews/ and assets/, decided at
startup. Split out of app.py."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler

import core

WEB = core.BASE / "web"
ASSETS = core.BASE / "assets"
PREVIEWS = WEB / "previews"   # copied from firmware/previews/ by tools/build.py, with clawd.js


CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".js": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
                 ".png": "image/png", ".ndjson": "application/x-ndjson; charset=utf-8",
                 ".svg": "image/svg+xml", ".woff2": "font/woff2"}   # the settings window's lockup and fonts


def build_allowlist() -> dict:
    """Exact paths decided at startup: /web/<file> and /previews/<file>, nothing else."""
    table = {}
    for prefix, folder in (("/web/", WEB), ("/previews/", PREVIEWS), ("/assets/", ASSETS)):
        for path in folder.rglob("*"):
            if path.is_file() and not path.is_symlink() and path.suffix in CONTENT_TYPES and not path.name.startswith("."):
                table[prefix + path.relative_to(folder).as_posix()] = path
    return table


class StaticHandler(BaseHTTPRequestHandler):
    server_version = "miqipet-app"
    sys_version = ""

    def log_message(self, format, *args):  # noqa: A002
        pass

    def do_GET(self):
        # Only our own windows: a page elsewhere reaching this port by DNS rebinding has another Host
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_address[1]}":
            self.send_error(403)
            return
        # Nor a page of another site loading these as subresources (a script, an image, a fetch): the
        # browsers that send Sec-Fetch-Site say so; our own windows are same-origin
        if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
            self.send_error(403)
            return
        url_path = self.path.split("?")[0]
        path = self.server.allowlist.get(url_path)
        content_type = CONTENT_TYPES[path.suffix] if path else None
        if path is None:
            self.send_error(404)
            return
        try:
            body = path.read_bytes()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(body)
