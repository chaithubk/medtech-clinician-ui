"""Stdlib HTTP server: static page, JSON snapshot and Server-Sent Events push."""

from __future__ import annotations

import json
import logging
import queue
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Tuple

from .state import DashboardState

log = logging.getLogger("clinician_ui.http")

STATIC_DIR = Path(__file__).resolve().parent / "static"
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css"}
SSE_HEARTBEAT_S = 15.0
SSE_QUEUE_MAX = 32


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: Tuple[str, int], state: DashboardState) -> None:
        self.state = state
        self.shutting_down = threading.Event()
        super().__init__(address, _Handler)

    def shutdown(self) -> None:
        self.shutting_down.set()
        super().shutdown()


class _Handler(BaseHTTPRequestHandler):
    server: DashboardServer
    server_version = "medtech-clinician-ui"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (stdlib signature)
        log.debug("%s " + format, self.address_string(), *args)

    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        path = self.path.split("?", 1)[0]
        if path == "/api/state":
            self._json(self.server.state.snapshot())
        elif path == "/api/events":
            self._sse()
        elif path == "/healthz":
            health = self.server.state.health()
            self._json(health, HTTPStatus.OK if health["ok"] else HTTPStatus.SERVICE_UNAVAILABLE)
        else:
            self._static("index.html" if path == "/" else path.lstrip("/"))

    def _headers(self, status: HTTPStatus, ctype: str, length: int | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def _json(self, body: Dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(body).encode()
        self._headers(status, "application/json", len(data))
        self.wfile.write(data)

    def _static(self, name: str) -> None:
        target = (STATIC_DIR / name).resolve()
        ctype = CONTENT_TYPES.get(target.suffix)
        if STATIC_DIR not in target.parents or ctype is None or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = target.read_bytes()
        self._headers(HTTPStatus.OK, ctype, len(data))
        self.wfile.write(data)

    def _sse(self) -> None:
        q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=SSE_QUEUE_MAX)

        def push(snap: Dict[str, Any]) -> None:
            try:
                q.put_nowait(snap)
            except queue.Full:  # slow client: drop the oldest, keep the newest
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                q.put_nowait(snap)

        self._headers(HTTPStatus.OK, "text/event-stream")
        self.server.state.subscribe(push)
        try:
            self._send_event(self.server.state.snapshot())
            while not self.server.shutting_down.is_set():
                try:
                    self._send_event(q.get(timeout=SSE_HEARTBEAT_S))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.server.state.unsubscribe(push)

    def _send_event(self, snap: Dict[str, Any]) -> None:
        self.wfile.write(f"id: {snap['seq']}\ndata: {json.dumps(snap)}\n\n".encode())
        self.wfile.flush()
