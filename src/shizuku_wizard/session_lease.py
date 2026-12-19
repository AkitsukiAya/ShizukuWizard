"""Local record of optional session settings we changed (e.g. keep-awake).

Resolution and DPI are never modified by this project, so they are not part
of this lease. Applying/restoring device settings arrives with the device
session milestone; this module provides the durable local record and tests.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .paths import Paths

LEASE_FILENAME = "session_lease.json"
LEASE_SCHEMA_VERSION = 1


class LeaseError(ValueError):
    """The local lease record is malformed."""


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(slots=True)
class SessionLease:
    profile_slug: str
    original: dict[str, str] = field(default_factory=dict)
    applied: dict[str, str] = field(default_factory=dict)
    created_at: str = field(default_factory=_utc_now)
    restored_at: str | None = None
    schema_version: int = LEASE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.profile_slug, str) or not self.profile_slug:
            raise LeaseError("profile_slug 不能为空")
        if self.schema_version != LEASE_SCHEMA_VERSION:
            raise LeaseError(f"不支持的 lease schema 版本：{self.schema_version}")
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in self.original.items()):
            raise LeaseError("original 必须是字符串到字符串的对象")
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in self.applied.items()):
            raise LeaseError("applied 必须是字符串到字符串的对象")

    @property
    def needs_restore(self) -> bool:
        return bool(self.applied) and self.restored_at is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_slug": self.profile_slug,
            "original": dict(self.original),
            "applied": dict(self.applied),
            "created_at": self.created_at,
            "restored_at": self.restored_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> SessionLease:
        if not isinstance(data, dict):
            raise LeaseError("lease 顶层必须是 JSON 对象")
        try:
            return cls(
                schema_version=data.get("schema_version"),
                profile_slug=data.get("profile_slug"),
                original=_string_map(data.get("original", {}), "original"),
                applied=_string_map(data.get("applied", {}), "applied"),
                created_at=data.get("created_at") or _utc_now(),
                restored_at=data.get("restored_at"),
            )
        except LeaseError:
            raise
        except (TypeError, ValueError) as exc:
            raise LeaseError(str(exc)) from exc


def _string_map(value: Any, field_name: str) -> dict[str, str]:
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise LeaseError(f"{field_name} 必须是字符串到字符串的对象")
    return dict(value)


def lease_file(layout: Paths) -> Path:
    return layout.work / LEASE_FILENAME


def load_lease(layout: Paths) -> SessionLease | None:
    path = lease_file(layout)
    if not path.is_file():
        return None
    try:
        return SessionLease.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise LeaseError(f"lease 不是有效 JSON：{exc.msg}") from exc


def save_lease(layout: Paths, lease: SessionLease) -> Path:
    path = lease_file(layout)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".tmp.{os.getpid()}")
    try:
        temporary.write_text(
            json.dumps(lease.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)
    return path
