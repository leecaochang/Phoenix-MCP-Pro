"""set_core_config: an administrator reviews every core configuration change, and the agent never sees stored coordinates.

Cases run through the real dispatcher, Confirm gate and approved executor against the test
instance's own hass.config, writing through Core's config.core.async_update_config. The stored
location is set to distinctive values, which must reach only the administrator's review.
"""

from __future__ import annotations

import json
import logging
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.config import core as config_core
from homeassistant.core_config import ConfigSource
from homeassistant.util.dt import utcnow
from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM

from custom_components.phoenix_mcp import catalog_text
from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, PermissionNode, PermissionTree
from custom_components.phoenix_mcp.capability import effective_cap
from custom_components.phoenix_mcp.const import APPROVAL_REVIEWED_HASH_KEY
from custom_components.phoenix_mcp.edition import ALL_CONFIRM_ONLY_CAPS
from custom_components.phoenix_mcp.pro import core_config
from custom_components.phoenix_mcp.pro.tool_defs import TOOL_DEFS
from custom_components.phoenix_mcp.tool_catalog import build_mcp_tool_list
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool
from custom_components.phoenix_mcp.yaml_includes import MSG_CHANGED_SINCE_REVIEW
from tests.pro.test_esphome_write import _args, _data, _text

TOOL = "set_core_config"
CAP = "cap_core_config"
# Distinctive stored values: none may appear in anything the agent receives or the log.
STORED = {"latitude": 47.6183921, "longitude": -122.3519187, "elevation": 7613}
STORED_TEXT = ("47.6183921", "-122.3519187", "7613")
CHANGE = {"latitude": 52.1, "longitude": 4.3, "elevation": 12, "location_name": "Lake house"}

pytestmark = pytest.mark.skipif(
    not hasattr(config_core, "async_update_config") or not hasattr(config_core, "UPDATE_CONFIG_SCHEMA"),
    reason="this Home Assistant has no config.core.async_update_config",
)

# The approval summary the core catalog does not carry yet; a no-op once it does.
_SUMMARIES = {"core_config.set": "Change Home Assistant's core configuration: {fields}"}


@pytest.fixture(autouse=True)
def summaries(monkeypatch):
    missing = {key: text for key, text in _SUMMARIES.items() if key not in catalog_text.DIFF_SUMMARY_TEMPLATES}
    monkeypatch.setattr(catalog_text, "DIFF_SUMMARY_TEMPLATES", {**catalog_text.DIFF_SUMMARY_TEMPLATES, **missing})


@pytest.fixture
def stored(hass):
    """The home as stored before each case: a known name, a metric home, and distinctive coordinates."""
    for name, value in STORED.items():
        setattr(hass.config, name, value)
    hass.config.location_name = "Home"
    hass.config.units = METRIC_SYSTEM
    hass.config.config_source = ConfigSource.STORAGE
    return hass


def _key(mode: str | None = "confirm", **fields) -> AccessKeyRecord:
    return AccessKeyRecord(
        id=str(uuid.uuid4()), name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
        permissions=PermissionTree(domains={"sensor": PermissionNode(state="GREEN")}),
        edition_caps={CAP: mode} if mode else {}, **fields,
    )


async def _queued(hass, args, key=None):
    data = _data()
    result = await _call_tool(TOOL, args, key or _key(), hass, data)
    return result, data


async def _approve(approval, key, hass, data, args=None):
    return await async_execute_approved_tool(TOOL, args if args is not None else _args(approval), key, hass, data)


def _diff(approval) -> dict:
    return approval["diff"] if isinstance(approval, dict) else approval.diff


def _home(hass) -> dict:
    return {name: getattr(hass.config, name) for name in (*STORED, "location_name")}


def _assert_no_stored_value(*texts: str) -> None:
    for text in texts:
        for value in STORED_TEXT:
            assert value not in text


