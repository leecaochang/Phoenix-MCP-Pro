"""reinstall_integration and its Health repair: the Marketplace downloads the installed version again.

Cases run through the real dispatcher, gate and approved executor. The Marketplace's two WebSocket
commands are answered by a stand-in at ws_dispatch's seam, so the test sees exactly what Phoenix sends.
"""

from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.util.dt import utcnow
from pytest_homeassistant.common import MockConfigEntry

from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, PermissionTree
from custom_components.phoenix_mcp.const import APPROVAL_REVIEWED_HASH_KEY
from custom_components.phoenix_mcp.edition import EDITION
from custom_components.phoenix_mcp.health.findings import Finding
from custom_components.phoenix_mcp.pro import health_repairs, integration_reinstall
from custom_components.phoenix_mcp.tool_catalog import build_mcp_tool_list
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool
from custom_components.phoenix_mcp.ws_dispatch import ALLOWED_WS_COMMANDS, WsDispatchError
from tests.pro.test_esphome_write import _args, _data, _text

TOOL = "reinstall_integration"
UIX = {"id": "975268709", "domain": "uix", "name": "uix", "full_name": "example/uix", "installed": True,
       "installed_version": "v9.2.0", "status": "installed"}


def _key(mode: str | None = "confirm", **fields) -> AccessKeyRecord:
    return AccessKeyRecord(
        id=str(uuid.uuid4()), name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
        permissions=PermissionTree(), **{"pass_through": True, **fields}, **({"cap_restart": mode} if mode else {}),
    )


class _Marketplace:
    """The Marketplace's list and install commands, as ws_dispatch would deliver them."""

    def __init__(self, rows=(UIX,), install_error: Exception | None = None):
        self.rows = [dict(row) for row in rows]
        self.install_error = install_error
        self.installs: list[dict] = []

    async def __call__(self, hass, command, payload, **kwargs):
        if command == integration_reinstall.LIST_COMMAND:
            assert payload == {"categories": ["integration"]}
            return self.rows
        assert command == integration_reinstall.INSTALL_COMMAND
        if self.install_error is not None:
            raise self.install_error
        self.installs.append(dict(payload))
        return None


@pytest.fixture
def uix(hass):
    entry = MockConfigEntry(domain="uix", title="UI eXtension")
    entry.add_to_hass(hass)
    return entry


async def _call(hass, args, key=None, marketplace=None):
    data = _data()
    data.hass = hass
    with patch.object(integration_reinstall, "async_ws_command", marketplace or _Marketplace()):
        result = await _call_tool(TOOL, args, key or _key(), hass, data)
    return result, data


def test_the_marketplace_commands_join_the_allowlist_only_through_the_edition():
    assert {integration_reinstall.LIST_COMMAND, integration_reinstall.INSTALL_COMMAND} <= EDITION.ws_commands
    assert EDITION.ws_commands <= ALLOWED_WS_COMMANDS


@pytest.mark.parametrize("mode", [None, "deny"])
async def test_denied_without_the_restart_capability(hass, uix, mode):
    marketplace = _Marketplace()
    result, data = await _call(hass, {"domain": "uix"}, _key(mode), marketplace)
    assert result[1] == "denied" and data.store.pending == [] and marketplace.installs == []


async def test_listed_only_for_a_key_holding_the_capability(hass):
    data = _data()
    data.hass = hass
    assert TOOL not in {tool["name"] for tool in build_mcp_tool_list(_key("deny"), data)}
    assert TOOL in {tool["name"] for tool in build_mcp_tool_list(_key("confirm"), data)}


async def test_an_integration_without_a_config_entry_is_not_found(hass):
    result, data = await _call(hass, {"domain": "uix"})
    assert result[1] == "not_found" and data.store.pending == []


async def test_a_key_without_scope_over_the_entry_sees_it_as_missing(hass, uix):
    result, data = await _call(hass, {"domain": "uix"}, _key(pass_through=False))
    assert result[1] == "not_found" and data.store.pending == []


@pytest.mark.parametrize("mode", ["allow", "confirm"])
async def test_every_call_waits_for_an_administrator_and_binds_the_version(hass, uix, mode):
    marketplace = _Marketplace()
    gate = AsyncMock(side_effect=integration_reinstall._gate)
    with patch.object(integration_reinstall, "_gate", gate):
        result, data = await _call(hass, {"domain": "uix"}, _key(mode), marketplace)
    assert result[1] == "pending_approval" and marketplace.installs == []
    assert gate.await_args.kwargs["review"] is True
    (approval,) = data.store.pending
    assert _args(approval)["domain"] == "uix" and APPROVAL_REVIEWED_HASH_KEY in _args(approval)
    diff = approval["diff"] if isinstance(approval, dict) else approval.diff
    assert "v9.2.0" in json.dumps(diff) and diff["target"] == {"type": "integration", "id": "uix", "label": "uix"}


