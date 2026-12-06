"""Pro's wide debug capture: an administrator's Settings switch, read only with Read all debug logs at Allow.

Cases run the real admin settings view against a real access key store and the process's
capture handler, then read through the real dispatcher's get_logs, so the setting, its side
effects and the read gate are what Pro ships.
"""

from __future__ import annotations

import json
import logging
import uuid
from unittest.mock import MagicMock

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util.dt import utcnow

from custom_components.phoenix_mcp import _async_attach_diagnostics
from custom_components.phoenix_mcp.access_key_store import (
    AccessKeyRecord, GlobalSettings, PermissionNode, PermissionTree,
)
from custom_components.phoenix_mcp.admin.settings import PhoenixAdminSettingsView
from custom_components.phoenix_mcp.audit import AuditLog
from custom_components.phoenix_mcp.const import DOMAIN
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.debug_capture import (
    DEBUG_CAPTURE_RUNTIME_KEY, WIDE_OWNER, async_attach_debug_capture, async_detach_debug_capture,
    async_update_debug_capture,
)
from custom_components.phoenix_mcp.edition import EDITION
from custom_components.phoenix_mcp.pro.tool_defs import CAP_DEBUG_READ
from custom_components.phoenix_mcp.rate_limiter import RateLimiter
from custom_components.phoenix_mcp.tool_dispatch import _call_tool
from tests.runtime_fixtures import make_admin_request

RAISER = str(uuid.uuid4())
READER = str(uuid.uuid4())
_NAMES = ("homeassistant.components.hue", "homeassistant.components.mqtt", "homeassistant.components.zha",
          "custom_components.phoenix_mcp", "custom_components.phoenix_mcp.tools")
_NAMESPACES = ("homeassistant.components", "custom_components")


@pytest.fixture
async def runtime(hass, access_key_store):
    """The capture handler and a Phoenix runtime whose settings the admin view changes."""
    handler = async_attach_debug_capture(hass)
    loggers = [logging.getLogger(name) for name in _NAMES]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.DEBUG)
    data = PhoenixData(store=access_key_store, rate_limiter=MagicMock(spec=RateLimiter), audit=MagicMock(spec=AuditLog))
    hass.data[DOMAIN] = data
    registry = er.async_get(hass)
    registry.async_get_or_create("light", "hue", "bulb", suggested_object_id="bulb")
    registry.async_get_or_create("light", "mqtt", "lamp", suggested_object_id="lamp")
    yield handler, data
    hass.data.pop(DOMAIN, None)
    for logger, level in zip(loggers, levels):
        logger.setLevel(level)
    async_detach_debug_capture(hass)


def _key(key_id: str = READER, *, debug_read: str = "deny", **caps) -> AccessKeyRecord:
    return AccessKeyRecord(id=key_id, name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
                           permissions=PermissionTree(domains={"light": PermissionNode(state="GREEN")}),
                           edition_caps={CAP_DEBUG_READ: debug_read},
                           **{"cap_log_read": "allow", "cap_diagnostics": "allow", **caps})


async def _patch(hass, **settings):
    view = PhoenixAdminSettingsView()
    view.hass = hass
    request = make_admin_request(body=json.dumps(settings).encode())
    request.method = "PATCH"
    request.path = "/api/phoenix-mcp/admin/settings"
    request.remote = "127.0.0.1"
    response = await view.patch(request)
    assert response.status == 200, response.text
    return json.loads(response.text)


async def _read(hass, key, **args):
    result, outcome, _ = await _call_tool("get_logs", {"source": "integration_debug", **args}, key, hass, MagicMock())
    assert outcome == "allowed", result
    return json.loads(result["content"][0]["text"])


def _messages(body: dict) -> list[str]:
    return [entry["message"] for entry in body["entries"]]


def test_pro_names_cap_debug_read_as_the_wide_reader_and_it_starts_off():
    assert EDITION.debug_wide_read_cap == CAP_DEBUG_READ
    assert GlobalSettings().to_dict()["debug_capture_all"] is False
    assert GlobalSettings.from_dict({"debug_capture_all": True}).debug_capture_all is True
    assert GlobalSettings.from_dict({"debug_capture_all": "yes"}).debug_capture_all is False


