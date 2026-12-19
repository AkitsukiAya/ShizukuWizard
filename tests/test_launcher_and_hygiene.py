"""Tests for device registry, run command builder, log summarizer, and repo hygiene."""

from __future__ import annotations

import subprocess
from pathlib import Path
from uuid import uuid4

from shizuku_wizard.backend import (
    DeviceRegistry,
    SavedDevice,
    build_run_command,
    summarize_log_line,
)
from shizuku_wizard.paths import Paths


def _scratch_work() -> Path:
    d = Paths.discover().work / "test-runs" / f"backend-{uuid4().hex}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_device_registry_round_trip_switch_and_remove() -> None:
    work = _scratch_work()
    reg = DeviceRegistry.load(work)
    assert reg.devices == []
    assert reg.active_device() is None

    reg.upsert(SavedDevice(name="iQOO-Z8", device_id="id-1", connection="auto", address=None))
    reg.upsert(SavedDevice(name="平板", device_id="id-2", connection="wireless", address="192.168.1.50:5555"))
    reg.save(work)

    reloaded = DeviceRegistry.load(work)
    assert len(reloaded.devices) == 2
    assert reloaded.active == "平板"
    assert reloaded.active_device() == SavedDevice(
        name="平板", device_id="id-2", connection="wireless", address="192.168.1.50:5555"
    )
    # Duplicate device_id is rejected and returns existing record.
    dup = reloaded.register(SavedDevice(name="重复名", device_id="id-1", connection="auto"))
    assert dup is not None and dup.name == "iQOO-Z8"
    assert len(reloaded.devices) == 2

    assert reloaded.remove("平板") is True
    assert reloaded.active == "iQOO-Z8"
    reloaded.save(work)
    assert len(DeviceRegistry.load(work).devices) == 1


def test_build_run_command_generates_expected_args() -> None:
    stop = Path("work/stop.req")
    cmd_ch = build_run_command("py.exe", mode="chapters", count=2, address="10.0.0.2:5555", stop_file=stop)
    assert cmd_ch == [
        "py.exe",
        "-X",
        "utf8",
        "-u",
        "-m",
        "shizuku_wizard",
        "run",
        "--mode",
        "chapters",
        "--count",
        "2",
        "--address",
        "10.0.0.2:5555",
        "--stop-file",
        str(stop),
    ]
    cmd_all = build_run_command("py.exe", mode="all", count=None, address=None, stop_file=stop)
    assert "--count" not in cmd_all
    assert "--address" not in cmd_all

    cmd_frozen = build_run_command(
        "ShizukuWizard.exe",
        mode="events",
        count=2,
        address="10.0.0.2:5555",
        stop_file=stop,
        frozen=True,
    )
    assert cmd_frozen[:5] == ["ShizukuWizard.exe", "--cli", "run", "--mode", "events"]
    assert "-m" not in cmd_frozen


def test_repo_hygiene_script_passes_on_project_root() -> None:
    import sys

    root = Paths.discover().root
    script = root / "scripts" / "check_repo_hygiene.py"
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(script)],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_summarize_log_line_separates_verbose_logs_from_user_prompts() -> None:
    assert summarize_log_line("[13:16:20] reading-progress {'taps': 140, 'kind': 'story'}") is None
    assert summarize_log_line("[13:16:21] navigate-state {'kind': 'story_menu'}") is None

    ch_msg = summarize_log_line(
        "[13:17:33] chapter-confirmed {'chapter': 19, 'completed_events': 0, 'completed_chapters': 1}"
    )
    assert ch_msg is not None and "第 19 话" in ch_msg
    assert summarize_log_line("[已安全停止] 网络超时") == "[已安全停止] 网络超时"
    assert summarize_log_line("检测到当前已在「活动选择列表」，无需返回游戏主页，直接中途开始。")


def test_device_occupancy_lock_and_serial_based_online_scan(monkeypatch) -> None:
    from shizuku_wizard.backend import AppBackend, DeviceOccupancyStore, ProbedDevice

    work = _scratch_work()
    # Pretend PID 11111 and 22222 are alive, while PID 99999 is dead
    monkeypatch.setattr("shizuku_wizard.backend._pid_is_alive", lambda pid: pid in {11111, 22222})

    store_a = DeviceOccupancyStore(work, current_pid=11111)
    store_b = DeviceOccupancyStore(work, current_pid=22222)
    assert store_a.acquire("SN-A", "PhoneA") is True
    assert store_a.is_occupied_by_other("SN-A") is False
    assert store_b.is_occupied_by_other("SN-A") is True
    assert store_b.acquire("SN-A", "PhoneA") is False

    # Stale dead-PID lock is auto-cleaned
    store_dead = DeviceOccupancyStore(work, current_pid=99999)
    assert store_dead.acquire("SN-STALE", "OldPhone") is True
    assert store_b.is_occupied_by_other("SN-STALE") is False
    assert store_b.acquire("SN-STALE", "OldPhone") is True

    # Release by owner A frees SN-A for B
    store_a.release("SN-A")
    assert store_b.is_occupied_by_other("SN-A") is False

    # Now test AppBackend.scan_online_devices() matching strictly by device_id (serial)
    layout = Paths(root=work)
    reg = DeviceRegistry(
        active="PhoneA",
        devices=[
            SavedDevice(name="PhoneA", device_id="SN-A", connection="auto"),
            SavedDevice(name="PhoneB", device_id="SN-B", connection="wireless", address="10.0.0.2:5555"),
            SavedDevice(name="PhoneOffline", device_id="SN-OFF", connection="wireless", address="10.0.0.3:5555"),
        ],
    )
    reg.save(layout.work)

    # Instance 1 occupies SN-A
    DeviceOccupancyStore(layout.work, current_pid=11111).acquire("SN-A", "PhoneA")

    probes = {
        "usb-a": ProbedDevice(device_id="SN-A", default_name="PhoneA", address="usb-a"),
        "10.0.0.2:5555": ProbedDevice(device_id="SN-B", default_name="PhoneB", address="10.0.0.2:5555"),
        "10.0.0.9:5555": ProbedDevice(device_id="SN-NEW", default_name="NewPhone", address="10.0.0.9:5555"),
    }

    def fake_probe(_layout: Paths, serial: str) -> ProbedDevice:
        if serial not in probes:
            raise RuntimeError("offline")
        return probes[serial]

    backend_b = AppBackend(
        layout,
        probe_fn=fake_probe,
        discover_wireless_fn=lambda _l: ["10.0.0.9:5555"],
    )
    backend_b.occupancy = DeviceOccupancyStore(layout.work, current_pid=22222)
    monkeypatch.setattr(
        backend_b,
        "list_connected_adb_devices",
        lambda: [{"serial": "usb-a", "state": "device", "model": "PhoneA"}],
    )

    scan = backend_b.scan_online_devices()
    assert scan.total_online_count == 3
    assert [d.device_id for d in scan.available_registered] == ["SN-B"]
    assert [d.device_id for d in scan.occupied_registered] == ["SN-A"]
    assert scan.unregistered_online == [("10.0.0.9:5555", "SN-NEW")]

    # Selecting an occupied device must be rejected
    ok_sel, _msg = backend_b.select_device("PhoneA")
    assert ok_sel is False
