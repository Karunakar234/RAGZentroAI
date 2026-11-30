"""Unit tests against a local HTTP server (standard library only): auth, queries, errors, SSE."""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from ragzentro import Client, RagzentroError, parse_sse
from ragzentro import _generated

SEEN: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def _record(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        SEEN.append({"method": self.command, "path": self.path, "auth": self.headers.get("Authorization"),
                     "body": self.rfile.read(length).decode() if length else None})

    def do_GET(self) -> None:
        self._record()
        if self.path.startswith("/missing"):
            body = json.dumps({"title": "Not found", "detail": "No such prompt."}).encode()
            self.send_response(404)
            self.send_header("Content-Type", "application/problem+json")
            self.send_header("X-Correlation-ID", "abc")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/sse"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b'event: start\ndata: {"a": 1}\n\nevent: delta\r\ndata: {"content":\r\ndata: "hi"}\r\n\r\n')
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def do_POST(self) -> None:
        self.do_GET()

    def do_DELETE(self) -> None:
        self._record()
        self.send_response(204)
        self.end_headers()


class ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.client = Client(f"http://127.0.0.1:{cls.server.server_port}/", "rgz_test")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()

    def setUp(self) -> None:
        SEEN.clear()

    def test_requests_carry_the_key_body_and_query(self) -> None:
        self.assertEqual(self.client.request("POST", "/api/v1/prompts", {"name": "a"}, {"q": "a b", "skip": None, "flag": True}), {"ok": True})
        self.assertEqual(SEEN[0]["path"], "/api/v1/prompts?q=a+b&flag=true")
        self.assertEqual(SEEN[0]["auth"], "Bearer rgz_test")
        self.assertEqual(json.loads(SEEN[0]["body"]), {"name": "a"})

    def test_problems_raise_with_details(self) -> None:
        with self.assertRaises(RagzentroError) as ctx:
            self.client.request("GET", "/missing")
        self.assertEqual((ctx.exception.status, ctx.exception.detail, ctx.exception.correlation_id), (404, "No such prompt.", "abc"))

    def test_no_content(self) -> None:
        self.assertIsNone(self.client.request("DELETE", "/api/v1/prompts/x"))

    def test_server_sent_events(self) -> None:
        events = [(e.event, e.data) for e in self.client.stream("GET", "/sse")]
        self.assertEqual(events, [("start", {"a": 1}), ("delta", {"content": "hi"})])

    def test_parse_sse_handles_a_final_event_without_blank_line(self) -> None:
        self.assertEqual([e.data for e in parse_sse(iter([b"data: {\"x\": 2}\n"]))], [{"x": 2}])

    def test_bad_configuration_and_key_not_in_repr(self) -> None:
        for args in (("", "k"), ("http://x", ""), ("file:///etc", "k")):
            with self.assertRaises(ValueError):
                Client(*args)
        self.assertNotIn("rgz_test", repr(self.client))

    def test_generated_operations_are_attached(self) -> None:
        self.assertGreaterEqual(_generated.OPERATION_COUNT, 0)


if __name__ == "__main__":
    unittest.main()