@pytest.mark.parametrize("key", [
    _key(None), _key("deny"), _key("deny", pass_through=True), _key(None, pass_through=True),
], ids=["absent", "deny", "deny-pass-through", "absent-pass-through"])
async def test_denied_by_default_and_never_opened_by_pass_through(stored, key):
    before = _home(stored)
    result, data = await _queued(stored, {"location_name": "Lake house"}, key)
    assert result[1] == "denied" and data.store.pending == [] and _home(stored) == before


async def test_a_denied_key_learns_nothing_about_its_values(stored):
    result, data = await _queued(stored, {"latitude": 200, "time_zone": "Nowhere/Atlantis"}, _key("deny"))
    assert result[1] == "denied" and data.store.pending == []


async def test_listed_only_for_a_key_holding_the_capability(stored):
    data = _data()
    data.hass = stored
    assert TOOL not in {tool["name"] for tool in build_mcp_tool_list(_key("deny"), data)}
    assert TOOL in {tool["name"] for tool in build_mcp_tool_list(_key("confirm"), data)}


def test_allow_is_never_offered():
    assert CAP in ALL_CONFIRM_ONLY_CAPS
    assert effective_cap(_key("allow"), CAP) == "confirm"


@pytest.mark.parametrize("mode", ["allow", "confirm"])
async def test_every_call_waits_for_an_administrator(stored, mode):
    before = _home(stored)
    gate = AsyncMock(side_effect=core_config._gate)
    with patch.object(config_core, "async_update_config", AsyncMock()) as update, patch.object(core_config, "_gate", gate):
        result, data = await _queued(stored, {"location_name": "Lake house"}, _key(mode))
    assert result[1] == "pending_approval" and update.await_count == 0 and _home(stored) == before
    assert gate.await_args.kwargs["review"] is True
    (approval,) = data.store.pending
    assert _args(approval)["location_name"] == "Lake house" and APPROVAL_REVIEWED_HASH_KEY in _args(approval)


@pytest.mark.parametrize("args", [
    {"internal_url": "http://192.0.2.1:8123"},
    {"external_url": "https://example.invalid"},
    {"location_name": "Lake house", "external_url": None},
    {"location_name": "Lake house", "latitudes": 52.1},
    {"update_units": True, "radius": 100, "unit": "metric"},
], ids=["internal-url", "external-url", "url-beside-field", "unknown", "unknown-beside"])
async def test_url_and_unknown_fields_are_refused_before_review(stored, args):
    result, data = await _queued(stored, args)
    assert result[1] == "invalid_request" and result[0].get("isError") and data.store.pending == []
    assert "Unknown argument" in _text(result[0])


@pytest.mark.parametrize(("args", "fragment"), [
    ({}, "at least one field"),
    ({"time_zone": "Nowhere/Atlantis"}, "time_zone"),
    ({"time_zone": "../../etc/passwd"}, "time_zone"),
    ({"latitude": 200}, "latitude"),
    ({"longitude": -181}, "longitude"),
    ({"unit_system": "imperial_bogus"}, "unit_system"),
    ({"language": "not a language"}, "language"),
    ({"country": "Atlantis"}, "country"),
    ({"currency": "Shells"}, "currency"),
    ({"elevation": True}, "elevation"),
    ({"latitude": "52.1"}, "latitude"),
    ({"location_name": "   "}, "location_name"),
    ({"update_units": True}, "update_units"),
    ({"unit_system": "us_customary", "update_units": "yes"}, "update_units"),
    ({"radius": -5}, "radius"),
])
async def test_invalid_values_are_refused_before_review(stored, args, fragment):
    result, data = await _queued(stored, args)
    assert result[1] == "invalid_request" and fragment in _text(result[0]) and data.store.pending == []