async def test_an_approved_reinstall_installs_the_installed_version_only(hass, uix):
    marketplace = _Marketplace(rows=[{**UIX, "available_version": "v10.0.0", "status": "pending-upgrade"}])
    key = _key()
    result, data = await _call(hass, {"domain": "uix"}, key, marketplace)
    (approval,) = data.store.pending
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        done = await async_execute_approved_tool(TOOL, _args(approval), key, hass, data)
    assert done[1] == "allowed", _text(done[0])
    assert marketplace.installs == [{"repository": "975268709", "version": "v9.2.0"}]
    body = json.loads(_text(done[0]))
    assert body["restart_required"] is True and body["version"] == "v9.2.0"


async def test_a_changed_version_since_review_is_refused(hass, uix):
    marketplace = _Marketplace()
    key = _key()
    _, data = await _call(hass, {"domain": "uix"}, key, marketplace)
    (approval,) = data.store.pending
    marketplace.rows[0]["installed_version"] = "v9.3.0"
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        done = await async_execute_approved_tool(TOOL, _args(approval), key, hass, data)
    assert done[1] != "allowed" and marketplace.installs == []


async def test_the_executor_refuses_outside_an_approved_run(hass, uix):
    marketplace = _Marketplace()
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        data = _data()
        data.hass = hass
        result = await integration_reinstall._execute_reinstall_integration({"domain": "uix"}, _key(), hass, data)
    assert result[1] == "invalid_request" and marketplace.installs == []


@pytest.mark.parametrize(("domain", "rows", "says"), [
    ("uix", [], "not installed from the Marketplace"),
    ("uix", [{**UIX, "installed": False}], "not installed from the Marketplace"),
    ("uix", [{**UIX, "installed_version": ""}], "which version"),
    ("uix", [{**UIX, "status": "pending-restart"}], "restart Home Assistant first"),
], ids=["unknown", "not-installed", "no-version", "pending-restart"])
async def test_what_cannot_be_reinstalled_is_refused_before_anything_is_sent(hass, domain, rows, says):
    MockConfigEntry(domain=domain, title=domain).add_to_hass(hass)
    marketplace = _Marketplace(rows=rows)
    result, data = await _call(hass, {"domain": domain}, marketplace=marketplace)
    assert result[1] == "invalid_request" and says in _text(result[0])
    assert data.store.pending == [] and marketplace.installs == []


async def test_phoenix_never_reinstalls_itself(hass):
    """The Marketplace holds the other edition: reinstalling Phoenix MCP would replace Pro with it."""
    marketplace = _Marketplace(rows=[{**UIX, "domain": "phoenix_mcp"}])
    with patch.object(integration_reinstall, "async_ws_command", marketplace), \
            pytest.raises(integration_reinstall.ReinstallRefused, match="cannot reinstall itself"):
        await integration_reinstall.plan_reinstall(hass, "phoenix_mcp")
    MockConfigEntry(domain="phoenix_mcp", title="Phoenix MCP").add_to_hass(hass)
    result, data = await _call(hass, {"domain": "phoenix_mcp"}, marketplace=marketplace)
    assert result[1] in ("not_found", "invalid_request") and data.store.pending == [] and marketplace.installs == []


async def test_no_marketplace_is_refused(hass, uix):
    async def missing(hass, command, payload, **kwargs):
        raise WsDispatchError("unregistered")
    result, data = await _call(hass, {"domain": "uix"}, marketplace=missing)
    assert result[1] == "invalid_request" and "not set up" in _text(result[0]) and data.store.pending == []


async def test_a_failed_install_is_reported_as_unknown(hass, uix):
    marketplace = _Marketplace(install_error=WsDispatchError("GitHub refused the download"))
    key = _key()
    _, data = await _call(hass, {"domain": "uix"}, key, marketplace)
    (approval,) = data.store.pending
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        done = await async_execute_approved_tool(TOOL, _args(approval), key, hass, data)
    assert done[1] == "invalid_request" and "GitHub refused the download" in _text(done[0])


