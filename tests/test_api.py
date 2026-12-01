import json
import socket
from http.client import HTTPResponse
from threading import Thread
from types import SimpleNamespace

from agentops.fixture import create_fixture
from agentops.orchestrator import Orchestrator
from agentops.server import Handler


def exchange(service, method, path, body=None, content_type="application/json", host="127.0.0.1:12345"):
    server = SimpleNamespace(service=service, server_port=12345)
    request = f"{method} {path} HTTP/1.0\r\nHost: {host}\r\n"
    payload = b""
    if body is not None:
        payload = json.dumps(body).encode()
        request += f"Content-Type: {content_type}\r\nContent-Length: {len(payload)}\r\n"
    client, listener = socket.socketpair()
    with client, listener:
        client.settimeout(5)
        thread = Thread(target=Handler, args=(listener, ("127.0.0.1", 123), server), daemon=True)
        thread.start()
        client.sendall((request + "\r\n").encode() + payload)
        response = HTTPResponse(client)
        response.begin()
        data = response.read()
        thread.join(timeout=5)
        assert not thread.is_alive()
        if response.headers.get_content_type() == "application/json":
            data = json.loads(data)
        return response.status, data


def test_api_replays_the_trace_for_an_answer(tmp_path):
    fixture = create_fixture(tmp_path / "tiny", 1729, 8, tiny=True)
    service = Orchestrator(fixture, tmp_path / "audit.sqlite3")
    assert exchange(service, "GET", "/")[0] == 200
    status, meta = exchange(service, "GET", "/api/meta")
    assert status == 200 and meta["rows"] == 8
    status, answer = exchange(service, "POST", "/api/ask", {"question": "revenue by channel"})
    assert status == 200 and answer["status"] == "answered"
    status, trace = exchange(service, "GET", "/api/trace/" + answer["correlation_id"])
    assert status == 200 and trace["events"][-1]["detail"] == answer


def test_api_rejects_bad_requests(tmp_path):
    fixture = create_fixture(tmp_path / "tiny", 1729, 8, tiny=True)
    service = Orchestrator(fixture, tmp_path / "audit.sqlite3")
    assert exchange(service, "POST", "/api/ask", {"question": " " * 301})[0] == 400
    assert exchange(service, "POST", "/api/ask", {"question": "orders"}, "text/plain")[0] == 415
    assert exchange(service, "GET", "/api/trace/invalid")[0] == 400
    assert exchange(service, "GET", "/api/trace/00000000-0000-0000-0000-000000000000")[0] == 404
    assert exchange(service, "GET", "/api/meta", host="example.invalid")[0] == 400
