#!/usr/bin/env python3
"""Minimal zero-dependency web server for Quebec French translation via DeepSeek Flash."""

from __future__ import annotations

import json
import mimetypes
import os
import signal
import sys
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from prompts import DEFAULT_MODE, PROMPTS

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

MAX_INPUT_CHARS = 50_000
MAX_BODY_BYTES = 256_000
UPSTREAM_TIMEOUT_SECONDS = 60

STATIC_ROUTES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json; charset=utf-8"),
    "/sw.js": ("sw.js", "application/javascript; charset=utf-8"),
    "/apple-touch-icon.png": ("icons/apple-touch-icon.png", "image/png"),
    "/icons/apple-touch-icon.png": ("icons/apple-touch-icon.png", "image/png"),
    "/icons/favicon-32.png": ("icons/favicon-32.png", "image/png"),
    "/icons/icon-192.png": ("icons/icon-192.png", "image/png"),
    "/icons/icon-512.png": ("icons/icon-512.png", "image/png"),
}


TEMPLATED_FILES = {"index.html", "manifest.webmanifest", "sw.js"}


def normalize_base_path(raw: str) -> str:
    """Normalize BASE_PATH to '' (root) or '/prefix' (leading slash, no trailing slash)."""
    stripped = raw.strip().strip("/")
    return f"/{stripped}" if stripped else ""