def _broken(domain: str = "uix") -> Finding:
    finding = Finding("integrations", "integration_broken", "high", "entry", "entry-1", "UI eXtension",
                      params={"state": "not_set_up", "domain": domain, "hours": 70})
    finding.manual = "reinstall_integration"
    return finding


async def test_health_offers_reinstall_for_a_marketplace_integration_with_missing_files(hass):
    finding = _broken()
    with patch.object(integration_reinstall, "async_ws_command", _Marketplace()):
        await health_repairs.offer_health_repairs(hass, None, [finding])
    assert finding.manual is None
    assert finding.fix["tool"] == "fix_security_finding" and finding.fix["target"] == "reinstall_integration:uix"
    assert "reinstall_integration" in str(finding.fix)


async def test_health_keeps_the_manual_step_when_the_marketplace_did_not_install_it(hass):
    finding = _broken("custom_thing")
    with patch.object(integration_reinstall, "async_ws_command", _Marketplace()):
        await health_repairs.offer_health_repairs(hass, None, [finding])
    assert finding.fix is None and finding.manual == "reinstall_integration"


async def test_the_health_repair_installs_the_installed_version(hass):
    marketplace = _Marketplace()
    repair = health_repairs._repair("reinstall_integration")
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        subject, refusal = await repair.current("uix", hass, None)
        assert refusal is None and repair.reviewed(subject) == {"domain": "uix", "repository": "975268709", "version": "v9.2.0"}
        assert "v9.2.0" in json.dumps(repair.diff(subject))
        done = await repair.execute(subject, "uix", _key(), hass, _data())
    assert marketplace.installs == [{"repository": "975268709", "version": "v9.2.0"}]
    assert done["action"] == "reinstall_integration" and done["restart_required"] is True


def _guardrails(hass, mode: str | None):
    """The owner's guardrails in force, with ``mode`` on the uix integration (none for no rule)."""
    from custom_components.phoenix_mcp.const import DOMAIN
    from custom_components.phoenix_mcp.rules import GlobalRules
    rules = GlobalRules()
    rules._use({"domains": {}, "integrations": {"uix": mode} if mode else {}, "areas": {}, "devices": {}, "entities": {}})
    runtime = _data()
    runtime.rules = rules
    runtime.hass = hass
    hass.data[DOMAIN] = runtime
    return rules


@pytest.mark.parametrize("mode", ["read_only", "hide"])
async def test_health_offers_no_reinstall_for_an_integration_a_guardrail_holds(hass, uix, mode):
    _guardrails(hass, mode)
    finding = _broken()
    marketplace = _Marketplace()
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        await health_repairs.offer_health_repairs(hass, None, [finding])
        subject, refusal = await health_repairs._repair("reinstall_integration").current("uix", hass, None)
    assert finding.fix is None and finding.manual == "reinstall_integration"
    assert subject is None and "guardrail" in refusal
    assert marketplace.installs == []


async def test_a_guardrail_set_while_the_fix_waits_still_refuses_it(hass, uix):
    rules = _guardrails(hass, None)
    repair = health_repairs._repair("reinstall_integration")
    with patch.object(integration_reinstall, "async_ws_command", _Marketplace()):
        subject, refusal = await repair.current("uix", hass, None)
        assert refusal is None and subject is not None
        rules._use({"domains": {}, "integrations": {"uix": "read_only"}, "areas": {}, "devices": {}, "entities": {}})
        _subject, refusal = await repair.current("uix", hass, None)
    assert "guardrail" in refusal


@pytest.mark.parametrize("mode", ["read_only", "hide", None])
@pytest.mark.parametrize("who", ["agent", "health"])
@pytest.mark.parametrize("with_entity", [False, True])
async def test_a_reinstall_a_guardrail_refuses_tells_the_owner(hass, uix, who, with_entity, mode):
    """The entity it holds, or the integration's entry when it has none; a scan offering the fix reports nothing."""
    from types import SimpleNamespace
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import async_capture_events
    from custom_components.phoenix_mcp.request_authority import request_authority

    if with_entity:
        er.async_get(hass).async_get_or_create("sensor", "uix", "1", suggested_object_id="uix", config_entry=uix)
    _guardrails(hass, mode)
    events, key = async_capture_events(hass, "phoenix_mcp_rule_blocked"), _key(pass_through=True)
    with patch.object(integration_reinstall, "async_ws_command", _Marketplace()):
        await health_repairs.offer_health_repairs(hass, None, [_broken()])
        assert events == []
    if who == "agent":
        result, _runtime = await _call(hass, {"domain": "uix"}, key)
        assert (result[1] == "pending_approval") is (mode is None), _text(result[0])
    else:
        token = request_authority.set(SimpleNamespace(current_access_key=lambda: key))
        try:
            with patch.object(integration_reinstall, "async_ws_command", _Marketplace()):
                _subject, refusal = await health_repairs._repair("reinstall_integration").current("uix", hass, None)
        finally:
            request_authority.reset(token)
        assert (refusal is None) is (mode is None)
    await hass.async_block_till_done()
    held = ("sensor.uix", f"rule:{mode}") if with_entity else (uix.entry_id, "rule:unresolved_config_entry")
    assert [(event.data["entity_id"], event.data["rule_applied"]) for event in events] == ([held] if mode else [])


