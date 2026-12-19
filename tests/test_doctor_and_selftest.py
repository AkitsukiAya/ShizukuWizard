from __future__ import annotations

import pytest

from shizuku_wizard.doctor import doctor
from shizuku_wizard.geometry import PixelSize
from shizuku_wizard.model_info import check_ocr_model
from shizuku_wizard.paths import Paths
from shizuku_wizard.selftest import REQUIRED_TEXTS, find_japanese_font, render_synthetic_screen, run_selftest


def test_doctor_reports_a_healthy_computer_environment() -> None:
    report = doctor(Paths.discover())
    assert report.ok, "\n".join(f"{c.name}: {c.detail}" for c in report.checks if c.status == "fail")
    names = {check.name for check in report.checks}
    assert {"Python", "MaaFramework", "numpy", "pillow", "ADB", "OCR 模型"} <= names


def test_synthetic_image_is_drawn_at_requested_non_standard_size(work_tmp) -> None:
    font = find_japanese_font()
    image = render_synthetic_screen(PixelSize(1920, 1080), font)
    assert image.size == (1920, 1080)
    out = work_tmp / "synthetic.png"
    image.save(out)
    assert out.is_file() and out.stat().st_size > 0
    assert REQUIRED_TEXTS == ("未読", "第1話", "ボイスなし")


@pytest.mark.integration
def test_real_maa_ocr_selftest_passes_at_two_different_sizes() -> None:
    layout = Paths.discover()
    if check_ocr_model(layout):
        pytest.skip("OCR models are not downloaded in this checkout")
    results = run_selftest(layout)
    assert [item.size.as_tuple() for item in results] == [(1280, 720), (1600, 900)]
    for item in results:
        assert item.passed, item.error
        recognized = "".join("".join(item.recognized).split())
        for expected in REQUIRED_TEXTS:
            assert expected in recognized
        assert item.screenshot is not None and item.screenshot.is_file()
