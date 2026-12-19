from __future__ import annotations

import pytest

from shizuku_wizard.geometry import (
    NormalizedPoint,
    NormalizedRect,
    PixelPoint,
    PixelSize,
)


def test_pixel_size_parsing_and_shape() -> None:
    assert PixelSize.from_text("1280x720").as_tuple() == (1280, 720)
    assert PixelSize.from_text("2400×1080").as_tuple() == (2400, 1080)
    assert PixelSize.from_shape((900, 1600, 3)).as_tuple() == (1600, 900)
    assert PixelSize.from_shape((1080, 2400, 3)).as_tuple() == (2400, 1080)
    with pytest.raises(ValueError):
        PixelSize.from_text("not-a-size")
    with pytest.raises(ValueError):
        PixelSize(width=0, height=10)


def test_same_normalized_point_scales_to_different_real_phones() -> None:
    point = NormalizedPoint(0.5, 0.25)
    assert point.to_pixel(PixelSize(1600, 900)) == PixelPoint(800, 225)
    assert point.to_pixel(PixelSize(2400, 1080)) == PixelPoint(1200, 270)
    assert point.to_pixel(PixelSize(1280, 720)) == PixelPoint(640, 180)


def test_points_at_the_edge_clamp_to_the_last_pixel() -> None:
    point = NormalizedPoint(1.0, 1.0)
    assert point.to_pixel(PixelSize(1600, 900)) == PixelPoint(1599, 899)
    assert point.to_pixel(PixelSize(1, 1)) == PixelPoint(0, 0)


def test_rect_stays_in_proportion_and_returns_maa_roi_order() -> None:
    rect = NormalizedRect(0.1, 0.2, 0.3, 0.4)
    assert rect.to_pipeline_roi(PixelSize(1600, 900)) == [160, 180, 480, 360]
    assert rect.to_pipeline_roi(PixelSize(2400, 1080)) == [240, 216, 720, 432]
    assert rect.to_pipeline_roi(PixelSize(1280, 720)) == [128, 144, 384, 288]


def test_full_screen_rect_becomes_exact_frame_size() -> None:
    rect = NormalizedRect(0.0, 0.0, 1.0, 1.0)
    assert rect.to_pipeline_roi(PixelSize(1920, 1080)) == [0, 0, 1920, 1080]
    # A non-1600x900 phone-like aspect ratio is just as valid.
    assert rect.to_pipeline_roi(PixelSize(2390, 1080)) == [0, 0, 2390, 1080]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"x": -0.01, "y": 0.0, "w": 0.5, "h": 0.5},
        {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.5},
        {"x": 0.6, "y": 0.0, "w": 0.5, "h": 0.5},
        {"x": 0.0, "y": 0.8, "w": 0.5, "h": 0.3},
        {"x": float("nan"), "y": 0.0, "w": 0.5, "h": 0.5},
    ],
)
def test_invalid_normalized_rects_are_rejected(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        NormalizedRect(**kwargs)


def test_invalid_points_are_rejected() -> None:
    with pytest.raises(ValueError):
        NormalizedPoint(1.01, 0.5)
    with pytest.raises(ValueError):
        NormalizedPoint(0.5, float("inf"))