@pytest.mark.parametrize("mode", ["allow", "confirm"])
async def test_allow_or_confirm_on_the_integration_lets_health_reinstall_it(hass, uix, mode):
    """Confirm asks for an administrator's approval, which every reinstall waits for in Review anyway."""
    _guardrails(hass, mode)
    finding = _broken()
    with patch.object(integration_reinstall, "async_ws_command", _Marketplace()):
        await health_repairs.offer_health_repairs(hass, None, [finding])
    assert finding.fix is not None and finding.manual is None


async def test_an_approved_health_reinstall_leaves_a_restart_to_queue(hass):
    """The files load only at a restart: the approved run tells Health, so the panel can offer one at once."""
    from types import SimpleNamespace
    marketplace = _Marketplace()
    repair = health_repairs._repair("reinstall_integration")
    data = _data()
    scan = {"findings": [{"ref": "hf_uix", "fix": {"target": "reinstall_integration:uix"}},
                         {"ref": "hf_other", "fix": {"target": "reinstall_integration:other"}}]}
    data.health = SimpleNamespace(async_restart_needed=AsyncMock(), store=SimpleNamespace(last_scan=scan))
    key = _key()
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        subject, _refusal = await repair.current("uix", hass, None)
        await repair.execute(subject, "uix", key, hass, data)
    # The finding it answers is re-checked once Home Assistant has started again.
    data.health.async_restart_needed.assert_awaited_once_with(key, ["hf_uix"])


async def test_a_failed_health_reinstall_leaves_no_restart(hass):
    from types import SimpleNamespace
    from custom_components.phoenix_mcp.edition_types import HealthRepairFailed
    marketplace = _Marketplace(install_error=WsDispatchError("GitHub refused the download"))
    repair = health_repairs._repair("reinstall_integration")
    data = _data()
    data.health = SimpleNamespace(async_restart_needed=AsyncMock(), store=SimpleNamespace(last_scan={}))
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        subject, _refusal = await repair.current("uix", hass, None)
        with pytest.raises(HealthRepairFailed):
            await repair.execute(subject, "uix", _key(), hass, data)
    data.health.async_restart_needed.assert_not_awaited()



@pytest.mark.parametrize(("mode", "outcome"), [("read_only", "denied"), ("hide", "denied"), ("confirm", "pending_approval"),
                                               ("allow", "pending_approval")])
async def test_the_agent_tool_follows_the_integration_guardrail(hass, uix, mode, outcome):
    _guardrails(hass, mode)
    marketplace = _Marketplace()
    result, data = await _call(hass, {"domain": "uix"}, marketplace=marketplace)
    # A Read-only or Hidden integration reads to an agent as missing (core's write-scope check), or as refused.
    assert result[1] in ((outcome,) if outcome == "pending_approval" else ("denied", "not_found")), _text(result[0])
    assert len(data.store.pending) == (1 if outcome == "pending_approval" else 0) and marketplace.installs == []



async def test_health_refuses_to_reinstall_an_integration_that_runs_again(hass, uix):
    """After the reinstall and its restart the finding no longer holds, so Reinstall is not offered again."""
    from homeassistant.config_entries import ConfigEntryState
    uix.mock_state(hass, ConfigEntryState.LOADED)
    finding = _broken()
    marketplace = _Marketplace()
    with patch.object(integration_reinstall, "async_ws_command", marketplace):
        await health_repairs.offer_health_repairs(hass, None, [finding])
        subject, refusal = await health_repairs._repair("reinstall_integration").current("uix", hass, None)
    assert finding.fix is None and subject is None and "running again" in refusal
    assert marketplace.installs == []
