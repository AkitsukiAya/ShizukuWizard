from __future__ import annotations

import pytest

from shizuku_wizard.paths import Paths
from shizuku_wizard.session_lease import (
    LeaseError,
    SessionLease,
    lease_file,
    load_lease,
    save_lease,
)


def test_roundtrip_and_needs_restore(work_tmp) -> None:
    layout = Paths(root=work_tmp)
    assert load_lease(layout) is None

    lease = SessionLease(
        profile_slug="my-phone",
        original={"screen_off_timeout": "60000"},
        applied={"screen_off_timeout": "86400000"},
    )
    path = save_lease(layout, lease)
    assert path == lease_file(layout)
    assert not list(path.parent.glob("*.tmp.*"))

    loaded = load_lease(layout)
    assert loaded is not None
    assert loaded.original == {"screen_off_timeout": "60000"}
    assert loaded.applied == {"screen_off_timeout": "86400000"}
    assert loaded.needs_restore is True


def test_no_change_or_restored_lease_needs_no_action() -> None:
    assert SessionLease(profile_slug="a").needs_restore is False
    restored = SessionLease(
        profile_slug="a",
        original={"x": "1"},
        applied={"x": "2"},
        restored_at="2026-12-17T00:00:00Z",
    )
    assert restored.needs_restore is False


def test_corrupt_lease_raises_clear_error(work_tmp) -> None:
    layout = Paths(root=work_tmp)
    lease_file(layout).parent.mkdir(parents=True)
    lease_file(layout).write_text("not json", encoding="utf-8")
    with pytest.raises(LeaseError):
        load_lease(layout)


def test_lease_validates_its_types() -> None:
    with pytest.raises(LeaseError):
        SessionLease(profile_slug="a", original={"x": 1})  # type: ignore[dict-item]
    with pytest.raises(LeaseError):
        SessionLease(profile_slug="")
