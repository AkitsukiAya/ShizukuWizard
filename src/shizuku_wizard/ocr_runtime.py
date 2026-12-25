"""Read-only OCR of one already captured RGB screenshot.

Reuses the bundled MaaFramework OCR model through a tiny CustomController
that only holds a still image. It never talks to a phone and sends no input.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from .paths import Paths


class OcrRuntimeError(RuntimeError):
    """OCR runtime could not load the model or recognize the frame."""


@dataclass(frozen=True, slots=True)
class OcrLine:
    text: str
    score: float
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2


def compact(text: str) -> str:
    return "".join(text.split())


def any_term(lines: list[OcrLine], *terms: str) -> bool:
    joined = compact(" ".join(line.text for line in lines))
    return any(compact(term) in joined for term in terms)


def find_line(
    lines: list[OcrLine], *terms: str, min_score: float = 0.0, pick_bottom: bool = False
) -> OcrLine | None:
    """Find a line whose compact text contains any term."""

    candidates = []
    for line in lines:
        if line.score < min_score:
            continue
        flat = compact(line.text)
        if any(compact(term) in flat for term in terms):
            candidates.append(line)
    if not candidates:
        return None
    if pick_bottom:
        return max(candidates, key=lambda item: item.cy)
    return max(candidates, key=lambda item: item.score)


class OcrEngine:
    """Load the local model once and OCR still RGB frames on demand."""

    def __init__(self, layout: Paths) -> None:
        self.layout = layout
        try:
            import numpy as np
            from maa.controller import CustomController
            from maa.define import LoggingLevelEnum
            from maa.resource import Resource
            from maa.tasker import Tasker
        except ImportError as exc:
            raise OcrRuntimeError(f"缺少 OCR 运行依赖：{exc}") from exc
        self._np = np
        self._base_controller = CustomController
        self._taskers = Tasker
        self._lock = threading.Lock()
        self._current_frame: Any = None
        self.layout.make_runtime_dirs()
        try:
            Tasker.set_log_dir(str(layout.log_dir))
            Tasker.set_stdout_level(LoggingLevelEnum.Error)
        except Exception:  # noqa: BLE001 - log setup must not block recognition
            pass
        self.resource = Resource()
        job = self.resource.post_bundle(str(layout.resource_base)).wait()
        if not job.succeeded or not self.resource.loaded:
            detail = self.resource.get_load_detail(job.job_id)
            raise OcrRuntimeError(f"OCR 资源加载失败：{detail!r}")

        engine_ref = self

        class _ReusableStillController(CustomController):  # type: ignore[misc, valid-type]
            def connect(self) -> bool:
                return True

            def request_uuid(self) -> str:
                return "shizuku-wizard-local-ocr"

            def start_app(self, intent: str) -> bool:
                return False

            def stop_app(self, intent: str) -> bool:
                return False

            def screencap(self) -> Any:
                return engine_ref._current_frame

            def click(self, x: int, y: int) -> bool:
                return False

            def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> bool:
                return False

            def touch_down(self, contact: int, x: int, y: int, pressure: int) -> bool:
                return False

            def touch_move(self, contact: int, x: int, y: int, pressure: int) -> bool:
                return False

            def touch_up(self, contact: int) -> bool:
                return False

            def click_key(self, keycode: int) -> bool:
                return False

            def input_text(self, text: str) -> bool:
                return False

            def key_down(self, keycode: int) -> bool:
                return False

            def key_up(self, keycode: int) -> bool:
                return False

        self._controller = _ReusableStillController()
        if not self._controller.set_screenshot_use_raw_size(True):
            raise OcrRuntimeError("无法要求 OCR 控制器使用原始截图尺寸")
        self._controller.post_connection().wait()
        self._tasker = Tasker()
        if not self._tasker.bind(self.resource, self._controller):
            raise OcrRuntimeError("无法绑定本地 OCR 控制器")

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        if image.mode != "RGB":
            image = image.convert("RGB")
        width, height = image.size
        frame = self._np.asarray(image)[:, :, ::-1].copy()
        with self._lock:
            try:
                self._current_frame = frame
                if not self.resource.override_pipeline(
                    {"SelfTestOcr": {"roi": [0, 0, width, height], "expected": [], "threshold": 0.3}}
                ):
                    raise OcrRuntimeError("无法设置全屏 OCR 区域")
                detail = self._tasker.post_task("SelfTestOcr").wait().get()
                if detail is None:
                    raise OcrRuntimeError("OCR 没有返回结果")
                if not detail.nodes:
                    # A legitimate game transition (white/black/loading frame)
                    # can contain no OCR-detectable text. "No text on this frame"
                    # is data, not a runtime failure; callers can keep observing.
                    return []
                recognition = detail.nodes[0].recognition
                if recognition is None:
                    return []
                lines: list[OcrLine] = []
                for item in recognition.all_results:
                    x, y, box_w, box_h = (int(v) for v in item.box)
                    text = str(item.text).strip()
                    if text:
                        lines.append(OcrLine(text=text, score=float(item.score), x=x, y=y, w=box_w, h=box_h))
                return lines
            except OcrRuntimeError:
                raise
            except Exception as exc:  # noqa: BLE001 - wrap native OCR failures clearly
                raise OcrRuntimeError(f"OCR 识别失败：{type(exc).__name__}: {exc}") from exc
            finally:
                self._current_frame = None


def recognize_file(layout: Paths, path: str | Path) -> list[OcrLine]:
    return OcrEngine(layout).recognize(Image.open(path))
