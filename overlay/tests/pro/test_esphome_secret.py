"""set_esphome_secret: the agent names a secret, a person types its value at approval, and nothing keeps it.

Cases run through the real dispatcher, Confirm gate and approved executor against a temporary
ESPHome folder, with the Builder faked at the client seam. The value reaches the executor only
through approval_secret, as the approve endpoint hands it over.
"""

from __future__ import annotations

import json
import logging
from unittest.mock import patch

import pytest

from custom_components.phoenix_mcp.approval_secret import supplied_secret_value
from custom_components.phoenix_mcp.esphome_builder import BuilderCommandError, BuilderUnavailable
from custom_components.phoenix_mcp.tool_catalog import build_mcp_tool_list
from tests.pro.test_esphome_write import _COMMAND, _DASHBOARD, _args, _data, _key, _run, _text
from tests.runtime_fixtures import FakeBuilder, firmware_dash

TOOL = "set_esphome_secret"
VALUE = "Typed-Value-90817263"


def _builder(**reply) -> FakeBuilder:
    return FakeBuilder(**{"config/set_secret": reply.get("reply", {"created": True})})


async def _approve(approval, key, hass, data, builder, value: str | None = VALUE):
    from custom_components.phoenix_mcp.tool_dispatch import async_execute_approved_tool

    with patch(_DASHBOARD, return_value=firmware_dash()), patch(_COMMAND, builder), supplied_secret_value(value):
        return await async_execute_approved_tool(TOOL, _args(approval), key, hass, data)


async def _queued(hass, esphome_dir, args, key=None):
    data, builder = _data(), _builder()
    result = await _run(TOOL, args, key or _key(), hass, data, builder)
    return result, data, builder


async def test_denied_by_default_and_never_opened_by_pass_through(hass, esphome_dir):
    for key in (_key("deny"), _key("deny", pass_through=True), _key(cap_esphome_yaml="deny")):
        result, data, builder = await _queued(hass, esphome_dir, {"name": "api_key"}, key)
        assert result[1] == "denied" and builder.calls == [] and data.store.pending == []


async def test_listed_only_for_a_key_holding_the_capability(hass, esphome_dir):
    data = _data()
    data.hass = hass
    with patch(_DASHBOARD, return_value=firmware_dash()):
        assert TOOL not in {tool["name"] for tool in build_mcp_tool_list(_key("deny"), data)}
        assert TOOL in {tool["name"] for tool in build_mcp_tool_list(_key("allow"), data)}


@pytest.mark.parametrize("mode", ["allow", "confirm"])
async def test_every_call_waits_for_a_person_and_carries_no_value(hass, esphome_dir, mode):
    result, data, builder = await _queued(hass, esphome_dir, {"name": "api_key"}, _key(mode))
    assert result[1] == "pending_approval" and builder.calls == []
    (approval,) = data.store.pending
    assert _args(approval) == {"name": "api_key", "overwrite": False}
    diff = approval["diff"] if isinstance(approval, dict) else approval.diff
    assert diff["approver_input"] == {"name": "api_key"} and diff["summary_key"] == "diff.esphome_secret.add"


@pytest.mark.parametrize(("args", "fragment"), [
    ({"name": "wifi_password"}, "already defines"),
    ({"name": "api_key", "overwrite": True}, "does not define"),
    ({"name": "9lives"}, "starts with a letter"),
    ({"name": "has-dash"}, "starts with a letter"),
    ({"name": "x" * 65}, "starts with a letter"),
])
async def test_a_name_that_cannot_be_stored_this_way_is_refused_before_review(hass, esphome_dir, args, fragment):
    result, data, builder = await _queued(hass, esphome_dir, args)
    assert result[1] == "invalid_request" and fragment in _text(result[0])
    assert data.store.pending == [] and builder.calls == []


async def test_replacing_names_the_replace_summary(hass, esphome_dir):
    _result, data, _builder_ = await _queued(hass, esphome_dir, {"name": "wifi_password", "overwrite": True})
    (approval,) = data.store.pending
    diff = approval["diff"] if isinstance(approval, dict) else approval.diff
    assert diff["summary_key"] == "diff.esphome_secret.replace"


async def test_the_approved_value_goes_to_the_builder_once_and_nowhere_else(hass, esphome_dir, caplog):
    caplog.set_level(logging.DEBUG)
    key = _key()
    _result, data, _ = await _queued(hass, esphome_dir, {"name": "api_key"}, key)
    (approval,) = data.store.pending
    builder = _builder()
    result = await _approve(approval, key, hass, data, builder)
    assert result[1] == "allowed" and result[2] == "esphome_secret:api_key"
    assert builder.calls == [("config/set_secret", {"key": "api_key", "value": VALUE, "overwrite": False})]
    body = json.loads(_text(result[0]))
    assert body == {**body, "name": "api_key", "stored": True, "replaced": False}
    for kept in (json.dumps(result, default=str), json.dumps(data.store.pending, default=str),
                 repr(data.audit.mock_calls), caplog.text):
        assert VALUE not in kept
    assert data.versions.list_for("esphome_secret", "api_key") == []


async def test_without_a_typed_value_nothing_is_sent(hass, esphome_dir):
    key = _key()
    _result, data, _ = await _queued(hass, esphome_dir, {"name": "api_key"}, key)
    builder = _builder()
    result = await _approve(data.store.pending[0], key, hass, data, builder, value=None)
    assert result[1] == "invalid_request" and builder.calls == []


async def test_create_only_never_replaces_a_name_that_appeared_meanwhile(hass, esphome_dir):
    key = _key()
    _result, data, _ = await _queued(hass, esphome_dir, {"name": "api_key"}, key)
    builder = _builder(reply={"created": False})
    result = await _approve(data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and "already defines" in _text(result[0])
    assert builder.args_for("config/set_secret")["overwrite"] is False


async def test_a_name_defined_since_the_request_is_refused_at_approval(hass, esphome_dir):
    key = _key()
    _result, data, _ = await _queued(hass, esphome_dir, {"name": "api_key"}, key)
    (esphome_dir / "secrets.yaml").write_text("api_key: already\n")
    builder = _builder()
    result = await _approve(data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and builder.calls == []


async def test_a_capability_withdrawn_before_approval_stops_it(hass, esphome_dir):
    _result, data, _ = await _queued(hass, esphome_dir, {"name": "api_key"}, _key())
    builder = _builder()
    result = await _approve(data.store.pending[0], _key("deny"), hass, data, builder)
    assert result[1] == "denied" and builder.calls == []


async def test_a_builder_refusal_never_relays_its_message(hass, esphome_dir):
    key = _key()
    _result, data, _ = await _queued(hass, esphome_dir, {"name": "api_key"}, key)
    builder = FakeBuilder(**{"config/set_secret": BuilderCommandError("invalid_args", f"cannot parse near {VALUE}")})
    result = await _approve(data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and "invalid_args" in _text(result[0]) and VALUE not in _text(result[0])


async def test_an_unanswered_store_is_uncertain_and_not_retry_safe(hass, esphome_dir, caplog):
    key = _key()
    _result, data, _ = await _queued(hass, esphome_dir, {"name": "api_key"}, key)
    builder = FakeBuilder(**{"config/set_secret": BuilderUnavailable("gone")})
    result = await _approve(data.store.pending[0], key, hass, data, builder)
    body = json.loads(_text(result[0]))
    assert body["status"] == "unknown" and body["retry_safe"] is False
    assert VALUE not in caplog.text and VALUE not in _text(result[0])