@pytest.mark.parametrize("args", [
    {"location_name": "Home"},
    {**STORED},
    {"latitude": STORED["latitude"], "unit_system": "metric", "update_units": True},
])
async def test_a_stored_value_is_queued_like_any_other_and_refused_only_once_approved(stored, args):
    """Refusing it before the review would confirm a guess of the home's location to an agent that may not read it."""
    key = _key()
    result, data = await _queued(stored, args, key)
    other, _data_other = await _queued(stored, {**args, "location_name": "Elsewhere"}, key)
    assert result[1] == other[1] == "pending_approval"
    _assert_no_stored_value(_text(result[0]))
    before = _home(stored)
    done = await _approve(data.store.pending[0], key, stored, data)
    assert done[1] == "invalid_request" and "nothing to change" in _text(done[0]) and _home(stored) == before


async def test_a_core_configuration_from_yaml_is_refused(stored):
    stored.config.config_source = ConfigSource.YAML
    result, data = await _queued(stored, {"location_name": "Lake house"})
    assert result[1] == "invalid_request" and "configuration.yaml" in _text(result[0]) and data.store.pending == []


async def test_the_review_shows_old_and_new_values_and_the_agent_sees_neither(stored, caplog):
    caplog.set_level(logging.DEBUG)
    key = _key()
    result, data = await _queued(stored, CHANGE, key)
    assert result[1] == "pending_approval"
    (approval,) = data.store.pending
    diff = _diff(approval)
    assert diff["kind"] == "config_diff" and diff["summary_key"] == "diff.core_config.set"
    assert diff["summary_params"] == {"fields": "location_name, latitude, longitude, elevation"}
    assert json.loads(diff["before"]) == {"location_name": "Home", **STORED}
    assert json.loads(diff["after"]) == CHANGE
    pending = _text(result[0])
    assert json.loads(pending)["review_shows"]["summary"] == diff["summary"]
    _assert_no_stored_value(pending, diff["summary"], result[2], caplog.text)

    applied = await _approve(approval, key, stored, data)
    assert applied[1] == "allowed" and applied[2] == "core_config"
    body = json.loads(_text(applied[0]))
    assert body["updated"] == ["location_name", "latitude", "longitude", "elevation"]
    approval["status"], approval["result"] = "approved", {"tool_result": applied[0]}
    status = await _call_tool("get_approval_status", {"approval_id": approval["id"]}, key, stored, data)
    audit = await _call_tool("get_audit_summary", {}, key, stored, data)
    _assert_no_stored_value(
        json.dumps(applied, default=str), json.dumps(status, default=str), json.dumps(audit, default=str), caplog.text,
    )


async def test_an_approved_change_writes_through_core_with_the_validated_values(stored):
    key = _key()
    _result, data = await _queued(stored, {"latitude": 52, "time_zone": "Europe/Amsterdam",
                                           "unit_system": "us_customary", "update_units": True}, key)
    (approval,) = data.store.pending
    real = config_core.async_update_config
    with patch.object(config_core, "async_update_config", AsyncMock(side_effect=real)) as update, \
            patch.object(config_core, "async_update_suggested_units") as suggested:
        result = await _approve(approval, key, stored, data)
    assert result[1] == "allowed", result
    update.assert_awaited_once_with(stored, {
        "latitude": 52.0, "time_zone": "Europe/Amsterdam", "unit_system": "us_customary", "update_units": True,
    })
    suggested.assert_called_once_with(stored)
    assert stored.config.latitude == 52.0 and stored.config.time_zone == "Europe/Amsterdam"
    assert stored.config.units is US_CUSTOMARY_SYSTEM
    body = json.loads(_text(result[0]))
    assert body["updated"] == ["latitude", "time_zone", "unit_system"] and body["units_updated"] is True
    assert "Time triggers" in body["note"]


async def test_a_gate_that_lets_the_call_through_still_writes_nothing(stored):
    with patch.object(config_core, "async_update_config", AsyncMock()) as update, \
            patch.object(core_config, "_gate", AsyncMock(return_value=None)):
        result, data = await _queued(stored, {"location_name": "Lake house"})
    assert result[1] == "invalid_request" and "approves it in Review" in _text(result[0]) and update.await_count == 0


