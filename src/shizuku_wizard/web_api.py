"""Localhost-only JSON/SSE HTTP bridge exposing :class:`AppBackend` for GUI frontends.

Built purely on Python's standard library (``http.server``) with zero external
dependencies.  Always binds strictly to ``127.0.0.1`` so it is never exposed to
the LAN.  Future Material You frontends (e.g. ``pywebview`` or a local Web UI)
can consume this API directly without touching any automation internals.
"""

from __future__ import annotations

import json
import queue
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from .backend import AppBackend, RunEvent, RunRequest


class LocalApiServer(ThreadingHTTPServer):
    """Threading HTTP server carrying a reference to :class:`AppBackend`."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, backend: AppBackend, host: str = "127.0.0.1", port: int = 0) -> None:
        if host not in {"127.0.0.1", "localhost"}:
            raise ValueError("LocalApiServer must bind only to localhost (127.0.0.1)")
        self.backend = backend
        super().__init__((host, port), _ApiRequestHandler)


class _ApiRequestHandler(BaseHTTPRequestHandler):
    server: LocalApiServer  # type: ignore[assignment]

    def log_message(self, _format: str, *_args: object) -> None:
        # Keep console clean; callers inspect structured events instead.
        return

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = int(self.headers.get("Content-Length") or "0")
        if raw_len <= 0:
            return {}
        raw = self.rfile.read(min(raw_len, 1_048_576))
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        backend = self.server.backend

        if path == "/api/state":
            self._send_json({"ok": True, "state": backend.get_state_snapshot()})
            return
        if path == "/api/logs":
            self._send_json({"ok": True, "logs": backend.get_recent_logs(300)})
            return
        if path == "/api/devices/adb":
            self._send_json(
                {
                    "ok": True,
                    "wireless": backend.discover_wireless(),
                    "adb": backend.list_connected_adb_devices(),
                }
            )
            return
        if path == "/api/events":
            self._stream_sse(backend)
            return
        self._send_json({"ok": False, "error": "not_found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        data = self._read_json_body()
        backend = self.server.backend

        if path == "/api/devices/select":
            name = str(data.get("name") or "").strip()
            ok, msg = backend.select_device(name)
            self._send_json({"ok": ok, "message": msg, "state": backend.get_state_snapshot()})
            return

        if path == "/api/devices/update":
            name = str(data.get("name") or "").strip()
            dim = data.get("dim_screen_on_read")
            sleep_done = data.get("sleep_on_complete")
            address = data.get("address")
            updated = backend.update_device(
                name,
                dim_screen_on_read=bool(dim) if dim is not None else None,
                sleep_on_complete=bool(sleep_done) if sleep_done is not None else None,
                address=str(address).strip() if address is not None else None,
            )
            if updated is None:
                self._send_json({"ok": False, "error": "device_not_found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True, "device": updated.to_dict(), "state": backend.get_state_snapshot()})
            return

        if path == "/api/devices/remove":
            name = str(data.get("name") or "").strip()
            ok = backend.remove_device(name)
            self._send_json({"ok": ok, "state": backend.get_state_snapshot()})
            return

        if path == "/api/bark/config":
            enabled = bool(data.get("enabled", False))
            key = str(data.get("bark_key") or "").strip()
            backend.set_bark_config(enabled=enabled, bark_key=key)
            self._send_json({"ok": True, "state": backend.get_state_snapshot()})
            return

        if path == "/api/bark/test":
            ok, detail = backend.send_test_bark()
            self._send_json({"ok": ok, "detail": detail})
            return

        if path == "/api/run/start":
            mode = str(data.get("mode") or "chapters").strip()
            if mode not in {"all", "events", "chapters"}:
                self._send_json({"ok": False, "error": "invalid_mode"}, HTTPStatus.BAD_REQUEST)
                return
            raw_count = data.get("count")
            count = int(raw_count) if isinstance(raw_count, int) and raw_count > 0 else None
            if mode != "all" and count is None:
                self._send_json({"ok": False, "error": "count_required"}, HTTPStatus.BAD_REQUEST)
                return
            raw_batt = data.get("min_battery_percent", 15)
            min_batt = int(raw_batt) if isinstance(raw_batt, int) and raw_batt >= 0 else 15
            req = RunRequest(
                mode=mode,
                count=count,
                address=str(data["address"]).strip() if data.get("address") else None,
                min_battery_percent=min_batt,
            )
            ok, msg = backend.start_run(req)
            self._send_json({"ok": ok, "message": msg, "state": backend.get_state_snapshot()})
            return

        if path == "/api/run/stop":
            ok, msg = backend.request_stop()
            self._send_json({"ok": ok, "message": msg})
            return

        self._send_json({"ok": False, "error": "not_found"}, HTTPStatus.NOT_FOUND)

    def _stream_sse(self, backend: AppBackend) -> None:
        self.send_response(int(HTTPStatus.OK))
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        ev_queue: queue.Queue[RunEvent] = queue.Queue(maxsize=256)

        def _on_event(ev: RunEvent) -> None:
            try:
                ev_queue.put_nowait(ev)
            except queue.Full:
                pass

        unsub = backend.subscribe(_on_event)
        try:
            init_payload = json.dumps(backend.get_state_snapshot(), ensure_ascii=False)
            self.wfile.write(f"event: snapshot\ndata: {init_payload}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    ev = ev_queue.get(timeout=15.0)
                    payload = json.dumps(
                        {
                            "kind": ev.kind,
                            "timestamp": ev.timestamp,
                            "message": ev.message,
                            "data": ev.data,
                        },
                        ensure_ascii=False,
                    )
                    self.wfile.write(f"event: {ev.kind}\ndata: {payload}\n\n".encode())
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        finally:
            unsub()


def serve_local_api(backend: AppBackend, *, host: str = "127.0.0.1", port: int = 18765) -> int:
    """Start the blocking localhost JSON/SSE server until interrupted."""
    server = LocalApiServer(backend, host=host, port=port)
    actual_port = server.server_address[1]
    print(
        f"ShizukuWizard 本地后端 API 已启动：http://{host}:{actual_port}/api/state（按 Ctrl+C 停止）",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        backend.shutdown()
    return 0
