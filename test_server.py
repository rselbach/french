"""Tests for the Quebec French translator server."""

from __future__ import annotations

import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from prompts import PROMPTS
from server import AppConfig, TranslatorServer, parse_sse_data_line

os.environ["QUIET_LOGS"] = "1"


class MockDeepSeekHandler(BaseHTTPRequestHandler):
    received_requests: list[dict[str, Any]] = []
    next_status: int = 200
    next_error_body: dict[str, Any] | None = None
    next_chunks: list[str] = ["Salut Troy, ", "tu viens-tu à Greendale?"]

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).received_requests.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "body": body,
            }
        )

        if type(self).next_status != 200:
            err = json.dumps(
                type(self).next_error_body or {"error": {"message": "Invalid API key"}}
            ).encode("utf-8")
            self.send_response(type(self).next_status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err)))
            self.end_headers()
            self.wfile.write(err)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()

        for text in type(self).next_chunks:
            chunk = {"choices": [{"delta": {"content": text}}]}
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class TranslatorServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mock_upstream = ThreadingHTTPServer(("127.0.0.1", 0), MockDeepSeekHandler)
        cls.mock_port = cls.mock_upstream.server_address[1]
        cls.mock_thread = threading.Thread(target=cls.mock_upstream.serve_forever, daemon=True)
        cls.mock_thread.start()

        config = AppConfig(
            api_key="test-deepseek-key",
            base_url=f"http://127.0.0.1:{cls.mock_port}",
            model="deepseek-flash",
            host="127.0.0.1",
            port=0,
        )
        cls.app_server = TranslatorServer(("127.0.0.1", 0), config)
        cls.app_port = cls.app_server.server_address[1]
        cls.app_thread = threading.Thread(target=cls.app_server.serve_forever, daemon=True)
        cls.app_thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.app_server.shutdown()
        cls.app_server.server_close()
        cls.mock_upstream.shutdown()
        cls.mock_upstream.server_close()

    def setUp(self) -> None:
        MockDeepSeekHandler.received_requests.clear()
        MockDeepSeekHandler.next_status = 200
        MockDeepSeekHandler.next_error_body = None
        MockDeepSeekHandler.next_chunks = ["Salut Troy, ", "tu viens-tu à Greendale?"]
        self.app_server.config.api_key = "test-deepseek-key"

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.app_port}{path}"

    def _post_json(self, path: str, payload: dict[str, Any]) -> tuple[int, dict[str, str], bytes]:
        req = urllib.request.Request(
            self._url(path),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, dict(exc.headers), exc.read()
            finally:
                exc.close()

    def test_parse_sse_data_line(self) -> None:
        self.assertEqual(parse_sse_data_line(b""), (None, False))
        self.assertEqual(parse_sse_data_line(b": keep-alive\n"), (None, False))
        self.assertEqual(parse_sse_data_line(b"data: [DONE]\n"), (None, True))
        self.assertEqual(
            parse_sse_data_line(b'data: {"choices":[{"delta":{"content":"All\xc3\xb4"}}]}\n'),
            ("Allô", False),
        )

    def test_static_assets_and_health(self) -> None:
        with urllib.request.urlopen(self._url("/"), timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("sourceInput", html)
            self.assertIn("modeMenu", html)
            self.assertIn('rel="manifest"', html)
            self.assertIn('rel="apple-touch-icon"', html)
            self.assertNotIn("topbar", html)

        for asset in ("/styles.css", "/app.js"):
            with urllib.request.urlopen(self._url(asset), timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(resp.read()), 0)

        with urllib.request.urlopen(self._url("/manifest.webmanifest"), timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("application/manifest+json", resp.headers.get("Content-Type", ""))
            manifest = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(manifest["display"], "standalone")
            self.assertGreaterEqual(len(manifest["icons"]), 2)

        with urllib.request.urlopen(self._url("/sw.js"), timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Service-Worker-Allowed"), "/")
            self.assertIn("french-qc-shell", resp.read().decode("utf-8"))

        for icon_path in (
            "/apple-touch-icon.png",
            "/icons/apple-touch-icon.png",
            "/icons/favicon-32.png",
            "/icons/icon-192.png",
            "/icons/icon-512.png",
        ):
            with urllib.request.urlopen(self._url(icon_path), timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "image/png")
                data = resp.read()
                self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))

        with urllib.request.urlopen(self._url("/health"), timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(
                data,
                {"ok": True, "model": "deepseek-flash", "configured": True, "base_path": "/"},
            )

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self._url("/../server.py"), timeout=5)
        self.assertEqual(ctx.exception.code, 404)
        ctx.exception.close()

    def test_translate_streams_each_mode_with_dedicated_prompt(self) -> None:
        cases = [
            ("default", "Hey Troy, coming to Greendale tonight?"),
            ("formal", "Hello Dean Pelton, please confirm the study room booking."),
            ("meta", "How do I politely decline an invite to Abed's marathon?"),
        ]

        for mode, text in cases:
            with self.subTest(mode=mode):
                MockDeepSeekHandler.received_requests.clear()
                status, headers, raw = self._post_json("/api/translate", {"text": text, "mode": mode})
                self.assertEqual(status, 200)
                self.assertIn("text/event-stream", headers.get("Content-Type", ""))

                events = [
                    json.loads(line[5:].strip())
                    for line in raw.decode("utf-8").splitlines()
                    if line.startswith("data:")
                ]
                deltas = [e["delta"] for e in events if "delta" in e]
                self.assertEqual("".join(deltas), "Salut Troy, tu viens-tu à Greendale?")
                self.assertTrue(events[-1].get("done"))

                self.assertEqual(len(MockDeepSeekHandler.received_requests), 1)
                sent = MockDeepSeekHandler.received_requests[0]
                self.assertEqual(sent["path"], "/chat/completions")
                self.assertEqual(sent["auth"], "Bearer test-deepseek-key")
                self.assertEqual(sent["body"]["model"], "deepseek-flash")
                self.assertTrue(sent["body"]["stream"])
                self.assertEqual(sent["body"]["messages"][0]["content"], PROMPTS[mode])
                self.assertEqual(sent["body"]["messages"][1]["content"], text)

    def test_validation_and_error_handling(self) -> None:
        status, _, raw = self._post_json("/api/translate", {"text": "   ", "mode": "default"})
        self.assertEqual(status, 400)
        self.assertIn("Text is required", json.loads(raw)["error"])

        status, _, raw = self._post_json("/api/translate", {"text": "Hi", "mode": "pirate"})
        self.assertEqual(status, 400)
        self.assertIn("Invalid mode", json.loads(raw)["error"])

        self.app_server.config.api_key = ""
        status, _, raw = self._post_json("/api/translate", {"text": "Hi", "mode": "default"})
        self.assertEqual(status, 503)
        self.assertIn("DEEPSEEK_API_KEY", json.loads(raw)["error"])

        self.app_server.config.api_key = "bad-key"
        MockDeepSeekHandler.next_status = 401
        MockDeepSeekHandler.next_error_body = {"error": {"message": "Authentication Fails"}}
        status, _, raw = self._post_json("/api/translate", {"text": "Hi", "mode": "default"})
        self.assertEqual(status, 401)
        self.assertIn("Authentication Fails", json.loads(raw)["error"])


    def test_base_path_subpath_routing_and_pwa_templating(self) -> None:
        self.app_server.config.base_path = "/french"
        try:
            for url_path in ("/", "/french", "/french/"):
                with urllib.request.urlopen(self._url(url_path), timeout=5) as resp:
                    html = resp.read().decode("utf-8")
                    self.assertIn('content="/french"', html)
                    self.assertIn('href="/french/manifest.webmanifest"', html)
                    self.assertIn('href="/french/styles.css"', html)
                    self.assertIn('src="/french/app.js"', html)

            with urllib.request.urlopen(self._url("/french/manifest.webmanifest"), timeout=5) as resp:
                manifest = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(manifest["start_url"], "/french/")
                self.assertEqual(manifest["scope"], "/french/")
                self.assertEqual(manifest["icons"][0]["src"], "/french/icons/icon-192.png")

            with urllib.request.urlopen(self._url("/french/sw.js"), timeout=5) as resp:
                self.assertEqual(resp.headers.get("Service-Worker-Allowed"), "/french/")
                self.assertIn('const BASE_PATH = "/french";', resp.read().decode("utf-8"))

            status, _, raw = self._post_json(
                "/french/api/translate", {"text": "Hey Troy", "mode": "default"}
            )
            self.assertEqual(status, 200)
            self.assertIn("Salut Troy", raw.decode("utf-8"))
        finally:
            self.app_server.config.base_path = ""


if __name__ == "__main__":
    unittest.main()
