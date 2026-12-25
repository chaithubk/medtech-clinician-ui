"""Stdlib HTTP server: static page, JSON snapshot, Server-Sent Events push, sign-in and acknowledge."""

from __future__ import annotations

import http.client
import json
import logging
import queue
import threading
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from .auth import Sessions, SignInError
from .mqtt_client import AcknowledgeError
from .state import DashboardState

log = logging.getLogger("clinician_ui.http")

STATIC_DIR = Path(__file__).resolve().parent / "static"
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css"}
SSE_HEARTBEAT_S = 15.0
SSE_QUEUE_MAX = 32
BODY_MAX = 1024
BODY_TIMEOUT_S = 5.0
COOKIE = "clinician_session"


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self, address: Tuple[str, int], state: DashboardState, sessions: Optional[Sessions] = None
    ) -> None:
        self.state = state
        self.sessions = sessions or Sessions(None)
        self.acknowledge: Optional[Callable[[str, Optional[str], str], None]] = None
        self.shutting_down = threading.Event()
        super().__init__(address, _Handler)

    def answers(self) -> bool:
        """Whether a request gets a reply, which needs the accept loop and the state lock."""
        host, port = self.server_address[:2]
        # Linux connects to loopback when the address is the "every interface" one.
        conn = http.client.HTTPConnection(str(host), port, timeout=5)
        try:
            conn.request("GET", "/healthz")
            conn.getresponse().read()
            return True
        except (OSError, http.client.HTTPException):
            return False
        finally:
            conn.close()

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
        elif path == "/api/session":
            self._session()
        elif path == "/api/events":
            self._sse()
        elif path == "/healthz":
            health = self.server.state.health()
            self._json(health, HTTPStatus.OK if health["ok"] else HTTPStatus.SERVICE_UNAVAILABLE)
        else:
            self._static("index.html" if path == "/" else path.lstrip("/"))

    def do_POST(self) -> None:  # noqa: N802 (stdlib naming)
        try:
            body = self._body()
            if self.path == "/api/sign-in":
                self._sign_in(str(body["user"]), str(body["pin"]))
            elif self.path == "/api/sign-out":
                self.server.sessions.sign_out(self._token())
                self._session("")
            elif self.path == "/api/acknowledge":
                self._acknowledge(body["alarm_id"], body["patient_id"])
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except (KeyError, TypeError, ValueError, OSError):
            self._json({"error": "Bad request"}, HTTPStatus.BAD_REQUEST)

    def _body(self) -> Dict[str, Any]:
        # A web page on another site cannot send this type without permission (CORS), so
        # together with the SameSite cookie it cannot act for a signed-in user.
        if self.headers.get_content_type() != "application/json":
            raise ValueError("not JSON")
        length = int(self.headers.get("Content-Length", ""))
        if not 0 < length <= BODY_MAX:
            raise ValueError("bad length")
        self.connection.settimeout(BODY_TIMEOUT_S)
        body = json.loads(self.rfile.read(length))
        if not isinstance(body, dict):
            raise ValueError("not an object")
        return body

    def _token(self) -> str:
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return ""
        return cookie.value if cookie else ""

    def _session(self, new_token: Optional[str] = None, extend: bool = False) -> None:
        """Who is signed in. A new token is also set as the cookie; "" removes the cookie."""
        token = self._token() if new_token is None else new_token
        user, left = self.server.sessions.user(token, extend)
        cookie = None
        if new_token is not None:
            max_age = "" if new_token else "; Max-Age=0"
            cookie = f"{COOKIE}={new_token}; HttpOnly; SameSite=Strict; Path=/{max_age}"
        self._json(
            {"configured": self.server.sessions.configured(), "user": user, "expires_in_s": left},
            cookie=cookie,
        )

    def _sign_in(self, user: str, pin: str) -> None:
        try:
            token = self.server.sessions.sign_in(user, pin)
        except SignInError as exc:
            self._json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            return
        self.server.sessions.sign_out(self._token())
        self._session(token)

    def _acknowledge(self, alarm_id: str, patient_id: Optional[str]) -> None:
        user, _ = self.server.sessions.user(self._token())
        if user is None:
            self._json({"error": "Sign in to acknowledge"}, HTTPStatus.UNAUTHORIZED)
            return
        try:
            if self.server.acknowledge is None:
                raise AcknowledgeError("Acknowledging is not available on this device")
            self.server.acknowledge(alarm_id, patient_id, user)
        except AcknowledgeError as exc:
            self._json({"error": str(exc)}, HTTPStatus.CONFLICT)
            return
        self._session(extend=True)

    def _headers(
        self, status: HTTPStatus, ctype: str, length: int | None = None, cookie: Optional[str] = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def _json(
        self, body: Dict[str, Any], status: HTTPStatus = HTTPStatus.OK, cookie: Optional[str] = None
    ) -> None:
        data = json.dumps(body).encode()
        self._headers(status, "application/json", len(data), cookie)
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
