from __future__ import annotations

import copy
from pathlib import Path

import pytest

from app.automation import config_store
from app.config import DEFAULT_JOINTS, apply_joint_configs


@pytest.fixture(autouse=True)
def isolate_automation_config_and_joints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Prevent tests from mutating the real backend/data/automation_config.json or leaking DEFAULT_JOINTS."""
    original_joints = copy.deepcopy(DEFAULT_JOINTS)
    isolated_path = tmp_path / "automation_config.json"
    monkeypatch.setattr(config_store, "CONFIG_PATH", isolated_path)

    yield

    apply_joint_configs(original_joints)
