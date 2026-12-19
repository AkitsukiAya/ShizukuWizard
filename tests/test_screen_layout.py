"""Multi-resolution tests for adaptive layout, OCR anchors, and pixel heuristics."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from shizuku_wizard.ocr_runtime import OcrLine
from shizuku_wizard.screen_layout import (
    back_button_pos,
    continuous_checkbox_region,
    filter_button_pos,
    home_story_pos,
    is_supported_landscape,
    main_event_story_pos,
    pause_menu_skip_pos,
    skip_confirm_button_pos,
    story_menu_button_pos,
    ui_scale,
)
from shizuku_wizard.story_runner import (
    Observation,
    StoryAutomation,
    checkbox_ticked,
    classify_reading_frame,
)


def _draw_corner_circle(
    image: Image.Image,
    *,
    cx: int,
    cy: int,
    radius: int,
    dark_style: str,
) -> None:
    draw = ImageDraw.Draw(image)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(250, 250, 250))
    if dark_style == "dots":
        # Three small dark dots -> story ellipsis (~7% dark ratio inside box)
        dot_r = max(3, int(round(radius * 0.14)))
        for dx in (-int(radius * 0.45), 0, int(radius * 0.45)):
            draw.ellipse((cx + dx - dot_r, cy - dot_r, cx + dx + dot_r, cy + dot_r), fill=(30, 30, 30))
    elif dark_style == "bars":
        # Three thick dark horizontal bars -> menu hamburger (>18% dark ratio)
        half_w = int(round(radius * 0.55))
        bar_h = max(3, int(round(radius * 0.16)))
        for dy in (-int(radius * 0.4), 0, int(radius * 0.4)):
            draw.rectangle((cx - half_w, cy + dy - bar_h, cx + half_w, cy + dy + bar_h), fill=(30, 30, 30))
    elif dark_style == "arrow":
        half_w = int(round(radius * 0.45))
        draw.rectangle((cx - half_w, cy - 4, cx + half_w, cy + 4), fill=(30, 30, 30))


def test_supported_landscape_accepts_phones_and_tablets_but_rejects_portrait() -> None:
    assert is_supported_landscape((2388, 1080)) is True
    assert is_supported_landscape((1920, 1080)) is True
    assert is_supported_landscape((2560, 1600)) is True
    assert is_supported_landscape((1280, 720)) is True
    assert is_supported_landscape((1080, 2388)) is False
    assert is_supported_landscape((100, 100)) is False


def test_classify_reading_frame_works_on_1920x1080_and_2560x1600_tablets() -> None:
    for size in ((1920, 1080), (2560, 1600), (1280, 720)):
        width, height = size
        scale = ui_scale(size)
        cx = width - int(round(120 * scale))
        cy = int(round(65 * scale))
        radius = max(14, int(round(28 * scale)))

        story_img = Image.new("RGB", size, (40, 60, 90))
        _draw_corner_circle(story_img, cx=cx, cy=cy, radius=radius, dark_style="dots")
        assert classify_reading_frame(story_img) == "story", size

        menu_img = Image.new("RGB", size, (40, 60, 90))
        _draw_corner_circle(menu_img, cx=cx, cy=cy, radius=radius, dark_style="bars")
        assert classify_reading_frame(menu_img) == "other_button", size

        narration_img = Image.new("RGB", size, "black")
        ImageDraw.Draw(narration_img).rectangle(
            (int(width * 0.03), int(height * 0.24), int(width * 0.90), int(height * 0.65)),
            fill=(120, 90, 60),
        )
        assert classify_reading_frame(narration_img) == "narration", size

        loading_img = Image.new("RGB", size, "black")
        assert classify_reading_frame(loading_img) == "loading", size


def test_corner_buttons_auto_locate_on_tablet_resolution() -> None:
    size = (2560, 1600)
    scale = ui_scale(size)
    img = Image.new("RGB", size, (30, 50, 80))
    left_cx, left_cy = int(round(110 * scale)), int(round(62 * scale))
    right_cx, right_cy = size[0] - int(round(115 * scale)), int(round(62 * scale))
    radius = int(round(28 * scale))
    _draw_corner_circle(img, cx=left_cx, cy=left_cy, radius=radius, dark_style="arrow")
    _draw_corner_circle(img, cx=right_cx, cy=right_cy, radius=radius, dark_style="bars")

    bx, by = back_button_pos(img)
    assert abs(bx - left_cx) <= int(20 * scale)
    assert abs(by - left_cy) <= int(20 * scale)

    mx, my = story_menu_button_pos(img)
    assert abs(mx - right_cx) <= int(20 * scale)
    assert abs(my - right_cy) <= int(20 * scale)

    fx, fy = filter_button_pos(img)
    assert fx < mx
    assert abs(fy - my) <= int(15 * scale)


def test_checkbox_uses_ocr_anchor_on_any_resolution() -> None:
    size = (2560, 1600)
    scale = ui_scale(size)
    label = OcrLine("次のストーリーを連続で読む。", 0.99, 1080, 1020, 560, int(48 * scale))
    (cx, cy), _box = continuous_checkbox_region(size, [label])
    assert cx < label.x
    assert cy == label.cy

    blank = Image.new("RGB", size, "white")
    assert checkbox_ticked(blank, [label]) is False

    ticked = Image.new("RGB", size, "white")
    half = int(round(22 * scale))
    ImageDraw.Draw(ticked).rectangle((cx - half, cy - half, cx + half, cy + half), fill=(240, 90, 150))
    assert checkbox_ticked(ticked, [label]) is True


def test_ocr_first_button_helpers_prefer_detected_text() -> None:
    size = (1920, 1080)
    assert home_story_pos(size, [OcrLine("ストーリー", 0.99, 1200, 940, 150, 44)]) == (1275, 962)
    assert main_event_story_pos(size, [OcrLine("メイン／イベント", 0.99, 420, 340, 260, 50)]) == (550, 365)
    # Must ignore RECOMMEND cards on the right even if OCR reads '/' as 'ノ' on the left.
    assert main_event_story_pos(
        (2388, 1080),
        [
            OcrLine("メインノイベント", 0.95, 450, 250, 314, 50),
            OcrLine("メインストーリ", 0.99, 1840, 485, 174, 36),
        ],
    ) == (607, 275)
    assert pause_menu_skip_pos(size, [OcrLine("スキップ", 0.99, 1620, 430, 140, 40)]) == (1690, 450)
    assert skip_confirm_button_pos(
        size,
        [
            OcrLine("ストーリーをスキップしますか？", 0.99, 720, 460, 480, 36),
            OcrLine("スキップ", 0.99, 1060, 610, 140, 44),
        ],
    ) == (1130, 632)


def test_red_badge_detection_scales_on_1920x1080() -> None:
    size = (1920, 1080)
    img = Image.new("RGB", size, "white")
    ch_line = OcrLine("第5話", 0.99, 980, 320, 110, 36)
    # Place red exclamation pixels at the scaled offset to the right of 第5話
    ImageDraw.Draw(img).rectangle((1700, 260, 1745, 315), fill=(245, 70, 110))
    obs = Observation(image=img, lines=[ch_line], path=Path("badge-1080.png"))
    badges = object.__new__(StoryAutomation)._red_badge_chapters(obs)
    assert 5 in badges


def test_red_badge_ignores_pink_art_from_previous_chapter_card() -> None:
    size = (2388, 1080)
    img = Image.new("RGB", size, "white")
    ch_line = OcrLine("第1話", 0.99, 1266, 899, 97, 46)
    # Pink clothing at the bottom of the card *above* (dy = -85..-60) must NOT trigger unread
    ImageDraw.Draw(img).rectangle((1266 + 693, 899 - 85, 1266 + 724, 899 - 60), fill=(247, 95, 138))
    obs = Observation(image=img, lines=[ch_line], path=Path("pink-bleed.png"))
    assert object.__new__(StoryAutomation)._red_badge_chapters(obs) == {}
