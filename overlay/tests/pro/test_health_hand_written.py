"""Health fixes on hand-written automation files: Pro gives a Health grant cap_yaml_write at Confirm, so
the core's own checks, asked as the grant, offer the edit and webhook fixes where split-file authoring
can write, and the fix lands after approval.

Real files in a temporary configuration directory, the real dispatcher, Health bindings and approved
executor, and the core's webhook_local_only call.
"""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util.dt import utcnow

from custom_components.phoenix_mcp.audit import AuditLog
from custom_components.phoenix_mcp.capability import effective_cap
from custom_components.phoenix_mcp.const import DOMAIN
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.edition import EDITION
from custom_components.phoenix_mcp.health import sections, security, webhook_fix
from custom_components.phoenix_mcp.health.context import ScanContext, writable_by_grant
from custom_components.phoenix_mcp.health.findings import Finding
from custom_components.phoenix_mcp.health.manager import HealthManager
from custom_components.phoenix_mcp.health.scan import build_scope
from custom_components.phoenix_mcp.health.store import HealthSettings, HealthStore
from custom_components.phoenix_mcp.pro.tool_defs import CAP_YAML_WRITE
from custom_components.phoenix_mcp.rate_limiter import RateLimiter
from custom_components.phoenix_mcp.request_authority import RequestAuthority, request_authority
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool

DOOR = (
    "id: door\nalias: Doorbell\ntriggers:\n  - trigger: webhook\n    webhook_id: abc\n    local_only: false\n"
    "actions: []\n"
)
SPLIT = "automation: !include automations.yaml\nautomation manual: !include_dir_list manual_automations\n"
WEBHOOK_FIX = {"kind": "webhook_local_only", "tool": "edit_automation", "target": "door"}


@pytest.fixture
def config(hass: HomeAssistant, tmp_path) -> str:
    hass.config.config_dir = str(tmp_path)
    return str(tmp_path)


@pytest.fixture
async def admin(hass: HomeAssistant):
    return await hass.auth.async_create_user("Admin", group_ids=["system-admin"])


@pytest.fixture
async def data(hass: HomeAssistant, access_key_store):
    """Phoenix's runtime, live for request authority, with automations reloadable."""
    phoenix = PhoenixData(store=access_key_store, rate_limiter=RateLimiter(), audit=MagicMock(spec=AuditLog), hass=hass)
    phoenix.health_store = HealthStore()
    phoenix.health = HealthManager(hass, phoenix, phoenix.health_store)
    phoenix.ready = True
    hass.data[DOMAIN] = phoenix
    hass.services.async_register("automation", "reload", lambda call: None)
    yield phoenix
    phoenix.health.async_unload()