async def test_the_switch_captures_every_integration_once_for_allowed_readers(hass, runtime):
    handler, _data = runtime
    async_update_debug_capture(hass, "hue", "DEBUG", RAISER)
    body = await _patch(hass, debug_capture_all=True)
    assert body["debug_capture_all"] is True and handler.capturing_all
    assert all(handler in logging.getLogger(name).handlers for name in _NAMESPACES)
    logging.getLogger("homeassistant.components.mqtt").debug(
        "mqtt nobody raised: 192.168.1.40 token=s3cr3t light.lamp lock.vault")
    logging.getLogger("homeassistant.components.hue").debug("hue the raiser raised")
    logging.getLogger("homeassistant.components.zha").debug("zha outside every key's scope")
    # Propagation reaches the handler on the integration's logger and its namespace's: one row each.
    assert [(row[3], row[6]) for row in handler.kept()] == [
        ("homeassistant.components.mqtt", frozenset({WIDE_OWNER})),
        ("homeassistant.components.hue", frozenset({RAISER, WIDE_OWNER})),
        ("homeassistant.components.zha", frozenset({WIDE_OWNER})),
    ]

    allowed = await _read(hass, _key(debug_read="allow"))
    assert [entry["integration"] for entry in allowed["entries"]] == ["hue", "mqtt"]
    mqtt = allowed["entries"][1]["message"]
    assert "light.lamp" in mqtt and not any(secret in mqtt for secret in ("192.168.1.40", "s3cr3t", "lock.vault"))
    assert allowed["source"]["capturing_all"] is True and allowed["source"]["retained"] == 2
    assert "may also read all debug logs" in allowed["source"]["note"]

    # The raiser reads its own raise, and nothing else, without the capability.
    assert _messages(await _read(hass, _key(RAISER))) == ["hue the raiser raised"]


@pytest.mark.parametrize("key", [
    _key(debug_read="deny"),
    _key(debug_read="confirm"),
    _key(debug_read="deny", pass_through=True),
    _key(debug_read="confirm", pass_through=True),
], ids=["deny", "confirm", "pass_through", "pass_through_confirm"])
async def test_a_key_without_allow_reads_none_of_the_wide_records(hass, runtime, key):
    await _patch(hass, debug_capture_all=True)
    logging.getLogger("homeassistant.components.mqtt").debug("wide only, in scope")
    body = await _read(hass, key)
    assert body["entries"] == [] and body["source"]["retained"] == 0
    assert "Other access keys cannot read the records of this access key's raises" in body["source"]["note"]


async def test_switching_off_drops_wide_records_and_stops_capturing(hass, runtime):
    handler, _data = runtime
    async_update_debug_capture(hass, "hue", "DEBUG", RAISER)
    await _patch(hass, debug_capture_all=True)
    logging.getLogger("homeassistant.components.mqtt").debug("wide only")
    logging.getLogger("homeassistant.components.hue").debug("raised and wide")
    body = await _patch(hass, debug_capture_all=False)
    assert body["debug_capture_all"] is False and not handler.capturing_all
    assert not any(handler in logging.getLogger(name).handlers for name in _NAMESPACES)
    assert [(row[3], row[6]) for row in handler.kept()] == [("homeassistant.components.hue", frozenset({RAISER}))]
    logging.getLogger("homeassistant.components.mqtt").debug("after the switch went off")
    assert [row[3] for row in handler.kept()] == ["homeassistant.components.hue"]
    assert _messages(await _read(hass, _key(debug_read="allow"))) == []
    assert _messages(await _read(hass, _key(RAISER))) == ["raised and wide"]


async def test_phoenix_and_warnings_are_never_kept(hass, runtime):
    handler, _data = runtime
    await _patch(hass, debug_capture_all=True)
    logging.getLogger("custom_components.phoenix_mcp").debug("phoenix itself")
    logging.getLogger("custom_components.phoenix_mcp.tools").info("phoenix's tools")
    logging.getLogger("homeassistant.components.mqtt").warning("in the system log already")
    logging.getLogger("homeassistant.components.mqtt").error("so is this")
    assert handler.kept() == []


async def test_setup_resumes_the_stored_switch(hass, runtime):
    handler, data = runtime
    await data.store.async_patch_settings(debug_capture_all=True)
    await _async_attach_diagnostics(hass, data)
    assert hass.data[DEBUG_CAPTURE_RUNTIME_KEY] is handler and handler.capturing_all
