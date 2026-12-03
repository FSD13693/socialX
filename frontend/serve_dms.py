"""Serve DMS frontend on port 7080 and proxy /api/dms to the backend.

Supports both:
  http://localhost:7080/login.html
  http://localhost:7080/dms/login.html
"""

from __future__ import annotations

import argparse
import http.client
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent
DEFAULT_BACKEND = os.getenv("DMS_BACKEND_URL", "http://127.0.0.1:8000")


class DmsHandler(BaseHTTPRequestHandler):
    backend_url = DEFAULT_BACKEND

    def do_GET(self) -> None:
        if self.path.startswith("/api/dms"):
            self._proxy()
            return
        self._serve_static()

    def do_POST(self) -> None:
        self._proxy_or_method_not_allowed()

    def do_PUT(self) -> None:
        self._proxy_or_method_not_allowed()

    def do_PATCH(self) -> None:
        self._proxy_or_method_not_allowed()

    def do_DELETE(self) -> None:
        self._proxy_or_method_not_allowed()

    def do_OPTIONS(self) -> None:
        if self.path.startswith("/api/dms"):
            self._proxy()
            return
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _proxy_or_method_not_allowed(self) -> None:
        if self.path.startswith("/api/dms"):
            self._proxy()
            return
        self.send_error(405, "Method Not Allowed")

    def _static_path(self) -> str:
        path = urlsplit(self.path).path
        # Local + gateway-style /dms prefix
        if path == "/dms" or path.startswith("/dms/"):
            path = path[4:] or "/"
        if path in ("", "/"):
            path = "/index.html"
        return path

    def _serve_static(self) -> None:
        path = self._static_path()
        file_path = (ROOT / path.lstrip("/")).resolve()
        if not str(file_path).startswith(str(ROOT)) or not file_path.is_file():
            self.send_error(404, "Not Found")
            return
        content_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _proxy(self) -> None:
        parsed = urlsplit(self.backend_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else None
        headers = {
            key: value
            for key, value in self.headers.items()
            if key.lower() not in {"host", "content-length", "connection"}
        }
        headers["Host"] = f"{host}:{port}" if parsed.port else host
        try:
            conn = conn_cls(host, port, timeout=60)
            conn.request(self.command, self.path, body=body, headers=headers)
            response = conn.getresponse()
            payload = response.read()
            self.send_response(response.status)
            for key, value in response.getheaders():
                if key.lower() in {"transfer-encoding", "connection", "content-length"}:
                    continue
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            conn.close()
        except OSError as exc:
            message = f"Backend unavailable at {self.backend_url}: {exc}".encode()
            self.send_response(502)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(message)))
            self.end_headers()
            self.wfile.write(message)

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, internalJWT")

    def log_message(self, format: str, *args) -> None:
        print(f"[dms-ui] {self.address_string()} - {format % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve DMS UI on port 7080")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=7080)
    parser.add_argument("--backend", default=DEFAULT_BACKEND)
    args = parser.parse_args()

    DmsHandler.backend_url = args.backend.rstrip("/")
    server = ThreadingHTTPServer((args.host, args.port), DmsHandler)
    print(f"DMS UI:  http://localhost:{args.port}/")
    print(f"DMS UI:  http://localhost:{args.port}/dms/")
    print(f"API:     /api/dms/** -> {DmsHandler.backend_url}/api/dms/**")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped")
        server.server_close()


if __name__ == "__main__":
    main()
