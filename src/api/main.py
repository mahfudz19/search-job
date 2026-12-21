import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv

from api.controllers import jobs_controller

load_dotenv()
_API_KEY = os.environ.get("GET_JOB_API_KEY", "").strip()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, default=str, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _auth_ok(self) -> bool:
        if not _API_KEY or hmac.compare_digest(self.headers.get("X-Api-Key", ""), _API_KEY):
            return True
        self._send(401, {"error": "unauthorized"})
        return False

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n > 0 else {}

    def do_GET(self) -> None:
        p = urlparse(self.path)
        if p.path != "/health" and not self._auth_ok():
            return
        self._send(*jobs_controller.handle_get(p.path, parse_qs(p.query)))

    def do_POST(self) -> None:
        if not self._auth_ok():
            return
        self._send(*jobs_controller.handle_post(urlparse(self.path).path, self._body()))

    def do_PATCH(self) -> None:
        if not self._auth_ok():
            return
        self._send(*jobs_controller.handle_patch(urlparse(self.path).path, self._body()))


if __name__ == "__main__":
    port = int(os.environ.get("PORT") or 1001)
    print(f"get-job API listening on :{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()