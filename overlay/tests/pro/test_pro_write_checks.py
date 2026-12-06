"""Pro's write paths keep their own capability and authority checks when reached past the core's.

The core rechecks a tool's declared capabilities at dispatch and at approval, and a recovery
adapter's capabilities before it runs. These cases call Pro's handlers, executors and adapters
directly, so each check inside Pro code is pinned on its own.
"""

from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util.dt import utcnow

from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, PermissionTree
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.pro import file_restore
from custom_components.phoenix_mcp.pro.tool_defs import CAP_ESPHOME_WRITE
from custom_components.phoenix_mcp.request_authority import PolicyChangedError, execution_guard
from custom_components.phoenix_mcp.tool_catalog import _EXECUTOR_REGISTRY, _TOOL_DEFS_BY_NAME, _TOOL_HANDLERS
from custom_components.phoenix_mcp.tool_common import _CAP_FORBIDDEN_MESSAGE
from custom_components.phoenix_mcp.tool_dispatch import _call_tool
from custom_components.phoenix_mcp.version_store import VersionStore

CARD = "class ClockCard extends HTMLElement {}\n"


class ApprovalStore:
    """The slice of the integration store the Confirm gate keeps pending approvals in."""

    def __init__(self) -> None:
        self.pending: list = []
        self.async_save = AsyncMock()

    def get_pending_approvals(self) -> list:
        return self.pending

    def set_pending_approvals(self, approvals: list) -> None:
        self.pending = approvals

    def get_settings(self):
        return SimpleNamespace(mesa_mode="off", notify_on_approval=False)


def _key(edition_caps: dict, **caps) -> AccessKeyRecord:
    return AccessKeyRecord(
        id=str(uuid.uuid4()), name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
        permissions=PermissionTree(), edition_caps=edition_caps, **caps,
    )


def _data() -> PhoenixData:
    return PhoenixData(store=ApprovalStore(), rate_limiter=MagicMock(), audit=MagicMock(), versions=VersionStore(), mesa=None)


def _text(result: dict) -> str:
    return result["content"][0]["text"]


@pytest.fixture
def config(hass: HomeAssistant, tmp_path) -> str:
    hass.config.config_dir = str(tmp_path)
    for folder in ("www", "themes", "custom_templates", ".storage"):
        os.makedirs(tmp_path / folder, exist_ok=True)
    return str(tmp_path)


async def test_the_file_restore_adapter_refuses_a_key_without_file_write(hass, config):
    """A key that may restore helpers but not files gets neither a receipt nor the file text."""
    data = _data()
    writer = _key({"cap_file_write": "allow"})
    content, _, _ = await _call_tool("write_file", {"path": "www/clock.js", "content": CARD, "expected_hash": ""},
                                     writer, hass, data)
    rid = json.loads(_text(content))["recovery_id"]
    record = data.config_recovery.get(rid)
    # Same owner, file capability lowered to Deny, a core restore capability held.
    restorer = _key({"cap_file_write": "deny"}, cap_helper_write="allow")
    restorer.id = writer.id
    snapshot = record["source"]
    results = [
        await file_restore.request_restore({"recovery_id": rid, "side": "source"}, record, "source", restorer, hass, data, "", None),
        await file_restore.execute_restore({"recovery_id": rid, "side": "source"}, record, "source", snapshot, restorer, hass, data),
    ]
    for result, outcome, _ in results:
        assert outcome == "denied" and _text(result) == _CAP_FORBIDDEN_MESSAGE
        assert "ClockCard" not in json.dumps(result)


async def test_authority_lost_while_the_file_snapshot_is_prepared_writes_nothing(hass, config):
    """The last check before the write runs after the recovery record is saved, and it marks nothing sent."""
    data = _data()

    def lapse_once_dispatching() -> None:
        if any(record.get("phase") == "dispatching" for record in data.config_recovery.records()):
            raise PolicyChangedError("Permissions changed. Retry with current permissions.")
    guard = execution_guard.set(lapse_once_dispatching)
    try:
        with pytest.raises(PolicyChangedError):
            await _call_tool("write_file", {"path": "www/clock.js", "content": CARD, "expected_hash": ""},
                             _key({"cap_file_write": "allow"}), hass, data)
    finally:
        execution_guard.reset(guard)
    assert not os.path.exists(os.path.join(config, "www", "clock.js"))
    assert [record["phase"] for record in data.config_recovery.records()] == ["not_applied"]


_ESPHOME_FILE_TOOLS = sorted(
    name for name, definition in _TOOL_DEFS_BY_NAME.items()
    if {CAP_ESPHOME_WRITE, "cap_esphome_yaml"} <= set(definition.get("caps") or ())
)


def test_the_esphome_file_tools_are_found():
    assert {"set_esphome_yaml", "delete_esphome_yaml", "set_esphome_secret"} <= set(_ESPHOME_FILE_TOOLS)


@pytest.mark.parametrize("tool", _ESPHOME_FILE_TOOLS)
@pytest.mark.parametrize("entry", ["handler", "executor"])
async def test_an_esphome_file_tool_refuses_a_key_without_esphome_yaml(hass, config, tool, entry):
    """Writing a device file needs the YAML capability as well as the write one, in Pro's own code too."""
    key = _key({CAP_ESPHOME_WRITE: "allow"}, cap_esphome_yaml="deny", cap_esphome_flash="allow")
    if entry == "handler":
        result, outcome, _ = await _TOOL_HANDLERS[tool][0]({}, key, hass, _data())
    else:
        result, outcome, _ = await _EXECUTOR_REGISTRY[tool]({}, key, hass, _data())
    assert outcome == "denied" and _text(result) == _CAP_FORBIDDEN_MESSAGE
