"""Test fixtures kept inside the gitignored work directory."""

from __future__ import annotations

import uuid

import pytest

from shizuku_wizard.paths import Paths


@pytest.fixture
def work_tmp():
    """A fresh directory under work/test-runs.

    We avoid pytest's tmp_path here because this environment's temporary
    directory ACLs can be restricted; the project work/ directory is writable.
    """
    root = Paths.discover().work / "test-runs" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    return root
