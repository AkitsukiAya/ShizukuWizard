"""Per-device profile: actual capture size plus normalized anchors/ROI."""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .geometry import NormalizedPoint, NormalizedRect, PixelSize
from .paths import Paths

PROFILE_SCHEMA_VERSION = 1
PROFILE_FILENAME = "profile.json"
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class ProfileError(ValueError):
    """Profile is missing, malformed, or has unsafe values."""


def validate_slug(slug: str) -> str:
    if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):
        raise ProfileError(
            "profile 名称只能使用小写字母、数字、下划线和连字符，长度 1~32，且必须以字母或数字开头"
        )
    return slug


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(slots=True)
class Profile:
    slug: str
    alias: str
    capture_size: PixelSize | None = None
    anchors: dict[str, NormalizedPoint] = field(default_factory=dict)
    rois: dict[str, NormalizedRect] = field(default_factory=dict)
    ocr_thresholds: dict[str, float] = field(default_factory=dict)
    keep_awake: bool = False
    schema_version: int = PROFILE_SCHEMA_VERSION
    updated_at: str | None = None

    def __post_init__(self) -> None:
        validate_slug(self.slug)
        if not isinstance(self.alias, str) or not self.alias.strip():
            raise ProfileError("alias 不能为空")
        if self.schema_version != PROFILE_SCHEMA_VERSION:
            raise ProfileError(f"不支持的 profile schema 版本：{self.schema_version}")
        if self.capture_size is not None and not isinstance(self.capture_size, PixelSize):
            raise ProfileError("capture_size 必须是 PixelSize 或 null")
        if not isinstance(self.keep_awake, bool):
            raise ProfileError("keep_awake 必须是布尔值")
        for name, point in self.anchors.items():
            if not isinstance(name, str) or not name or not isinstance(point, NormalizedPoint):
                raise ProfileError(f"anchor 定义无效：{name!r}")
        for name, rect in self.rois.items():
            if not isinstance(name, str) or not name or not isinstance(rect, NormalizedRect):
                raise ProfileError(f"roi 定义无效：{name!r}")
        for name, threshold in self.ocr_thresholds.items():
            if not isinstance(name, str) or not name:
                raise ProfileError(f"OCR 阈值名称无效：{name!r}")
            if (
                isinstance(threshold, bool)
                or not isinstance(threshold, (int, float))
                or not math.isfinite(float(threshold))
                or not 0.0 <= float(threshold) <= 1.0
            ):
                raise ProfileError(f"OCR 阈值必须在 0~1：{name!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "slug": self.slug,
            "alias": self.alias,
            "capture_size": (
                None
                if self.capture_size is None
                else {"width": self.capture_size.width, "height": self.capture_size.height}
            ),
            "anchors": {name: {"x": p.x, "y": p.y} for name, p in self.anchors.items()},
            "rois": {name: {"x": r.x, "y": r.y, "w": r.w, "h": r.h} for name, r in self.rois.items()},
            "ocr_thresholds": dict(self.ocr_thresholds),
            "keep_awake": self.keep_awake,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Profile:
        if not isinstance(data, dict):
            raise ProfileError("profile 顶层必须是 JSON 对象")
        try:
            version = data.get("schema_version")
            if version != PROFILE_SCHEMA_VERSION:
                raise ProfileError(f"不支持的 profile schema 版本：{version!r}")

            capture_raw = data.get("capture_size")
            capture_size: PixelSize | None
            if capture_raw is None:
                capture_size = None
            elif isinstance(capture_raw, dict):
                capture_size = PixelSize(
                    width=_require_int(capture_raw.get("width"), "capture_size.width"),
                    height=_require_int(capture_raw.get("height"), "capture_size.height"),
                )
            else:
                raise ProfileError("capture_size 必须是对象或 null")

            anchors_raw = data.get("anchors", {})
            if not isinstance(anchors_raw, dict):
                raise ProfileError("anchors 必须是对象")
            anchors: dict[str, NormalizedPoint] = {}
            for name, raw in anchors_raw.items():
                if not isinstance(raw, dict):
                    raise ProfileError(f"anchor {name!r} 必须是对象")
                anchors[str(name)] = NormalizedPoint(
                    x=_require_float(raw.get("x"), f"anchors.{name}.x"),
                    y=_require_float(raw.get("y"), f"anchors.{name}.y"),
                )

            rois_raw = data.get("rois", {})
            if not isinstance(rois_raw, dict):
                raise ProfileError("rois 必须是对象")
            rois: dict[str, NormalizedRect] = {}
            for name, raw in rois_raw.items():
                if not isinstance(raw, dict):
                    raise ProfileError(f"roi {name!r} 必须是对象")
                rois[str(name)] = NormalizedRect(
                    x=_require_float(raw.get("x"), f"rois.{name}.x"),
                    y=_require_float(raw.get("y"), f"rois.{name}.y"),
                    w=_require_float(raw.get("w"), f"rois.{name}.w"),
                    h=_require_float(raw.get("h"), f"rois.{name}.h"),
                )

            thresholds_raw = data.get("ocr_thresholds", {})
            if not isinstance(thresholds_raw, dict):
                raise ProfileError("ocr_thresholds 必须是对象")
            thresholds = {
                str(name): _require_float(value, f"ocr_thresholds.{name}")
                for name, value in thresholds_raw.items()
            }
            updated_at = data.get("updated_at")
            if updated_at is not None and not isinstance(updated_at, str):
                raise ProfileError("updated_at 必须是字符串或 null")

            return cls(
                slug=validate_slug(data.get("slug")),
                alias=_require_alias(data.get("alias")),
                capture_size=capture_size,
                anchors=anchors,
                rois=rois,
                ocr_thresholds=thresholds,
                keep_awake=bool(data.get("keep_awake", False)),
                schema_version=version,
                updated_at=updated_at,
            )
        except ProfileError:
            raise
        except (TypeError, ValueError) as exc:
            raise ProfileError(str(exc)) from exc


def _require_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProfileError(f"{field_name} 必须是整数")
    return value


def _require_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileError(f"{field_name} 必须是数字")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ProfileError(f"{field_name} 必须是有限数字")
    return numeric


def _require_alias(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProfileError("alias 必须是非空字符串")
    return value.strip()


def new_profile(slug: str, alias: str) -> Profile:
    return Profile(slug=validate_slug(slug), alias=alias.strip())


def profile_file(layout: Paths, slug: str) -> Path:
    return layout.profiles / validate_slug(slug) / PROFILE_FILENAME


def load_profile(layout: Paths, slug: str) -> Profile:
    path = profile_file(layout, slug)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ProfileError(f"找不到设备档案：{path}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProfileError(f"设备档案不是有效 JSON：{path}（{exc.msg}）") from exc
    return Profile.from_dict(data)


def save_profile(layout: Paths, profile: Profile) -> Path:
    """Atomically write a profile below profiles/<slug>/."""
    updated = replace(profile, updated_at=utc_now())
    # Validate again after any replacement.
    Profile.from_dict(updated.to_dict())
    path = profile_file(layout, updated.slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(updated.to_dict(), ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(path, text)
    return path


def list_profile_slugs(layout: Paths) -> list[str]:
    if not layout.profiles.is_dir():
        return []
    slugs: list[str] = []
    for child in layout.profiles.iterdir():
        if child.is_dir() and (child / PROFILE_FILENAME).is_file() and _SLUG_RE.fullmatch(child.name):
            slugs.append(child.name)
    return sorted(slugs)


def _atomic_write_text(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + f".tmp.{os.getpid()}")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)
