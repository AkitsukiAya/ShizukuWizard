from __future__ import annotations

from shizuku_wizard.adb import describe_state, parse_adb_devices

_SAMPLE = """\
* daemon not running; starting now at tcp:5037
* daemon started successfully
List of devices attached
ABC123\tdevice product:phone model:Test_Phone device:dev transport_id:1
EFG456\tunauthorized transport_id:2
OFFLINE7\toffline

"""


def test_parse_adb_devices_keeps_only_device_rows() -> None:
    devices = parse_adb_devices(_SAMPLE)
    assert [(d.serial, d.state) for d in devices] == [
        ("ABC123", "device"),
        ("EFG456", "unauthorized"),
        ("OFFLINE7", "offline"),
    ]
    assert devices[0].authorized is True
    assert devices[0].model == "Test_Phone"
    assert devices[0].product == "phone"
    assert devices[0].transport_id == "1"
    assert devices[1].authorized is False
    assert devices[1].model is None


def test_empty_output_means_no_devices() -> None:
    assert parse_adb_devices("List of devices attached\n\n") == []
    assert parse_adb_devices("") == []


def test_plain_language_states() -> None:
    assert "已授权" in describe_state("device")
    assert "允许 USB 调试" in describe_state("unauthorized")
    assert "离线" in describe_state("offline")
    assert "unknown-state" in describe_state("unknown-state")
