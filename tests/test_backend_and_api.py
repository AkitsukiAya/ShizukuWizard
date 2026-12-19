"""Tests for decoupled AppBackend service layer and localhost-only JSON/SSE API."""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from uuid import uuid4

import pytest

from shizuku_wizard.backend import AppBackend, RunEvent, RunRequest, SavedDevice
from shizuku_wizard.display_guard import DisplaySessionGuard
from shizuku_wizard.paths import Paths
from shizuku_wizard.web_api import LocalApiServer


def _scratch_layout() -> Paths:
    root = Paths.discover().work / "test-runs" / f"backend-{uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return Paths(root=root)


class NoopGuard(DisplaySessionGuard):
    def activate_for_device(
        self, *, connection: str, address: str | None, fallback_timeout_ms: int | None = None
    ):
        return True, "ok"

    def restore_all(self):
        return True, ""


def test_app_backend_manages_devices_and_emits_structured_events() -> None:
    layout = _scratch_layout()
    received: list[RunEvent] = []
    finished_evt = threading.Event()

    class FakeProc:
        def __init__(self) -> None:
            self.stdout = iter(
                [
                    b"[14:00:01] reading-progress {'taps': 20, 'kind': 'story'}\n",
                    b"[14:00:05] event-confirmed {'event_title': 'TestEvent', 'completed_events': 1, 'goal_mode': 'all'}\n",
                ]
            )
            self._done = False

        def poll(self) -> int | None:
            return 0 if self._done else None

        def wait(self) -> int:
            self._done = True
            return 0

    backend = AppBackend(
        layout,
        display_guard=NoopGuard(layout),
        popen_fn=lambda *_a, **_kw: FakeProc(),  # type: ignore[arg-type,return-value]
    )
    dup = backend.register_device(
        SavedDevice(name="PhoneA", device_id="id-a", connection="auto", dim_screen_on_read=True)
    )
    assert dup is None
    assert backend.register_device(SavedDevice(name="Dup", device_id="id-a", connection="auto")) is not None

    updated = backend.update_device("PhoneA", sleep_on_complete=True)
    assert updated is not None and updated.sleep_on_complete is True and updated.dim_screen_on_read is True

    def on_event(ev: RunEvent) -> None:
        received.append(ev)
        if ev.kind == "finished":
            finished_evt.set()

    unsub = backend.subscribe(on_event)
    try:
        ok, _msg = backend.start_run(RunRequest(mode="all"))
        assert ok is True
        assert finished_evt.wait(timeout=5.0)
    finally:
        unsub()

    assert any(ev.kind == "log" and "reading-progress" in ev.message for ev in received)
    assert any(ev.kind == "summary" and "TestEvent" in ev.message for ev in received)
    assert any(ev.kind == "finished" and ev.data.get("exit_code") == 0 for ev in received)
    snap = backend.get_state_snapshot()
    assert snap["active_device"]["name"] == "PhoneA"
    assert snap["task"]["running"] is False
    assert snap["task"]["last_exit_code"] == 0


def test_local_api_rejects_non_localhost_and_serves_state_and_updates() -> None:
    layout = _scratch_layout()
    backend = AppBackend(layout, display_guard=NoopGuard(layout))
    backend.register_device(SavedDevice(name="Tab1", device_id="tab-1", connection="auto"))

    with pytest.raises(ValueError, match="localhost"):
        LocalApiServer(backend, host="0.0.0.0", port=0)

    server = LocalApiServer(backend, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # GET /api/state
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        assert body["ok"] is True
        assert body["state"]["active_device"]["name"] == "Tab1"
        assert body["state"]["active_device"]["dim_screen_on_read"] is False

        # POST /api/devices/update
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/devices/update",
            data=json.dumps({"name": "Tab1", "dim_screen_on_read": True, "sleep_on_complete": True}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            updated = json.loads(resp.read().decode("utf-8"))
        assert updated["ok"] is True
        assert updated["device"]["dim_screen_on_read"] is True
        assert updated["device"]["sleep_on_complete"] is True
    finally:
        server.shutdown()
        server.server_close()
        time.sleep(0.05)