def _write(config: str, rel: str, text: str) -> None:
    path = os.path.join(config, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(text)


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as stream:
        return stream.read()


def _split(config: str) -> str:
    _write(config, "configuration.yaml", SPLIT)
    _write(config, "automations.yaml", "[]\n")
    _write(config, "manual_automations/door.yaml", DOOR)
    return os.path.join(config, "manual_automations", "door.yaml")


async def _grant(data, admin, *findings: Finding):
    """A Health grant whose scope holds these findings, also stored as the last scan."""
    sealed = [finding.seal().to_dict() for finding in findings]
    data.health_store.add_scan({"findings": sealed})
    key = await data.health.async_start(admin.id)
    key.health_scope = build_scope(sealed, frozenset(), key)
    return key


def _ctx(hass, data, key) -> ScanContext:
    ctx = ScanContext(hass, data, key, HealthSettings(), {}, frozenset(), utcnow())
    ctx.readable = lambda entity_id: True  # type: ignore[method-assign]
    return ctx


def _as_caller(hass, data, key) -> None:
    """Admit this task as the grant, the way the dispatcher does for every tool call."""
    request_authority.set(RequestAuthority(hass, data, key.id, key.access_key_hash))


def _webhook_finding() -> Finding:
    return Finding(security.EXPOSURE, "exposure_webhook_open", "medium", "automation", "door", "Doorbell",
                   fix=dict(WEBHOOK_FIX))


def test_a_health_grant_holds_write_yaml_at_confirm_only():
    assert dict(EDITION.health_caps) == {CAP_YAML_WRITE: "confirm"}


async def test_the_core_check_admits_a_split_file_for_the_grant_and_nothing_else(hass: HomeAssistant, config, data, admin):
    _split(config)
    key = await _grant(data, admin)
    assert effective_cap(key, CAP_YAML_WRITE) == "confirm"
    assert await writable_by_grant(_ctx(hass, data, key), "automation", "door")
    key.edition_caps = {}
    assert not await writable_by_grant(_ctx(hass, data, key), "automation", "door")


async def test_a_broken_reference_in_a_split_file_gets_the_edit_fix(hass: HomeAssistant, config, data, admin):
    _split(config)
    key = await _grant(data, admin)
    hass.states.async_set("automation.doorbell", "on", {"id": "door", "friendly_name": "Doorbell"})

    async def call(name: str, arguments: dict) -> dict:
        return {"dangling_references": [{"entity_id": "light.gone", "referenced_by": [
            {"kind": "automation", "id": "door", "name": "Doorbell"}]}]}
    (found,) = await sections.references(_ctx(hass, data, key), call)
    assert found.fix == {"kind": "edit_automation", "tool": "edit_automation", "target": "door"}
    assert found.manual is None


async def test_an_open_webhook_in_a_split_file_gets_the_fix(hass: HomeAssistant, config, data, admin, monkeypatch):
    _split(config)
    key = await _grant(data, admin)
    hass.states.async_set("automation.doorbell", "on", {"id": "door", "friendly_name": "Doorbell"})
    monkeypatch.setattr(security, "async_ws_command", AsyncMock(return_value={}))
    found = next(f for f in await security.exposure(_ctx(hass, data, key)) if f.problem == "exposure_webhook_open")
    assert found.fix == WEBHOOK_FIX and found.manual is None


async def test_a_health_grant_turns_on_local_only_in_a_hand_written_file_after_approval(
        hass: HomeAssistant, config, data, admin):
    path = _split(config)
    key = await _grant(data, admin, _webhook_finding())
    _as_caller(hass, data, key)
    call = await webhook_fix.webhook_local_only_call(hass, WEBHOOK_FIX)
    result, outcome, _ = await _call_tool("edit_automation", call, key, hass, data)
    assert outcome == "pending_approval", result
    assert _read(path) == DOOR
    (approval,) = data.store.get_pending_approvals()
    result, outcome, _ = await async_execute_approved_tool("edit_automation", approval["args"], key, hass, data)
    assert outcome == "allowed", result
    text = _read(path)
    assert "local_only: true" in text and "webhook_id: abc" in text


async def test_without_write_yaml_the_grant_cannot_change_the_file(hass: HomeAssistant, config, data, admin):
    path = _split(config)
    key = await _grant(data, admin, _webhook_finding())
    key.edition_caps = {}
    _as_caller(hass, data, key)
    call = await webhook_fix.webhook_local_only_call(hass, WEBHOOK_FIX)
    result, outcome, _ = await _call_tool("edit_automation", call, key, hass, data)
    assert outcome != "pending_approval", result
    assert _read(path) == DOOR


@pytest.mark.parametrize("tool", ["set_yaml_config", "patch_yaml_config", "write_file"])
async def test_write_yaml_opens_no_general_yaml_tool_to_a_health_grant(hass: HomeAssistant, config, data, admin, tool):
    _split(config)
    key = await _grant(data, admin)
    _as_caller(hass, data, key)
    result, outcome, _ = await _call_tool(tool, {"content": "x: 1\n", "expected_hash": "", "path": "www/x.txt"},
                                          key, hass, data)
    assert outcome == "denied", result
    assert not data.store.get_pending_approvals()
