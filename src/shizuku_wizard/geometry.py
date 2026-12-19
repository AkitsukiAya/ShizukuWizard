"""Resolution-independent coordinates.

Profiles store positions as fractions of the actual screenshot width/height.
Conversion to pixels happens only when talking to MaaFramework.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class PixelSize:
    width: int
    height: int

    def __post_init__(self) -> None:
        if isinstance(self.width, bool) or isinstance(self.height, bool):
            raise ValueError("width/height must be integers, not booleans")
        if not isinstance(self.width, int) or not isinstance(self.height, int):
            raise ValueError("width/height must be integers")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("width and height must be positive")

    @classmethod
    def from_shape(cls, shape: Any) -> PixelSize:
        """Build from a numpy-like image shape: (height, width[, channels])."""
        try:
            height = int(shape[0])
            width = int(shape[1])
        except Exception as exc:  # noqa: BLE001 - produce a focused validation error
            raise ValueError(f"unsupported image shape: {shape!r}") from exc
        return cls(width=width, height=height)

    @classmethod
    def from_text(cls, text: str) -> PixelSize:
        """Parse ``1280x720`` or ``1280×720``."""
        normalized = text.lower().replace("×", "x").replace("*", "x").strip()
        parts = normalized.split("x")
        if len(parts) != 2:
            raise ValueError(f"size must look like WIDTHxHEIGHT, got {text!r}")
        try:
            return cls(width=int(parts[0]), height=int(parts[1]))
        except ValueError as exc:
            raise ValueError(f"size must look like WIDTHxHEIGHT, got {text!r}") from exc

    def as_tuple(self) -> tuple[int, int]:
        return (self.width, self.height)


@dataclass(frozen=True, slots=True)
class PixelPoint:
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class PixelRect:
    x: int
    y: int
    w: int
    h: int

    def as_pipeline_roi(self) -> list[int]:
        """MaaFramework ROI format is [left, top, width, height]."""
        return [self.x, self.y, self.w, self.h]


@dataclass(frozen=True, slots=True)
class NormalizedPoint:
    x: float
    y: float

    def __post_init__(self) -> None:
        _validate_fraction("x", self.x)
        _validate_fraction("y", self.y)

    def to_pixel(self, size: PixelSize) -> PixelPoint:
        px = min(size.width - 1, max(0, int(round(self.x * size.width))))
        py = min(size.height - 1, max(0, int(round(self.y * size.height))))
        return PixelPoint(x=px, y=py)


@dataclass(frozen=True, slots=True)
class NormalizedRect:
    x: float
    y: float
    w: float
    h: float

    def __post_init__(self) -> None:
        _validate_fraction("x", self.x)
        _validate_fraction("y", self.y)
        _validate_fraction("w", self.w)
        _validate_fraction("h", self.h)
        if self.w <= 0.0 or self.h <= 0.0:
            raise ValueError("normalized rectangle width/height must be positive")
        _tolerance = 1e-9
        if self.x + self.w > 1.0 + _tolerance or self.y + self.h > 1.0 + _tolerance:
            raise ValueError("normalized rectangle must stay inside the 0..1 screen")

    def to_pixel_rect(self, size: PixelSize) -> PixelRect:
        left = min(size.width - 1, max(0, int(round(self.x * size.width))))
        top = min(size.height - 1, max(0, int(round(self.y * size.height))))
        right = min(size.width, max(left + 1, int(round((self.x + self.w) * size.width))))
        bottom = min(size.height, max(top + 1, int(round((self.y + self.h) * size.height))))
        return PixelRect(x=left, y=top, w=right - left, h=bottom - top)

    def to_pipeline_roi(self, size: PixelSize) -> list[int]:
        return self.to_pixel_rect(size).as_pipeline_roi()


def _validate_fraction(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0 or numeric > 1.0:
        raise ValueError(f"{name} must be a finite fraction between 0 and 1")
