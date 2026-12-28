"""Resolution-independent layout, OCR-anchor, and corner-button helpers.

All coordinates and pixel thresholds are derived from the live screenshot
dimensions ``(width, height)`` using ``scale = height / 1080.0`` (matching
Unity's height-based canvas scaling) plus OCR text anchors and top-corner
white-circle detection.  Zero game image templates are used.
"""

from __future__ import annotations

from PIL import Image

from .ocr_runtime import OcrLine, compact, find_line

BASE_HEIGHT = 1080.0
MIN_LANDSCAPE_WIDTH = 800
MIN_LANDSCAPE_HEIGHT = 450


def is_supported_landscape(size: tuple[int, int]) -> bool:
    """Return True for any reasonable landscape screen (phones, foldables, tablets)."""
    width, height = size
    return width > height and width >= MIN_LANDSCAPE_WIDTH and height >= MIN_LANDSCAPE_HEIGHT


def ui_scale(size: tuple[int, int]) -> float:
    """Height-based UI scale factor relative to the 1080p reference height."""
    return size[1] / BASE_HEIGHT


def safe_story_tap(size: tuple[int, int]) -> tuple[int, int]:
    """Safe dialogue-advance tap point on the mid-horizontal band, offset left of centre.

    At ``y = 0.500`` it hits centred grey transition banners (e.g. ``2週間後``)
    and letterboxed narration frames, while ``x = 0.380`` stays well clear of
    the centred reward crystal icon (``x ≈ 0.46..0.54``) so chapter-end taps
    never trigger the item tooltip bubble.
    """
    width, height = size
    return (int(round(width * 0.380)), int(round(height * 0.500)))


def reward_banner_tap(size: tuple[int, int]) -> tuple[int, int]:
    """Blank lower area well below the reward banner to touch-dismiss it cleanly."""
    width, height = size
    return (int(round(width * 0.502)), int(round(height * 0.800)))


def list_scroll_down_swipe(size: tuple[int, int]) -> tuple[int, int, int, int, int]:
    """Swipe up on the right chapter list to reveal lower-numbered rows."""
    width, height = size
    x = int(round(width * 0.712))
    return (x, int(round(height * 0.704)), x, int(round(height * 0.389)), 900)


def list_scroll_up_swipe(size: tuple[int, int]) -> tuple[int, int, int, int, int]:
    """Swipe down on the right chapter list to reveal higher-numbered rows."""
    width, height = size
    x = int(round(width * 0.712))
    return (x, int(round(height * 0.389)), x, int(round(height * 0.704)), 900)


def list_nudge_swipe(size: tuple[int, int], *, pull_down: bool) -> tuple[int, int, int, int, int]:
    """Small ~17% height nudge to bring a clipped top/bottom row into full view."""
    width, height = size
    x = int(round(width * 0.712))
    y_top = int(round(height * 0.426))
    y_bottom = int(round(height * 0.593))
    return (x, y_top, x, y_bottom, 650) if pull_down else (x, y_bottom, x, y_top, 650)


def _flattened_pixels(image: Image.Image) -> list[int] | list[tuple[int, int, int]]:
    getter = getattr(image, "get_flattened_data", None)
    if getter is not None:
        return list(getter())
    return list(image.getdata())