class AppConfig:
    """Runtime configuration loaded from environment variables."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        host: str | None = None,
        port: int | None = None,
        base_path: str | None = None,
    ) -> None:
        self.api_key = (
            api_key if api_key is not None else os.environ.get("DEEPSEEK_API_KEY", "").strip()
        )
        raw_base = (
            base_url
            if base_url is not None
            else os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip()
        )
        self.base_url = raw_base.rstrip("/")
        self.model = (
            model if model is not None else os.environ.get("DEEPSEEK_MODEL", "deepseek-flash").strip()
        )
        self.host = host if host is not None else os.environ.get("HOST", "127.0.0.1").strip()
        self.port = port if port is not None else int(os.environ.get("PORT", "8080"))
        self.base_path = normalize_base_path(
            base_path if base_path is not None else os.environ.get("BASE_PATH", "")
        )


class TranslatorServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], config: AppConfig) -> None:
        self.config = config
        super().__init__(server_address, TranslatorHandler)


def build_upstream_payload(text: str, mode: str, model: str) -> bytes:
    """Build the OpenAI-compatible DeepSeek chat completions payload."""
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": PROMPTS[mode]},
            {"role": "user", "content": text},
        ],
        "stream": True,
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def parse_sse_data_line(raw_line: bytes) -> tuple[str | None, bool]:
    """Parse one line from DeepSeek's SSE stream.

    Returns (delta_text, is_done).
    """
    line = raw_line.decode("utf-8", errors="replace").strip()
    if not line or line.startswith(":") or not line.startswith("data:"):
        return None, False

    data = line[5:].strip()
    if data == "[DONE]":
        return None, True

    try:
        chunk = json.loads(data)
    except json.JSONDecodeError:
        return None, False

    choices = chunk.get("choices")
    if not isinstance(choices, list) or not choices:
        return None, False

    delta = choices[0].get("delta")
    if not isinstance(delta, dict):
        return None, False

    content = delta.get("content")
    if isinstance(content, str) and content:
        return content, False
    return None, False


def format_sse_event(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


class TranslatorHandler(BaseHTTPRequestHandler):
    server: TranslatorServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        if os.environ.get("QUIET_LOGS") == "1":
            return
        super().log_message(format, *args)

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _route_path(self) -> str:
        """Strip query string and optional BASE_PATH prefix from the incoming path."""
        path = self.path.split("?", 1)[0]
        base = self.server.config.base_path
        if base:
            if path == base:
                return "/"
            if path.startswith(f"{base}/"):
                return path[len(base) :]
        return path

    def _send_static(self, filename: str, content_type: str) -> None:
        file_path = STATIC_DIR / filename
        if not file_path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset not found"})
            return
        data = file_path.read_bytes()
        base = self.server.config.base_path
        if filename in TEMPLATED_FILES:
            text = data.decode("utf-8").replace("__BASE_PATH__", base)
            data = text.encode("utf-8")
        guessed = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", guessed)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        if filename == "sw.js":
            self.send_header("Service-Worker-Allowed", f"{base}/")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = self._route_path()
        if path == "/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "model": self.server.config.model,
                    "configured": bool(self.server.config.api_key),
                    "base_path": self.server.config.base_path or "/",
                },
            )
            return

        if path in STATIC_ROUTES:
            filename, content_type = STATIC_ROUTES[path]
            self._send_static(filename, content_type)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        path = self._route_path()
        if path != "/api/translate":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return

        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid request body size"})
            return

        raw_body = self.rfile.read(length)
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Request body must be valid JSON"})
            return

        if not isinstance(body, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON object expected"})
            return

        text = body.get("text")
        mode = body.get("mode", DEFAULT_MODE)

        if not isinstance(text, str) or not text.strip():
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Text is required"})
            return
        if len(text) > MAX_INPUT_CHARS:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Text exceeds maximum length of {MAX_INPUT_CHARS} characters"},
            )
            return
        if not isinstance(mode, str) or mode not in PROMPTS:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Invalid mode. Expected one of: {', '.join(PROMPTS)}"},
            )
            return

        config = self.server.config
        if not config.api_key:
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "DEEPSEEK_API_KEY is not set on the server"},
            )
            return

        upstream_url = f"{config.base_url}/chat/completions"
        upstream_req = urllib.request.Request(
            upstream_url,
            data=build_upstream_payload(text.strip(), mode, config.model),
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "Authorization": f"Bearer {config.api_key}",
            },
            method="POST",
        )

        try:
            upstream_resp = urllib.request.urlopen(upstream_req, timeout=UPSTREAM_TIMEOUT_SECONDS)
        except urllib.error.HTTPError as exc:
            try:
                detail = _extract_upstream_error(exc)
                status = exc.code if 400 <= exc.code < 600 else HTTPStatus.BAD_GATEWAY
            finally:
                exc.close()
            self._send_json(status, {"error": f"DeepSeek API error ({exc.code}): {detail}"})
            return
        except urllib.error.URLError as exc:
            self._send_json(
                HTTPStatus.BAD_GATEWAY,
                {"error": f"Could not reach DeepSeek API: {exc.reason}"},
            )
            return
        except TimeoutError:
            self._send_json(HTTPStatus.GATEWAY_TIMEOUT, {"error": "DeepSeek API timed out"})
            return

        # Upstream succeeded; switch to Server-Sent Events streaming.
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            with upstream_resp:
                while True:
                    raw_line = upstream_resp.readline()
                    if not raw_line:
                        break
                    delta, is_done = parse_sse_data_line(raw_line)
                    if delta is not None:
                        self.wfile.write(format_sse_event({"delta": delta}))
                        self.wfile.flush()
                    if is_done:
                        break
            self.wfile.write(format_sse_event({"done": True}))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            # Client aborted/cancelled the stream.
            return
        except Exception as exc:  # pragma: no cover - defensive stream error path
            try:
                self.wfile.write(format_sse_event({"error": str(exc)}))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass


def _extract_upstream_error(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        return exc.reason or "Unknown error"
    if not raw:
        return exc.reason or "Unknown error"
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and isinstance(err.get("message"), str):
                return err["message"]
            if isinstance(err, str):
                return err
    except json.JSONDecodeError:
        pass
    return raw[:300]


def main() -> int:
    config = AppConfig()
    server = TranslatorServer((config.host, config.port), config)

    def _shutdown(signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _shutdown)

    key_status = "configured" if config.api_key else "MISSING (set DEEPSEEK_API_KEY)"
    print(
        f"Listening on http://{config.host}:{config.port} "
        f"(model={config.model}, api_key={key_status})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