async def test_a_write_core_did_not_apply_is_uncertain(stored):
    key = _key()
    _result, data = await _queued(stored, CHANGE, key)
    with patch.object(config_core, "async_update_config", AsyncMock()):
        result = await _approve(data.store.pending[0], key, stored, data)
    body = json.loads(_text(result[0]))
    assert result[1] == "invalid_request" and body["status"] == "unknown" and body["retry_safe"] is False
    _assert_no_stored_value(_text(result[0]))


async def test_an_end_to_end_write_changes_the_home(stored):
    key = _key()
    _result, data = await _queued(stored, CHANGE, key)
    result = await _approve(data.store.pending[0], key, stored, data)
    assert result[1] == "allowed"
    assert _home(stored) == {**CHANGE, "latitude": 52.1}


async def test_a_change_made_since_the_review_is_refused(stored):
    key = _key()
    _result, data = await _queued(stored, CHANGE, key)
    stored.config.latitude = 47.0
    with patch.object(config_core, "async_update_config", AsyncMock()) as update:
        result = await _approve(data.store.pending[0], key, stored, data)
    assert result[1] == "invalid_request" and _text(result[0]) == MSG_CHANGED_SINCE_REVIEW
    assert update.await_count == 0 and stored.config.location_name == "Home"


async def test_an_approval_without_its_review_binding_is_refused(stored):
    key = _key()
    _result, data = await _queued(stored, {"location_name": "Lake house"}, key)
    unbound = {name: value for name, value in _args(data.store.pending[0]).items() if name != APPROVAL_REVIEWED_HASH_KEY}
    result = await _approve(data.store.pending[0], key, stored, data, unbound)
    assert result[1] == "invalid_request" and stored.config.location_name == "Home"


async def test_a_capability_withdrawn_before_approval_stops_it(stored):
    _result, data = await _queued(stored, {"location_name": "Lake house"}, _key())
    result = await _approve(data.store.pending[0], _key("deny"), stored, data)
    assert result[1] == "denied" and stored.config.location_name == "Home"


@pytest.mark.parametrize(("field", "value"), [("latitude", 200), ("time_zone", "Nowhere/Atlantis"), ("location_name", 42)])
async def test_values_are_validated_again_at_approval(stored, field, value):
    key = _key()
    _result, data = await _queued(stored, {field: {"latitude": 50.0, "time_zone": "Europe/Amsterdam",
                                                   "location_name": "Lake house"}[field]}, key)
    before = _home(stored), stored.config.time_zone
    tampered = {**_args(data.store.pending[0]), field: value}
    result = await _approve(data.store.pending[0], key, stored, data, tampered)
    assert result[1] == "invalid_request" and (_home(stored), stored.config.time_zone) == before


async def test_a_refused_write_reports_nothing_changed_and_logs_no_value(stored, caplog):
    key = _key()
    _result, data = await _queued(stored, CHANGE, key)
    failing = AsyncMock(side_effect=ValueError(f"bad {STORED['latitude']}"))
    with patch.object(config_core, "async_update_config", failing):
        result = await _approve(data.store.pending[0], key, stored, data)
    assert result[1] == "invalid_request" and "nothing was changed" in _text(result[0])
    _assert_no_stored_value(_text(result[0]), caplog.text)


@pytest.mark.parametrize("missing", ["async_update_config", "UPDATE_CONFIG_SCHEMA"])
async def test_a_core_without_the_update_path_refuses_cleanly(stored, missing):
    with patch.object(config_core, missing, None):
        result, data = await _queued(stored, {"location_name": "Lake house"})
    assert result[1] == "invalid_request" and "Settings > System > General" in _text(result[0])
    assert data.store.pending == []


def test_the_fields_are_the_advertised_ones():
    (definition,) = [tool for tool in TOOL_DEFS if tool["name"] == TOOL]
    properties = set(definition["inputSchema"]["properties"])
    assert properties == {*core_config.FIELDS, core_config.UPDATE_UNITS}
    assert not properties & {"internal_url", "external_url"}