def find_corner_white_circle(
    gray: Image.Image,
    *,
    corner: str,
) -> tuple[tuple[int, int], float, float] | None:
    """Locate a top-left or top-right circular white UI button on any resolution.

    Returns ``((cx, cy), light_ratio, dark_ratio)`` for the best matching patch
    of side ``box = round(56 * scale)``, or ``None`` if no bright circular patch
    with a dark icon inside is found.
    """
    if not is_supported_landscape(gray.size):
        return None
    width, height = gray.size
    scale = ui_scale(gray.size)
    box = max(24, int(round(56 * scale)))
    half = box // 2

    y_min = max(0, int(round(12 * scale)))
    y_max = min(height - box, int(round(46 * scale)))
    if corner == "top_right":
        x_min = max(0, width - int(round(270 * scale)))
        x_max = min(width - box, width - int(round(16 * scale)))
        ref_x = width - int(round(153 * scale))
        ref_y = int(round(63 * scale))
    elif corner == "top_left":
        x_min = max(0, int(round(16 * scale)))
        x_max = min(width - box, int(round(270 * scale)))
        ref_x = int(round(145 * scale))
        ref_y = int(round(55 * scale))
    else:
        raise ValueError(f"Unsupported corner: {corner}")

    if x_max < x_min or y_max < y_min:
        return None

    # Precompute circular mask offsets inside the box so dark background pixels
    # in the four square corners outside the round button are never counted.
    r_sq = (half - 1) * (half - 1)
    circle_indices = [
        y * box + x
        for y in range(box)
        for x in range(box)
        if (x - half) * (x - half) + (y - half) * (y - half) <= r_sq
    ]
    circle_total = max(1, len(circle_indices))

    # Evaluate the circular interior of a centred box; return (light_ratio, dark_ratio).
    def eval_patch(cx: int, cy: int) -> tuple[float, float]:
        x1 = max(0, min(width - box, cx - half))
        y1 = max(0, min(height - box, cy - half))
        patch = gray.crop((x1, y1, x1 + box, y1 + box))
        vals = _flattened_pixels(patch)
        if len(vals) < box * box:
            return 0.0, 0.0
        light = sum(1 for i in circle_indices if vals[i] > 220) / circle_total
        dark = sum(1 for i in circle_indices if vals[i] < 100) / circle_total
        return light, dark

    # Coarse grid scan over the corner safe-area to find the brightest white
    # circle containing a dark icon (avoids locking onto a half-overlapping ref).
    step = max(4, box // 6)
    best: tuple[float, tuple[int, int], float, float] | None = None
    for y1 in range(y_min, y_max + 1, step):
        cy = y1 + half
        for x1 in range(x_min, x_max + 1, step):
            cx = x1 + half
            light, dark = eval_patch(cx, cy)
            if light < 0.47 or dark < 0.045:
                continue
            dist_penalty = (abs(cx - ref_x) + abs(cy - ref_y)) / (2000.0 * scale)
            score = light - dist_penalty
            if best is None or score > best[0]:
                best = (score, (cx, cy), light, dark)
    if best is None:
        return None

    # Local fine refinement around the coarse peak so the box centres cleanly
    # on the circular white button instead of clipping dark background edges.
    _, (best_cx, best_cy), best_light, best_dark = best
    fine_step = max(2, step // 2)
    fine_best = (best_light, (best_cx, best_cy), best_light, best_dark)
    for dy in range(-step, step + 1, fine_step):
        cy = best_cy + dy
        if cy - half < y_min or cy - half > y_max:
            continue
        for dx in range(-step, step + 1, fine_step):
            cx = best_cx + dx
            if cx - half < x_min or cx - half > x_max:
                continue
            light, dark = eval_patch(cx, cy)
            if light < 0.47 or dark < 0.045:
                continue
            dist_penalty = (abs(cx - ref_x) + abs(cy - ref_y)) / (2000.0 * scale)
            score = light - dist_penalty
            if score > fine_best[0]:
                fine_best = (score, (cx, cy), light, dark)
    _, center, light, dark = fine_best
    return center, light, dark


def back_button_pos(image: Image.Image) -> tuple[int, int]:
    """Locate the top-left back button dynamically, falling back to scaled coords."""
    scale = ui_scale(image.size)
    found = find_corner_white_circle(image.convert("L"), corner="top_left")
    if found is not None:
        return found[0]
    return (int(round(145 * scale)), int(round(55 * scale)))


def story_menu_button_pos(image: Image.Image) -> tuple[int, int]:
    """Locate the top-right three-dot story menu button dynamically."""
    width, _height = image.size
    scale = ui_scale(image.size)
    found = find_corner_white_circle(image.convert("L"), corner="top_right")
    if found is not None:
        return found[0]
    return (int(round(width - 153 * scale)), int(round(63 * scale)))


def filter_button_pos(image: Image.Image, lines: list[OcrLine] | None = None) -> tuple[int, int]:
    """Locate the event-list filter button via OCR anchor ('開催順') or top-right menu button."""
    width, _height = image.size
    scale = ui_scale(image.size)
    if lines:
        # Restrict to the top-right header bar so a scrolled-up left event card's
        # 「開催中」 badge at the top-left edge can never be mistaken for 「開催順」.
        top_right_lines = [
            ln
            for ln in lines
            if ln.cy <= 130 * scale
            and ln.cx >= width * 0.65
            and "開催中" not in compact(ln.text)
        ]
        sort_line = find_line(top_right_lines, "開催順", "降順", "昇順", "開催")
        if sort_line is not None and sort_line.x >= int(round(width * 0.55)):
            return (int(round(sort_line.x - 77 * scale)), sort_line.cy)
    menu_x, menu_y = story_menu_button_pos(image)
    return (int(round(menu_x - 340 * scale)), int(round(menu_y + 2 * scale)))


def home_story_pos(size: tuple[int, int], lines: list[OcrLine]) -> tuple[int, int]:
    """Find 'ストーリー' on the home bottom bar via OCR, with scaled fallback."""
    line = find_line(lines, "ストーリー", "STORY", pick_bottom=True)
    if line is not None and line.cy >= size[1] * 0.70:
        return (line.cx, line.cy)
    width, height = size
    return (int(round(width * 0.666)), int(round(height * 0.898)))


def main_event_story_pos(size: tuple[int, int], lines: list[OcrLine]) -> tuple[int, int]:
    """Find 'メイン／イベント' on the left side of the story menu via OCR.

    Restricts matching to the upper-left quadrant so RECOMMEND cards on the
    right (which can also contain 'メインストーリー') are never tapped.
    """
    width, height = size
    left_top = [line for line in lines if line.cx <= width * 0.60 and line.cy <= height * 0.60]
    line = find_line(
        left_top,
        "メイン／イベント",
        "メイン/イベント",
        "メインノイベント",
        "メインイベント",
        "イベント",
        "メイン",
    )
    if line is not None:
        return (line.cx, line.cy)
    return (int(round(width * 0.293)), int(round(height * 0.370)))


def pause_menu_skip_pos(size: tuple[int, int], lines: list[OcrLine]) -> tuple[int, int]:
    """Find 'スキップ' in the in-story pause menu via OCR, with scaled fallback."""
    exact = [line for line in lines if compact(line.text) == "スキップ"]
    if exact:
        best = max(exact, key=lambda line: line.cx)
        return (best.cx, best.cy)
    width, _height = size
    scale = ui_scale(size)
    return (int(round(width - 283 * scale)), int(round(450 * scale)))


def skip_confirm_button_pos(size: tuple[int, int], lines: list[OcrLine]) -> tuple[int, int]:
    """Find the confirm button in the skip dialog via OCR, with scaled fallback.

    Supports both the standard 2-button dialog (キャンセル / スキップ) and the
    continuous-reading 3-button dialog (キャンセル / 次を読む / 一覧に戻る),
    preferring ``一覧に戻る`` so user-stop always returns to the chapter list
    instead of jumping into the next chapter.
    """
    width, height = size
    scale = ui_scale(size)
    return_list = [
        line
        for line in lines
        if line.cy >= height * 0.50
        and line.cx >= width * 0.45
        and ("一覧に戻る" in compact(line.text) or "ー覧に戻る" in compact(line.text) or "覧に戻る" in compact(line.text))
    ]
    if return_list:
        best = max(return_list, key=lambda line: line.cx)
        return (best.cx, best.cy)

    exact = [
        line
        for line in lines
        if compact(line.text) == "スキップ"
        and line.cy >= height * 0.50
        and width * 0.45 <= line.cx <= width * 0.80
    ]
    if exact:
        best = max(exact, key=lambda line: line.cy)
        return (best.cx, best.cy)

    read_next = [
        line
        for line in lines
        if line.cy >= height * 0.50 and "次を読む" in compact(line.text)
    ]
    if read_next:
        btn = read_next[0]
        return (int(round(btn.cx + 292 * scale)), btn.cy)

    return (int(round(width / 2 + 178 * scale)), int(round(633 * scale)))


def continuous_checkbox_region(
    size: tuple[int, int],
    lines: list[OcrLine] | None = None,
) -> tuple[tuple[int, int], tuple[int, int, int, int]]:
    """Return ``((cx, cy), (x1, y1, x2, y2))`` for the continuous-reading checkbox.

    When OCR lines are supplied, anchors directly to the left of the
    ``次のストーリーを連続で読む`` label so it works on any resolution/aspect.
    """
    width, height = size
    scale = ui_scale(size)
    half = max(12, int(round(30 * scale)))
    anchor = find_line(lines or [], "次のストーリーを連続で読む", "連続で読む")
    if anchor is not None:
        cx = max(half, int(round(anchor.x - max(anchor.h * 0.95, 32 * scale))))
        cy = anchor.cy
    else:
        cx = int(round(width / 2 - 212 * scale))
        cy = int(round(708 * scale))
    box = (
        max(0, cx - half),
        max(0, cy - half),
        min(width, cx + half),
        min(height, cy + half),
    )
    return (cx, cy), box


def event_list_scroll_to_top_swipe(size: tuple[int, int]) -> tuple[int, int, int, int, int]:
    """Swipe downwards on the left event carousel to return to the topmost first event."""
    width, height = size
    x = int(round(width * 0.21))
    return (x, int(round(height * 0.28)), x, int(round(height * 0.80)), 420)


def notice_close_button_pos(size: tuple[int, int], lines: list[OcrLine]) -> tuple[int, int]:
    """Locate the top-right '×' close button of the in-game お知らせ notice modal.

    Uses OCR first (matching 'X'/'×' in the top-right header band), then falls back
    to header-tab anchoring ('関連サイト' / 'お知らせ') and finally centered 16:9
    safe-area coordinates so it works across phones and tablets of any aspect ratio.
    """
    width, height = size
    scale = ui_scale(size)
    header_limit = height * 0.16

    x_hits = [
        line
        for line in lines
        if line.cy <= header_limit
        and line.cx >= width * 0.72
        and compact(line.text).upper() in {"X", "×", "✕", "✖"}
    ]
    if x_hits:
        best = max(x_hits, key=lambda line: line.cx)
        return (best.cx, best.cy)

    related = [
        line
        for line in lines
        if line.cy <= header_limit and "関連サイト" in compact(line.text)
    ]
    if related:
        tab = related[0]
        return (min(width - 20, int(round(tab.cx + 224 * scale))), tab.cy)

    notice = [
        line
        for line in lines
        if line.cy <= header_limit and "お知らせ" in compact(line.text)
    ]
    if notice:
        hdr = notice[0]
        mirrored_x = int(round(width - hdr.x + 20 * scale))
        return (max(int(width * 0.75), min(width - 20, mirrored_x)), hdr.cy)

    safe_w = height * (16.0 / 9.0)
    safe_left = (width - safe_w) / 2.0
    return (int(round(safe_left + safe_w * 0.896)), int(round(height * 0.060)))
