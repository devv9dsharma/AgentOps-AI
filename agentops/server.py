import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, ValidationError

from .contracts import Message
from .orchestrator import Orchestrator
from .planner import EXAMPLES

WEB = Path(__file__).resolve().parent / "web"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/dashboard.css": ("dashboard.css", "text/css; charset=utf-8"),
    "/dashboard.js": ("dashboard.js", "text/javascript; charset=utf-8"),
}


class Question(Message):
    question: str = Field(min_length=1, max_length=300)


class Dashboard(HTTPServer):
    def __init__(self, service: Orchestrator, port: int):
        self.service = service
        super().__init__(("127.0.0.1", port), Handler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address


class Handler(BaseHTTPRequestHandler):
    def respond(self, code: int, content: bytes, kind: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(content)

    def json(self, code: int, payload: dict) -> None:
        self.respond(code, json.dumps(payload).encode(), "application/json; charset=utf-8")

    def local_host(self) -> bool:
        port = self.server.server_port
        if self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return True
        self.json(400, {"error": "Use the local dashboard URL."})
        return False

    def do_GET(self) -> None:
        if not self.local_host():
            return
        path = urlsplit(self.path).path
        service = self.server.service
        if path in ASSETS:
            name, content_type = ASSETS[path]
            self.respond(200, (WEB / name).read_bytes(), content_type)
        elif path == "/api/meta":
            self.json(200, {
                "fixture_id": service.fixture.manifest["fixture_id"], "catalog": service.fixture.catalog,
                "rows": service.fixture.manifest["config"]["row_count"], "examples": EXAMPLES,
            })
        elif path.startswith("/api/trace/"):
            self.send_trace(path.removeprefix("/api/trace/"))
        else:
            self.json(404, {"error": "Route not found."})

    def send_trace(self, correlation_id: str) -> None:
        try:
            if str(UUID(correlation_id)) != correlation_id:
                raise ValueError
        except ValueError:
            self.json(400, {"error": "Invalid correlation ID."})
            return
        trace = self.server.service.audit.trace(correlation_id)
        if not trace:
            self.json(404, {"error": "Trace not found."})
            return
        self.json(200, {"correlation_id": correlation_id, "events": trace})

    def do_POST(self) -> None:
        if not self.local_host():
            return
        if urlsplit(self.path).path != "/api/ask":
            self.json(404, {"error": "Route not found."})
            return
        if self.headers.get_content_type() != "application/json":
            self.json(415, {"error": "Send an application/json request."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError
            question = Question.model_validate_json(self.rfile.read(size))
        except (ValidationError, ValueError):
            self.json(400, {"error": "Send a JSON object with a question of 1–300 characters."})
            return
        answer = self.server.service.ask(question.question)
        self.json(200, answer.model_dump(mode="json"))


def serve(service: Orchestrator, port: int) -> None:
    if not 0 <= port <= 65535:
        raise ValueError("Use a port from 0 to 65535")
    with Dashboard(service, port) as server:
        print(f"Local: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
