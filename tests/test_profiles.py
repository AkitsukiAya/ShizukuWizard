from __future__ import annotations

import json

import pytest

from shizuku_wizard.geometry import NormalizedPoint, NormalizedRect, PixelSize
from shizuku_wizard.paths import Paths
from shizuku_wizard.profiles import (
    PROFILE_SCHEMA_VERSION,
    Profile,
    ProfileError,
    list_profile_slugs,
    load_profile,
    profile_file,
    save_profile,
    validate_slug,
)


def _layout(work_tmp) -> Paths:
    return Paths(root=work_tmp)


def test_roundtrip_with_non_1600x900_capture_size(work_tmp) -> None:
    layout = _layout(work_tmp)
    profile = Profile(
        slug="my-phone",
        alias="我的手机",
        capture_size=PixelSize(width=2400, height=1080),
        anchors={"dialogue_tap": NormalizedPoint(0.5, 0.62)},
        rois={"story_guard": NormalizedRect(0.8, 0.02, 0.18, 0.1)},
        ocr_thresholds={"no_voice": 0.7},
        keep_awake=True,
    )
    path = save_profile(layout, profile)
    assert path == layout.profiles / "my-phone" / "profile.json"
    assert not list(path.parent.glob("*.tmp.*"))

    loaded = load_profile(layout, "my-phone")
    assert loaded.capture_size == PixelSize(2400, 1080)
    assert loaded.anchors["dialogue_tap"] == NormalizedPoint(0.5, 0.62)
    assert loaded.rois["story_guard"] == NormalizedRect(0.8, 0.02, 0.18, 0.1)
    assert loaded.ocr_thresholds == {"no_voice": 0.7}
    assert loaded.keep_awake is True
    assert loaded.updated_at is not None
    assert list_profile_slugs(layout) == ["my-phone"]


def test_uncalibrated_profile_has_no_capture_size(work_tmp) -> None:
    layout = _layout(work_tmp)
    save_profile(layout, Profile(slug="fresh", alias="新手机"))
    loaded = load_profile(layout, "fresh")
    assert loaded.capture_size is None
    assert loaded.updated_at is not None


@pytest.mark.parametrize(
    "slug",
    ["", "../evil", "..", "has space", "UPPER", "a/b", "x" * 33],
)
def test_unsafe_or_invalid_slugs_are_rejected(slug: str) -> None:
    with pytest.raises(ProfileError):
        validate_slug(slug)


def test_profile_file_cannot_escape_profiles_directory(work_tmp) -> None:
    layout = _layout(work_tmp)
    with pytest.raises(ProfileError):
        profile_file(layout, "../../outside")


def test_json_roundtrip_has_expected_schema_version(work_tmp) -> None:
    layout = _layout(work_tmp)
    path = save_profile(layout, Profile(slug="abc", alias="ABC"))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == PROFILE_SCHEMA_VERSION
    assert data["capture_size"] is None
    assert data["anchors"] == {}


def test_malformed_json_raises_a_clear_profile_error(work_tmp) -> None:
    layout = _layout(work_tmp)
    path = layout.profiles / "broken" / "profile.json"
    path.parent.mkdir(parents=True)
    path.write_text("{this is not json", encoding="utf-8")
    with pytest.raises(ProfileError, match="JSON"):
        load_profile(layout, "broken")


def test_wrong_schema_version_is_rejected() -> None:
    with pytest.raises(ProfileError):
        Profile.from_dict({"schema_version": 999, "slug": "abc", "alias": "ABC"})


def test_invalid_capture_size_is_rejected() -> None:
    with pytest.raises(ProfileError):
        Profile.from_dict(
            {
                "schema_version": 1,
                "slug": "abc",
                "alias": "ABC",
                "capture_size": {"width": 0, "height": 100},
            }
        )
