"""Pro's Health repairs: which findings they are offered on, and what an approved repair changes.

Each repair runs through the real dispatcher, the Health grant's binding to its open finding, the
Confirm gate and the approved executor, against real YAML files in a temporary configuration
folder. An approval changes exactly the spot its finding names and leaves every other byte; a file
edited after Review refuses; only a Health grant reaches the tool; the general YAML tools keep
refusing the protected keys these repairs may touch.
"""

from __future__ import annotations

from functools import partial
import json
import logging
import os
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant import loader
from homeassistant.auth.providers import auth_provider_from_config
from homeassistant.components.config import core as config_core
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, DATA_PANELS
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.util.file import WriteError
from homeassistant.helpers import (
    area_registry as ar, device_registry as dr, entity_registry as er, floor_registry as fr, label_registry as lr,
)
from homeassistant.setup import async_setup_component
from homeassistant.util.dt import utcnow
from pytest_homeassistant.common import MockConfigEntry

from custom_components.phoenix_mcp import catalog_text
from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, PermissionTree
from custom_components.phoenix_mcp.audit import AuditLog
from custom_components.phoenix_mcp.const import DOMAIN, HEALTH_SECURITY_FIX_TOOL
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.edition import EDITION, HEALTH_FINDING_FIXERS, HEALTH_REPAIRS
from custom_components.phoenix_mcp.edition_types import HealthRepairFailed
from custom_components.phoenix_mcp.health import security_fix
from custom_components.phoenix_mcp.health.agent import security_fix_tool
from custom_components.phoenix_mcp.health.findings import Finding
from custom_components.phoenix_mcp.health.fixes import FIX_KINDS, health_call_refusal
from custom_components.phoenix_mcp.health.manager import HealthManager
from custom_components.phoenix_mcp.health.scan import build_scope
from custom_components.phoenix_mcp.health.store import HealthStore
from custom_components.phoenix_mcp.pro import health_repair_yaml, health_repairs, health_secret_move, integration_remove
from custom_components.phoenix_mcp.rate_limiter import RateLimiter
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool
from custom_components.phoenix_mcp.tools.config_files import _file_change_hash
from custom_components.phoenix_mcp.tools.restore import async_restore_configuration, async_restore_version
from custom_components.phoenix_mcp.ws_dispatch import LovelaceResources
from custom_components.phoenix_mcp.yaml_includes import load_tagged_lenient

ACTIONS = ("recorder_exclude", "recorder_keep_days", "group_prune", "trusted_networks_remove", "secret_move", "remote_code_remove",
           "resource_remove",
           "core_country", "core_currency", "core_unit_system", "reinstall_integration", "customize_prune",
           "notify_group_prune", "alert_prune", "helper_source_prune", "alert_entity_replace", "helper_source_replace",
           "integration_remove", "template_reference_replace")

# Approval summaries the core catalog does not carry yet; a no-op once it does.
_SUMMARIES = {
    "health_repair.recorder_exclude": "Stop recording {entity_id} in '{file}'",
    "health_repair.group_prune": "Remove {count} missing members from group {group} in '{file}'",
    "health_repair.trusted_networks_remove": "Remove a trusted networks sign-in from '{file}'",
    "health_repair.secret_move": "Move {count} credentials from '{file}' to secrets.yaml",
    "health_repair.remote_code_remove": "Stop loading code from {url} in '{file}'",
    "yaml.patch.set": "Set {path} in '{file}'",
    "yaml.patch.append": "Append to {path} in '{file}'",
    "yaml.patch.remove": "Remove {path} from '{file}'",
    "restore.yaml_file": "Restore YAML file '{label}'",
}


@pytest.fixture(autouse=True)
def summaries(monkeypatch):
    missing = {key: text for key, text in _SUMMARIES.items() if key not in catalog_text.DIFF_SUMMARY_TEMPLATES}
    monkeypatch.setattr(catalog_text, "DIFF_SUMMARY_TEMPLATES", {**catalog_text.DIFF_SUMMARY_TEMPLATES, **missing})


@pytest.fixture
def config(hass: HomeAssistant, tmp_path) -> str:
    hass.config.config_dir = str(tmp_path)
    return str(tmp_path)


@pytest.fixture
async def admin(hass: HomeAssistant):
    return await hass.auth.async_create_user("Admin", group_ids=["system-admin"])


@pytest.fixture
async def data(hass: HomeAssistant, access_key_store):
    phoenix = PhoenixData(store=access_key_store, rate_limiter=RateLimiter(), audit=MagicMock(spec=AuditLog), hass=hass)
    phoenix.health_store = HealthStore()
    phoenix.health = HealthManager(hass, phoenix, phoenix.health_store)
    yield phoenix
    phoenix.health.async_unload()


def _write(config: str, rel: str, text: str) -> None:
    path = os.path.join(config, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as stream:
        stream.write(text)


def _read(config: str, rel: str) -> str | None:
    path = os.path.join(config, rel)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", newline="") as stream:
        return stream.read()


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _finding(section: str, problem: str, kind: str, object_id: str, manual: str, **extra) -> Finding:
    return Finding(section, problem, "medium", kind, object_id, object_id, manual=manual, **extra)


async def _offered(hass, data, finding: Finding) -> Finding:
    await health_repairs.offer_health_repairs(hass, data, [finding])
    return finding


async def _grant(hass, data, admin, *findings: Finding):
    """A Health grant whose scope holds these findings, also stored as the last scan."""
    sealed = [finding.seal().to_dict() for finding in findings]
    data.health_store.add_scan({"findings": sealed})
    key = await data.health.async_start(admin.id)
    key.health_scope = build_scope(sealed, frozenset(), key)
    return key


async def _queue(hass, data, key, action: str, target: str):
    """Queue the repair through the dispatcher; returns (result, outcome, pending approval or None)."""
    before = len(data.store.get_pending_approvals())
    result, outcome, _ = await _call_tool(HEALTH_SECURITY_FIX_TOOL, {"action": action, "target": target}, key, hass, data)
    pending = data.store.get_pending_approvals()
    return result, outcome, (pending[-1] if len(pending) > before else None)


async def _approve(hass, data, key, approval):
    return await async_execute_approved_tool(HEALTH_SECURITY_FIX_TOOL, approval["args"], key, hass, data)


async def _repair(hass, data, admin, finding: Finding, action: str, target: str):
    """Offer, queue and approve one repair; returns (approval, result body)."""
    assert (await _offered(hass, data, finding)).fix is not None
    key = await _grant(hass, data, admin, finding)
    _result, outcome, approval = await _queue(hass, data, key, action, target)
    assert outcome == "pending_approval", _result
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "allowed", result
    return approval, json.loads(_text(result))


def _yaml_key(mode: str = "allow") -> AccessKeyRecord:
    return AccessKeyRecord(id="yaml-key", name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
                           permissions=PermissionTree(), edition_caps={"cap_yaml_write": mode}, cap_yaml_edit="allow")


# Registration ----------------------------------------------------------------------------------

def test_every_action_is_declared_bound_and_described():
    assert EDITION.health_repair_actions == ACTIONS
    assert set(HEALTH_REPAIRS) == set(ACTIONS)
    assert health_repairs.offer_health_repairs in HEALTH_FINDING_FIXERS
    description = security_fix_tool()["description"]
    for action in ACTIONS:
        assert action in description
        kind = FIX_KINDS[f"security_{action}"]
        assert kind.tool == HEALTH_SECURITY_FIX_TOOL and kind.plan is False and kind.direct is not None
    assert "http_bans" not in ACTIONS


# recorder_exclude ------------------------------------------------------------------------------

RECORDER = """\
# Loads default set of integrations. Do not remove.
default_config:

recorder:
  purge_keep_days: 10   # keep ten days

logger:
  default: info
"""


def _chatty(entity_id: str = "sensor.power", manual: str = "yaml_edit") -> Finding:
    return _finding("database", "entity_chatty", "entity", entity_id, manual)


async def test_recorder_exclude_adds_the_entity_and_keeps_every_other_byte(hass, config, data, admin):
    _write(config, "configuration.yaml", RECORDER)
    approval, body = await _repair(hass, data, admin, _chatty(), "recorder_exclude", "sensor.power")
    after = _read(config, "configuration.yaml")
    assert after == RECORDER.replace("# keep ten days\n", "# keep ten days\n  exclude:\n    entities:\n      - sensor.power\n")
    assert body["excluded_entity"] == "sensor.power" and body["restart_required"] and body["stored_rows_kept"]
    assert "restart" in body["note"] and "purged" in body["note"]
    diff = approval["diff"]
    assert diff["kind"] == "yaml_diff" and diff["summary_key"] == "diff.health_repair.recorder_exclude"
    assert diff["summary_params"] == {"entity_id": "sensor.power", "file": "configuration.yaml"}
    assert diff["before"] == RECORDER and "sensor.power" in diff["after"]
    record = data.config_recovery.get(body["recovery_id"])
    assert record["phase"] == "verified" and record["before"]["content"] == RECORDER
    (version,) = data.versions.list_for("yaml_config", "configuration.yaml")
    assert version.before["content"] == RECORDER and version.after["content"] == after
    assert version.summary_key == "version.patch.set"
    # The version and the recovery record both put the file back.
    _, outcome, _ = await async_restore_version(version, admin.id, hass, data, side="before")
    assert outcome == "allowed" and _read(config, "configuration.yaml") == RECORDER
    _write(config, "configuration.yaml", after)
    restored, outcome, _ = await async_restore_configuration(body["recovery_id"], "before", admin.id, hass, data)
    assert outcome == "allowed", restored
    assert _read(config, "configuration.yaml") == RECORDER


@pytest.mark.parametrize(("text", "expected"), [
    ("recorder:\n  exclude:\n    entities:\n      - sensor.a\n",
     "recorder:\n  exclude:\n    entities:\n      - sensor.a\n      - sensor.power\n"),
    ("recorder:\n  exclude:\n    domains:\n      - automation\n",
     "recorder:\n  exclude:\n    domains:\n      - automation\n    entities:\n      - sensor.power\n"),
    ("recorder:\n  exclude:\n    entities: [sensor.a]\n",
     "recorder:\n  exclude:\n    entities:\n      - sensor.a\n      - sensor.power\n"),
    ("recorder:\n", "recorder:\n  exclude:\n    entities:\n      - sensor.power\n"),
    ("logger:\n", "logger:\nrecorder:\n  exclude:\n    entities:\n      - sensor.power\n"),
])
async def test_recorder_exclude_creates_only_the_keys_it_needs(hass, config, data, admin, text, expected):
    _write(config, "configuration.yaml", text)
    await _repair(hass, data, admin, _chatty(), "recorder_exclude", "sensor.power")
    assert _read(config, "configuration.yaml") == expected


async def test_recorder_exclude_edits_the_one_file_recorder_loads(hass, config, data, admin):
    _write(config, "configuration.yaml", "default_config:\nrecorder: !include recorder.yaml\n")
    _write(config, "recorder.yaml", "purge_keep_days: 5\n")
    _approval, body = await _repair(hass, data, admin, _chatty(), "recorder_exclude", "sensor.power")
    assert body["file"] == "recorder.yaml"
    assert _read(config, "recorder.yaml") == "purge_keep_days: 5\nexclude:\n  entities:\n    - sensor.power\n"
    assert _read(config, "configuration.yaml") == "default_config:\nrecorder: !include recorder.yaml\n"


@pytest.mark.parametrize("text", [
    "recorder:\n  exclude:\n    entity_globs:\n      - sensor.pow*\n",  # already left out by a glob
    "recorder:\n  exclude:\n    domains: [sensor]\n",  # already left out by its domain
    "recorder:\n  include:\n    entities: [sensor.power]\n",  # the include list keeps it whatever exclude says
    "homeassistant:\n  packages: !include_dir_named packages\n",  # recorder may come from a package
    "recorder: !include_dir_named recorder\n",
    "recorder: !include recorder.yaml\nlogger: !include recorder.yaml\n",  # one file, two keys
    "recorder:\n  exclude: [broken\n",
])
async def test_recorder_exclude_stays_manual_where_it_cannot_edit_exactly(hass, config, data, text):
    _write(config, "configuration.yaml", text)
    _write(config, "recorder.yaml", "purge_keep_days: 5\n")
    finding = await _offered(hass, data, _chatty())
    assert finding.fix is None and finding.manual == "yaml_edit"


async def test_only_the_findings_it_names_are_offered(hass, config, data):
    _write(config, "configuration.yaml", RECORDER)
    other = await _offered(hass, data, _finding("database", "database_large", "system", "db", "yaml_edit"))
    hidden = await _offered(hass, data, _finding("database", "entity_chatty", "entity", "sensor.x", "yaml_edit",
                                                 agent_hidden=True))
    heavy = await _offered(hass, data, _finding("database", "entity_heavy", "entity", "sensor.y", "yaml_edit"))
    assert other.fix is None and hidden.fix is None
    assert heavy.fix == {"kind": "security_recorder_exclude", "tool": HEALTH_SECURITY_FIX_TOOL,
                         "target": "recorder_exclude:sensor.y"} and heavy.manual is None


async def test_a_credential_in_the_file_blocks_the_repair_and_the_finding_says_where(hass, config, data):
    """Phoenix keeps no recovery copy of a file holding a credential, even commented out, so it cannot
    edit it; the finding names the file and the line, so the administrator can clear it."""
    _write(config, "configuration.yaml",
           "default_config:\n\nhomeassistant:\n  name: Home\n#  client_secret: GOCSPX-abcdEFGHijklMNOPqrstUVWX12\n")
    blocked = await _offered(hass, data, _chatty())
    assert blocked.fix is None and blocked.manual == "yaml_edit"
    assert blocked.evidence["repair_blocked"] == {"file": "configuration.yaml", "line": 5}
    # Without the line, the repair is offered and nothing is said to block it.
    _write(config, "configuration.yaml", "default_config:\n\nhomeassistant:\n  name: Home\n")
    offered = await _offered(hass, data, _chatty())
    assert offered.fix is not None and "repair_blocked" not in offered.evidence


# recorder_keep_days ----------------------------------------------------------------------------

LONG = RECORDER.replace("purge_keep_days: 10   # keep ten days", "purge_keep_days: 365   # keep a year")


def _large(days: int = 365) -> Finding:
    return _finding("system", "database_large", "system", "database", "yaml_edit", evidence={"history_days": days})


async def test_recorder_keep_days_sets_the_default_and_keeps_every_other_line(hass, config, data, admin):
    _write(config, "configuration.yaml", LONG)
    approval, body = await _repair(hass, data, admin, _large(), "recorder_keep_days", "10")
    after = _read(config, "configuration.yaml")
    assert [line for line in after.splitlines() if "purge_keep_days" not in line] == \
        [line for line in LONG.splitlines() if "purge_keep_days" not in line]
    assert "  purge_keep_days: 10" in after.splitlines()[4]
    assert body["purge_keep_days"] == 10 and body["previous_days"] == 365 and body["restart_required"]
    assert "restart" in body["note"] and "statistics" in body["note"]
    diff = approval["diff"]
    assert diff["summary_key"] == "diff.health_repair.recorder_keep_days"
    assert diff["summary_params"] == {"days": 10, "previous_days": 365, "file": "configuration.yaml"}


@pytest.mark.parametrize(("text", "days"), [
    (LONG, 10),  # the finding says the default already
    (RECORDER.replace("purge_keep_days: 10   # keep ten days", "auto_purge: true"), 365),  # not written in YAML
    (RECORDER.replace("10   # keep ten days", "!secret keep_days"), 365),  # not a plain number
    (RECORDER.replace("10   # keep ten days", "5"), 365),  # already shorter
    ("homeassistant:\n  packages: !include_dir_named packages\n", 365),  # recorder may come from a package
], ids=["default", "not_in_yaml", "secret", "already_shorter", "package"])
async def test_recorder_keep_days_stays_manual_where_it_does_not_apply(hass, config, data, text, days):
    _write(config, "configuration.yaml", text)
    finding = await _offered(hass, data, _large(days))
    assert finding.fix is None and finding.manual == "yaml_edit"


async def test_a_large_database_with_a_long_history_is_offered_the_shorter_history(hass, config, data):
    _write(config, "configuration.yaml", LONG)
    finding = await _offered(hass, data, _large())
    assert finding.fix == {"kind": "security_recorder_keep_days", "tool": HEALTH_SECURITY_FIX_TOOL,
                           "target": "recorder_keep_days:10"} and finding.manual is None


# core_country, core_currency, core_unit_system ------------------------------------------------

def _ha_repair(translation_key: str) -> Finding:
    return _finding("repairs", "repair_open", "repair", f"homeassistant.{translation_key}", None,
                    params={"domain": "homeassistant", "translation_key": translation_key, "placeholders": {}})


@pytest.mark.parametrize(("time_zone", "expected"), [
    ("Europe/Berlin", "DE"), ("Asia/Bangkok", "TH"), ("UTC", None), ("Etc/UTC", None),
])
async def test_the_country_comes_from_the_time_zone_alone(hass, config, time_zone, expected):
    from custom_components.phoenix_mcp.pro.health_core_settings import proposed
    await hass.config.async_set_time_zone(time_zone)
    assert proposed(hass, "core_country") == expected


@pytest.mark.parametrize(("country", "currency", "expected"), [
    ("DE", "DEM", "EUR"), ("TH", "USD", "THB"), ("DE", "EUR", None), ("PS", "USD", None), (None, "EUR", None),
], ids=["historic", "other", "already", "two_currencies", "no_country"])
async def test_the_currency_is_the_countrys_one_current_currency(hass, config, country, currency, expected):
    from custom_components.phoenix_mcp.pro.health_core_settings import proposed
    hass.config.country, hass.config.currency = country, currency
    assert proposed(hass, "core_currency") == expected


# Home Assistant before 2026.12 has no core configuration update, so these repairs are not offered there;
# test_no_core_setting_is_offered_where_core_has_no_update_for_it covers that case.
_NEEDS_CORE_UPDATE = pytest.mark.skipif(
    not hasattr(config_core, "async_update_config") or not hasattr(config_core, "UPDATE_CONFIG_SCHEMA"),
    reason="this Home Assistant has no config.core.async_update_config",
)


@_NEEDS_CORE_UPDATE
async def test_home_assistants_country_repair_is_offered_the_time_zones_country(hass, config, data):
    await hass.config.async_set_time_zone("Europe/Berlin")
    finding = await _offered(hass, data, _ha_repair("country_not_configured"))
    assert finding.fix == {"kind": "security_core_country", "tool": HEALTH_SECURITY_FIX_TOOL,
                           "target": "core_country:DE"}


async def test_without_one_clear_value_nothing_is_offered(hass, config, data):
    await hass.config.async_set_time_zone("UTC")
    assert (await _offered(hass, data, _ha_repair("country_not_configured"))).fix is None
    other = _finding("repairs", "repair_open", "repair", "zwave_js.x", None,
                     params={"domain": "zwave_js", "translation_key": "country_not_configured", "placeholders": {}})
    assert (await _offered(hass, data, other)).fix is None


@_NEEDS_CORE_UPDATE
async def test_the_country_repair_sets_it_through_core_after_approval(hass, config, data, admin):
    await hass.config.async_set_time_zone("Europe/Berlin")
    hass.config.country = None
    approval, body = await _repair(hass, data, admin, _ha_repair("country_not_configured"), "core_country", "DE")
    assert hass.config.country == "DE" and body["value"] == "DE"
    assert approval["diff"]["summary_key"] == "diff.health_repair.core_country"
    assert approval["diff"]["summary_params"] == {"value": "DE"}


async def test_no_core_setting_is_offered_where_core_has_no_update_for_it(hass, config, data, admin, monkeypatch):
    """Home Assistant before 2026.12 would take the approval and then fail; a YAML setting is still offered."""
    from homeassistant.components.config import core as config_core
    from homeassistant.core_config import ConfigSource
    monkeypatch.delattr(config_core, "async_update_config", raising=False)
    await hass.config.async_set_time_zone("Europe/Berlin")
    hass.config.country = None
    assert (await _offered(hass, data, _ha_repair("country_not_configured"))).fix is None
    hass.config.config_source = ConfigSource.YAML
    _write(config, "configuration.yaml", "homeassistant:\n  name: Home\n")
    assert (await _offered(hass, data, _ha_repair("country_not_configured"))).fix is not None


@_NEEDS_CORE_UPDATE
async def test_the_currency_repair_sets_the_current_one(hass, config, data, admin):
    hass.config.country, hass.config.currency = "HR", "HRK"
    _approval, body = await _repair(hass, data, admin, _ha_repair("historic_currency"), "core_currency", "EUR")
    assert hass.config.currency == "EUR" and body["field"] == "currency"


async def test_the_unit_system_repair_writes_yaml_and_reloads_the_core_configuration(hass, config, data, admin):
    from homeassistant.core_config import ConfigSource
    reloads = []
    hass.services.async_register("homeassistant", "reload_core_config", lambda call: reloads.append(call))
    hass.config.config_source = ConfigSource.YAML
    text = "homeassistant:\n  name: Home\n  unit_system: imperial   # set long ago\n"
    _write(config, "configuration.yaml", text)
    _approval, body = await _repair(hass, data, admin, _ha_repair("imperial_unit_system"), "core_unit_system",
                                    "us_customary")
    after = _read(config, "configuration.yaml")
    assert "unit_system: us_customary" in after and "name: Home" in after and len(reloads) == 1
    assert body["core_config_reloaded"] is True


async def test_the_unit_system_repair_needs_yaml(hass, config, data):
    from homeassistant.core_config import ConfigSource
    hass.config.config_source = ConfigSource.STORAGE
    assert (await _offered(hass, data, _ha_repair("imperial_unit_system"))).fix is None


async def test_queueing_changes_nothing_and_a_file_edited_after_review_refuses(hass, config, data, admin):
    _write(config, "configuration.yaml", RECORDER)
    finding = await _offered(hass, data, _chatty())
    key = await _grant(hass, data, admin, finding)
    _result, outcome, approval = await _queue(hass, data, key, "recorder_exclude", "sensor.power")
    assert outcome == "pending_approval" and _read(config, "configuration.yaml") == RECORDER
    edited = RECORDER.replace("default: info", "default: warning")
    _write(config, "configuration.yaml", edited)
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "invalid_request" and "reviewed" in _text(result)
    assert _read(config, "configuration.yaml") == edited
    assert not data.config_recovery.records() and not data.versions.list_for("yaml_config", "configuration.yaml")


async def test_each_queued_repair_keeps_its_own_review(hass, config, data, admin):
    """The binding travels with each approval: a later Review of the same repair never vouches for an older one."""
    _write(config, "configuration.yaml", RECORDER)
    finding = await _offered(hass, data, _chatty())
    key = await _grant(hass, data, admin, finding)
    _result, _outcome, older = await _queue(hass, data, key, "recorder_exclude", "sensor.power")
    edited = RECORDER.replace("default: info", "default: warning")
    _write(config, "configuration.yaml", edited)
    _result, _outcome, _newer = await _queue(hass, data, key, "recorder_exclude", "sensor.power")
    result, outcome, _ = await _approve(hass, data, key, older)
    assert outcome == "invalid_request" and "reviewed" in _text(result)
    assert _read(config, "configuration.yaml") == edited


async def test_a_repair_that_no_longer_applies_refuses_at_approval(hass, config, data, admin):
    _write(config, "configuration.yaml", RECORDER)
    finding = await _offered(hass, data, _chatty())
    key = await _grant(hass, data, admin, finding)
    _result, _outcome, approval = await _queue(hass, data, key, "recorder_exclude", "sensor.power")
    _write(config, "configuration.yaml", RECORDER.replace("# keep ten days\n", "# keep ten days\n  exclude:\n    entities: [sensor.power]\n"))
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "denied"


async def test_another_key_cannot_reach_the_repair(hass, config, data, admin):
    _write(config, "configuration.yaml", RECORDER)
    other = AccessKeyRecord(id="agent", name="Agent", access_key_hash="x", created_at=utcnow(), created_by="u",
                            permissions=PermissionTree(), pass_through=True, edition_caps={"cap_yaml_write": "allow"})
    _result, outcome, _ = await security_fix.run_security_fix(
        {"action": "recorder_exclude", "target": "sensor.power"}, other, hass, data)
    assert outcome == "denied"
    _result, outcome, _ = await _call_tool(HEALTH_SECURITY_FIX_TOOL, {"action": "recorder_exclude",
                                                                      "target": "sensor.power"}, other, hass, data)
    assert outcome != "pending_approval"
    assert _read(config, "configuration.yaml") == RECORDER and not data.store.get_pending_approvals()


async def test_a_grant_cannot_repair_what_no_open_finding_names(hass, config, data, admin):
    _write(config, "configuration.yaml", RECORDER)
    key = await _grant(hass, data, admin, await _offered(hass, data, _chatty()))
    _result, outcome, approval = await _queue(hass, data, key, "recorder_exclude", "sensor.other")
    assert outcome == "denied" and approval is None


# group_prune -----------------------------------------------------------------------------------

GROUPS = """\
# Downstairs lights
downstairs:
  name: Downstairs
  entities:
    - light.kitchen
    - light.gone  # removed in spring
    - light.hall
    - light.lost
upstairs:
  entities: light.bed, light.vanished
"""


def _group(group_id: str, missing: list[str]) -> Finding:
    return _finding("references", "references_broken", "group", group_id, "yaml_edit",
                    evidence={"missing_entities": missing})


async def test_group_prune_removes_only_the_named_missing_members_and_reloads(hass, config, data, admin):
    await async_setup_component(hass, "group", {})
    _write(config, "configuration.yaml", "group: !include groups.yaml\n")
    _write(config, "groups.yaml", GROUPS)
    for entity_id in ("light.kitchen", "light.hall", "light.bed"):
        hass.states.async_set(entity_id, "on")
    # light.lost is missing but this finding does not name it, so it stays.
    approval, body = await _repair(hass, data, admin, _group("downstairs", ["light.gone"]), "group_prune", "downstairs")
    assert _read(config, "groups.yaml") == GROUPS.replace("    - light.gone  # removed in spring\n", "")
    assert body["removed_members"] == ["light.gone"] and body["reloaded"] is True
    assert approval["diff"]["preview"]["removed"] == ["light.gone"]
    assert hass.states.get("group.downstairs") is not None


async def test_group_prune_rewrites_a_comma_list(hass, config, data, admin):
    _write(config, "configuration.yaml", "group: !include groups.yaml\n")
    _write(config, "groups.yaml", GROUPS)
    hass.states.async_set("light.bed", "on")
    await _repair(hass, data, admin, _group("upstairs", ["light.vanished"]), "group_prune", "upstairs")
    assert _read(config, "groups.yaml") == GROUPS.replace("light.bed, light.vanished", "light.bed")


async def test_group_prune_stays_manual_when_nothing_or_everything_is_missing(hass, config, data):
    _write(config, "configuration.yaml", "group: !include groups.yaml\n")
    _write(config, "groups.yaml", GROUPS)
    registry = er.async_get(hass)
    registry.async_get_or_create("light", "test", "gone", suggested_object_id="gone")
    assert (await _offered(hass, data, _group("downstairs", ["light.gone"]))).fix is None  # back in the registry
    assert (await _offered(hass, data, _group("upstairs", ["light.bed", "light.vanished"]))).fix is None
    assert (await _offered(hass, data, _group("nowhere", ["light.x"]))).fix is None
    with pytest.raises(health_repair_yaml.RepairRefused, match="Every member"):
        await hass.async_add_executor_job(health_repairs.plan_group_prune, hass, "downstairs",
                                          ["light.kitchen", "light.gone", "light.hall", "light.lost"], frozenset())


# customize_prune -------------------------------------------------------------------------------

CUSTOMIZE = """\
homeassistant:
  name: Home
  customize:
    light.porch:
      friendly_name: Porch  # kept
    light.old_lamp:
      icon: mdi:lamp
    sensor.gone_meter:
      hidden: true
"""


def _customize(missing: list[str]) -> Finding:
    return _finding("references", "customize_entity_missing", "system", "customize", "yaml_edit",
                    evidence={"missing_parts": [{"field": "customize", "value": item} for item in missing]})


async def test_customize_prune_removes_only_the_named_gone_entries_and_reloads(hass, config, data, admin):
    await async_setup_component(hass, "homeassistant", {})
    _write(config, "configuration.yaml", CUSTOMIZE)
    hass.states.async_set("light.porch", "on")
    # sensor.gone_meter is gone too, but this finding does not name it, so it stays.
    approval, body = await _repair(hass, data, admin, _customize(["light.old_lamp"]), "customize_prune", "customize")
    assert _read(config, "configuration.yaml") == CUSTOMIZE.replace("    light.old_lamp:\n      icon: mdi:lamp\n", "")
    assert body["removed_entries"] == ["light.old_lamp"] and body["reloaded"] is True
    assert approval["diff"]["preview"]["removed"] == ["light.old_lamp"]


async def test_customize_prune_stays_manual_when_the_entity_is_back_or_customize_is_elsewhere(hass, config, data):
    _write(config, "configuration.yaml", CUSTOMIZE)
    hass.states.async_set("light.old_lamp", "on")
    assert (await _offered(hass, data, _customize(["light.old_lamp"]))).fix is None
    _write(config, "configuration.yaml", "homeassistant:\n  customize: !include customize.yaml\n")
    _write(config, "customize.yaml", "sensor.gone_meter:\n  hidden: true\n")
    assert (await _offered(hass, data, _customize(["sensor.gone_meter"]))).fix is None


# notify_group_prune ----------------------------------------------------------------------------

NOTIFY = """\
notify:
  - platform: group
    name: Family
    services:
      - action: phone
      - action: old_tablet  # sold
      - service: kitchen_speaker
"""


def _notify(missing: list[str]) -> Finding:
    return _finding("references", "notify_group_member_missing", "service", "notify.family", "yaml_edit",
                    evidence={"missing_parts": [{"field": "services", "value": f"notify.{item}"} for item in missing]})


async def test_notify_group_prune_removes_the_named_gone_members_and_reloads_groups(hass, config, data, admin):
    await async_setup_component(hass, "group", {})
    _write(config, "configuration.yaml", NOTIFY)
    hass.services.async_register("notify", "phone", lambda call: None)
    approval, body = await _repair(hass, data, admin, _notify(["old_tablet", "kitchen_speaker"]),
                                   "notify_group_prune", "family")
    assert _read(config, "configuration.yaml") == NOTIFY.replace("      - action: old_tablet  # sold\n", "").replace(
        "      - service: kitchen_speaker\n", "")
    assert body["removed_members"] == ["notify.old_tablet", "notify.kitchen_speaker"]
    assert approval["diff"]["preview"]["kept"] == 1


async def test_notify_group_prune_never_empties_a_group(hass, config, data):
    _write(config, "configuration.yaml", NOTIFY)
    assert (await _offered(hass, data, _notify(["phone", "old_tablet", "kitchen_speaker"]))).fix is None
    with pytest.raises(health_repair_yaml.RepairRefused, match="Every member"):
        await hass.async_add_executor_job(health_repairs.plan_notify_group_prune, hass, "family",
                                          ["notify.phone", "notify.old_tablet", "notify.kitchen_speaker"], frozenset())


# alert_prune -----------------------------------------------------------------------------------

ALERT = """\
alert:
  freezer_door:
    name: Freezer Door
    entity_id: binary_sensor.freezer_door
    state: "on"
    repeat: 30
    notifiers:
      - phone
      - old_tablet  # sold
"""


def _alert(missing: list[str]) -> Finding:
    return _finding("references", "alert_reference_missing", "entity", "alert.freezer_door", "yaml_edit",
                    evidence={"missing_parts": [{"field": "notifiers[1]", "value": item} for item in missing]})


async def test_alert_prune_removes_the_gone_notifier_and_leaves_a_restart_for_health(hass, config, data, admin):
    """Alerts have no reload: the repair asks Health for a restart and re-checks its finding afterwards."""
    _write(config, "configuration.yaml", ALERT)
    hass.states.async_set("binary_sensor.freezer_door", "off")
    hass.services.async_register("notify", "phone", lambda call: None)
    finding = _alert(["notify.old_tablet"])
    approval, body = await _repair(hass, data, admin, finding, "alert_prune", "freezer_door")
    assert _read(config, "configuration.yaml") == ALERT.replace("      - old_tablet  # sold\n", "")
    assert body["removed_notifiers"] == ["notify.old_tablet"] and body["restart_required"] is True
    assert approval["diff"]["preview"]["restart_required"] is True
    assert data.health.restart_pending
    assert data.health_store.recheck_after_restart["refs"] == [finding.seal().ref]


async def test_alert_prune_needs_a_watched_entity_and_a_notifier_left(hass, config, data):
    """A gone watched entity, or every notifier gone, needs a choice: the finding keeps its manual step."""
    _write(config, "configuration.yaml", ALERT)
    assert (await _offered(hass, data, _alert(["notify.old_tablet"]))).fix is None  # the sensor is gone too
    hass.states.async_set("binary_sensor.freezer_door", "off")
    assert (await _offered(hass, data, _alert(["notify.phone", "notify.old_tablet"]))).fix is None
    with pytest.raises(health_repair_yaml.RepairRefused, match="Every notifier"):
        await hass.async_add_executor_job(health_repairs.plan_alert_prune, hass, "freezer_door",
                                          ["notify.phone", "notify.old_tablet"], frozenset(),
                                          frozenset({"binary_sensor.freezer_door"}))
    hass.services.async_register("notify", "old_tablet", lambda call: None)
    assert (await _offered(hass, data, _alert(["notify.old_tablet"]))).fix is None  # it came back


# helper_source_prune ---------------------------------------------------------------------------

HELPERS = """\
sensor:
  - platform: min_max
    name: Shed Highest Temperature
    type: max
    entity_ids:
      - sensor.shed_temperature
      - sensor.shed_old_probe  # broken
  - platform: group
    name: Porch Lights
    unique_id: porch_lights_group
    entities: sensor.porch_a, sensor.porch_gone
  - platform: derivative
    name: Rain Rate
    source: sensor.old_rain_total
"""


def _helper(entity_id: str, missing: list[str]) -> Finding:
    return _finding("references", "helper_source_missing", "entity", entity_id, "yaml_edit",
                    evidence={"missing_parts": [{"field": "entity_ids", "value": item} for item in missing]})


async def test_helper_source_prune_removes_a_gone_source_and_reloads_its_integration(hass, config, data, admin):
    _write(config, "configuration.yaml", HELPERS)
    hass.states.async_set("sensor.shed_temperature", "12")
    hass.states.async_set("sensor.shed_highest_temperature", "12")
    reloads = []
    hass.services.async_register("min_max", "reload", lambda call: reloads.append(call.domain))
    approval, body = await _repair(hass, data, admin, _helper("sensor.shed_highest_temperature", ["sensor.shed_old_probe"]),
                                   "helper_source_prune", "sensor.shed_highest_temperature")
    assert _read(config, "configuration.yaml") == HELPERS.replace("      - sensor.shed_old_probe  # broken\n", "")
    assert body["removed_sources"] == ["sensor.shed_old_probe"] and body["reloaded"] is True
    assert reloads == ["min_max"] and approval["diff"]["preview"]["kept"] == 1


async def test_helper_source_prune_finds_a_registered_helper_by_its_unique_id(hass, config, data):
    """A comma-separated member list is written again whole, without the gone member."""
    _write(config, "configuration.yaml", HELPERS)
    er.async_get(hass).async_get_or_create("sensor", "group", "porch_lights_group", suggested_object_id="porch")
    hass.states.async_set("sensor.porch_a", "1")
    edit = await hass.async_add_executor_job(
        health_repairs.plan_helper_source_prune, hass, "sensor.porch", ("group", "porch_lights_group"),
        ["sensor.porch_gone"], frozenset({"sensor.porch_a"}))
    assert "entities: sensor.porch_a\n" in edit.after and "porch_gone" not in edit.after


async def test_helper_source_prune_leaves_a_single_source_or_every_source_gone_to_a_choice(hass, config, data):
    """With nothing to choose from, the step stays manual; with a sensor to choose, the pick is offered."""
    _write(config, "configuration.yaml", HELPERS)
    hass.states.async_set("sensor.rain_rate", "0")
    assert (await _offered(hass, data, _helper("sensor.rain_rate", ["sensor.old_rain_total"]))).fix is None
    hass.states.async_set("sensor.shed_highest_temperature", "12")
    every = await _offered(hass, data, _helper("sensor.shed_highest_temperature",
                                               ["sensor.shed_temperature", "sensor.shed_old_probe"]))
    assert (every.fix["kind"], every.fix["replaces"]) == ("security_helper_source_replace", "sensor.shed_temperature")
    yaml_only = _finding("references", "helper_source_missing", "yaml_helper", "sensor.min_max:0", "yaml_edit",
                         evidence={"missing_parts": [{"field": "entity_ids", "value": "sensor.shed_old_probe"}]})
    assert (await _offered(hass, data, yaml_only)).fix["kind"] == "security_helper_source_replace"


# alert_entity_replace and helper_source_replace (the administrator picks the replacement) -------

REPLACE = """\
alert:
  freezer_door:
    name: Freezer Door
    entity_id: binary_sensor.freezer_door_old
    state: "on"
    repeat: 30
    notifiers:
      - phone
sensor:
  - platform: derivative
    name: Rain Rate
    source: sensor.old_rain_total
"""


def _alert_gone() -> Finding:
    return _finding("references", "alert_reference_missing", "entity", "alert.freezer_door", "yaml_edit",
                    evidence={"missing_parts": [{"field": "entity_id", "value": "binary_sensor.freezer_door_old"}]})


def _source_gone() -> Finding:
    return _finding("references", "helper_source_missing", "entity", "sensor.rain_rate", "yaml_edit",
                    evidence={"missing_parts": [{"field": "source", "value": "sensor.old_rain_total"}]})


@pytest.fixture
def replace_home(hass, config):
    _write(config, "configuration.yaml", REPLACE)
    for entity_id in ("binary_sensor.freezer_door", "binary_sensor.garage_door", "sensor.rain_total", "sensor.rain_rate"):
        hass.states.async_set(entity_id, "1")


async def _pick(hass, data, admin, finding: Finding, choice: str):
    """The administrator's pick as the Health manager records it from the panel, then the call it queues
    (the manager's own check of the pick is tested in the core: test_health_waiting_fix)."""
    key = await _grant(hass, data, admin, finding)
    ref = finding.seal().ref
    data.health.fix_choices[ref] = choice
    _result, outcome, approval = await _queue(hass, data, key, finding.fix["target"].partition(":")[0], ref)
    return key, ref, outcome, approval


async def test_an_alert_watching_a_gone_entity_offers_the_entities_most_like_it(hass, data, replace_home):
    finding = await _offered(hass, data, _alert_gone())
    assert finding.fix["kind"] == "security_alert_entity_replace" and finding.fix["choose"] is True
    assert finding.fix["choices"][:2] == ["binary_sensor.freezer_door", "binary_sensor.garage_door"]
    assert all(item.startswith("binary_sensor.") for item in finding.fix["choices"])


async def test_the_picked_entity_replaces_the_gone_one_after_approval_and_waits_for_a_restart(
        hass, config, data, admin, replace_home):
    finding = await _offered(hass, data, _alert_gone())
    key, ref, outcome, approval = await _pick(hass, data, admin, finding, "binary_sensor.freezer_door")
    assert outcome == "pending_approval" and "binary_sensor.freezer_door" in json.dumps(approval["diff"])
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "allowed", result
    assert _read(config, "configuration.yaml") == REPLACE.replace("binary_sensor.freezer_door_old", "binary_sensor.freezer_door")
    assert data.health.restart_pending


async def test_without_the_panels_pick_the_repair_refuses(hass, data, admin, replace_home):
    """The agent can queue the repair, never choose it: no call carries a pick, so without the panel's it refuses."""
    finding = await _offered(hass, data, _alert_gone())
    key = await _grant(hass, data, admin, finding)
    result, outcome, _ = await _call_tool(HEALTH_SECURITY_FIX_TOOL, {"action": "alert_entity_replace",
                                                                     "target": finding.seal().ref}, key, hass, data)
    assert outcome != "pending_approval" and "Health panel" in _text(result)


async def test_a_pick_changed_after_review_refuses_the_approved_run(hass, config, data, admin, replace_home):
    finding = await _offered(hass, data, _alert_gone())
    key, ref, _outcome, approval = await _pick(hass, data, admin, finding, "binary_sensor.freezer_door")
    data.health.fix_choices[ref] = "binary_sensor.garage_door"
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome != "allowed" and _read(config, "configuration.yaml") == REPLACE


async def test_a_single_source_helper_reads_the_picked_entity_and_reloads(hass, config, data, admin, replace_home):
    reloads = []
    hass.services.async_register("derivative", "reload", lambda call: reloads.append(call.domain))
    finding = await _offered(hass, data, _source_gone())
    assert finding.fix["kind"] == "security_helper_source_replace" and finding.fix["choices"][0] == "sensor.rain_total"
    assert "sensor.rain_rate" not in finding.fix["choices"]
    key, _ref, _outcome, approval = await _pick(hass, data, admin, finding, "sensor.rain_total")
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "allowed", result
    assert _read(config, "configuration.yaml") == REPLACE.replace("sensor.old_rain_total", "sensor.rain_total")
    assert json.loads(_text(result))["reloaded"] is True and reloads == ["derivative"]


# Each helper Health reads: where it is written, the finding's object, the gone source, and the pick.
EVERY_HELPER = """\
utility_meter:
  daily_water:
    source: sensor.gone_water
    cycle: daily
  tariff_water:
    source: sensor.gone_tariff
    tariffs: [peak, night]
compensation:
  pool_level:
    source: sensor.gone_level
    data_points: [[1.0, 2.0], [2.0, 4.0]]
generic_hygrostat:
  - name: Cellar
    humidifier: switch.gone_humidifier
    target_sensor: sensor.cellar_humidity
sensor:
  - platform: integration
    name: Pump Energy
    source: sensor.gone_power
  - platform: mold_indicator
    name: Attic Mold
    indoor_temp_sensor: sensor.gone_attic
    indoor_humidity_sensor: sensor.attic_humidity
    outdoor_temp_sensor: sensor.gone_attic
binary_sensor:
  - platform: trend
    sensors:
      rising:
        entity_id: sensor.gone_pressure
      falling:
        entity_id: sensor.pressure
  - platform: bayesian
    name: In Bed
    prior: 0.2
    observations:
      - platform: state
        entity_id: binary_sensor.gone_bed
        to_state: "on"
        prob_given_true: 0.9
        prob_given_false: 0.1
climate:
  - platform: generic_thermostat
    name: Study
    heater: switch.gone_heater
    target_sensor: sensor.study_temperature
"""


@pytest.mark.parametrize(("kind", "object_id", "gone", "pick", "platform"), [
    ("entity", "sensor.daily_water", "sensor.gone_water", "sensor.water", "utility_meter"),
    ("yaml_helper", "utility_meter.utility_meter:tariff_water", "sensor.gone_tariff", "sensor.water", "utility_meter"),
    ("yaml_helper", "compensation.compensation:pool_level", "sensor.gone_level", "sensor.level", "compensation"),
    ("entity", "humidifier.cellar", "switch.gone_humidifier", "switch.cellar_dryer", "generic_hygrostat"),
    ("entity", "sensor.pump_energy", "sensor.gone_power", "sensor.pump_power", "integration"),
    ("entity", "sensor.attic_mold", "sensor.gone_attic", "sensor.attic", "mold_indicator"),
    ("yaml_helper", "binary_sensor.trend:0", "sensor.gone_pressure", "sensor.pressure_new", "trend"),
    ("entity", "binary_sensor.in_bed", "binary_sensor.gone_bed", "binary_sensor.bed", "bayesian"),
    ("entity", "climate.study", "switch.gone_heater", "switch.study_heater", "generic_thermostat"),
])
@pytest.mark.parametrize("reloads", [True, False], ids=["reloads", "waits_for_a_restart"])
async def test_every_helper_health_reads_takes_the_picked_source(
        hass, config, data, admin, kind, object_id, gone, pick, platform, reloads):
    """Only the gone entity changes, everywhere the helper reads it. An integration with no reload action leaves
    the change for a restart, which the grant may make only from then on."""
    _write(config, "configuration.yaml", EVERY_HELPER)
    for entity_id in {pick, "sensor.pressure", "sensor.cellar_humidity", "sensor.attic_humidity", "sensor.study_temperature"}:
        hass.states.async_set(entity_id, "1")
    if kind == "entity":
        hass.states.async_set(object_id, "1")
    calls = []
    if reloads:
        hass.services.async_register(platform, "reload", lambda call: calls.append(call.domain))
    finding = await _offered(hass, data, _finding(
        "references", "helper_source_missing", kind, object_id, "yaml_edit",
        evidence={"missing_parts": [{"field": "source", "value": gone}]}))
    assert (finding.fix["kind"], finding.fix["replaces"], finding.fix["restart"]) == (
        "security_helper_source_replace", gone, not reloads)
    key, _ref, outcome, approval = await _pick(hass, data, admin, finding, pick)
    assert outcome == "pending_approval", approval
    assert health_call_refusal(key.health_scope, "restart_ha", {}) is not None
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "allowed", result
    assert _read(config, "configuration.yaml") == EVERY_HELPER.replace(gone, pick)
    assert calls == ([platform] if reloads else []) and data.health.restart_pending is not reloads
    live = data.store.get_access_key_by_id(key.id, include_internal=True)
    assert (health_call_refusal(live.health_scope, "restart_ha", {}) is None) is not reloads


async def test_a_pick_of_another_type_or_a_source_that_came_back_refuses(hass, config, data):
    _write(config, "configuration.yaml", EVERY_HELPER)
    plan = partial(health_repairs.plan_helper_source_replace, hass, "climate.study", None)
    known = frozenset({"sensor.study_temperature", "switch.study_heater", "climate.study"})
    with pytest.raises(health_repair_yaml.RepairRefused, match="another type"):
        await hass.async_add_executor_job(plan, "switch.gone_heater", "sensor.study_temperature", known, frozenset())
    with pytest.raises(health_repair_yaml.RepairRefused, match="exists again"):
        await hass.async_add_executor_job(plan, "switch.gone_heater", "switch.study_heater",
                                          known | {"switch.gone_heater"}, frozenset())
    with pytest.raises(health_repair_yaml.RepairRefused, match="still reads"):
        await hass.async_add_executor_job(plan, "switch.other", "switch.study_heater", known, frozenset())


async def test_two_helpers_that_fit_the_finding_stay_manual(hass, config, data):
    twice = "  - platform: trend\n    sensors:\n      also:\n        entity_id: sensor.gone_pressure\n"
    _write(config, "configuration.yaml", EVERY_HELPER.replace("  - platform: bayesian\n", twice + "  - platform: bayesian\n"))
    hass.states.async_set("sensor.pressure", "1")
    finding = await _offered(hass, data, _finding(
        "references", "helper_source_missing", "yaml_helper", "binary_sensor.trend:0", "yaml_edit",
        evidence={"missing_parts": [{"field": "sensors.rising.entity_id", "value": "sensor.gone_pressure"}]}))
    assert finding.fix is None and finding.manual == "yaml_edit"


# integration_remove ----------------------------------------------------------------------------

def _custom(config: str, domain: str, days: int = 40, **manifest) -> str:
    folder = os.path.join(config, "custom_components", domain)
    _write(config, f"custom_components/{domain}/manifest.json", json.dumps(
        {"domain": domain, "name": domain.replace("_", " ").title(), "version": "0.3.0", "codeowners": [],
         "documentation": "https://example.com", "iot_class": "local_polling", **manifest}))
    _write(config, f"custom_components/{domain}/__init__.py", "")
    _write(config, f"custom_components/{domain}/translations/en.json", "{}")
    then = time.time() - days * 86400
    for root, dirs, files in os.walk(folder):
        for name in [*files, *dirs]:
            os.utime(os.path.join(root, name), (then, then))
    os.utime(folder, (then, then))
    return folder


async def _know(hass, config: str, *domains: str) -> None:
    """Home Assistant's own list of custom integrations, from these folders."""
    hass.data[loader.DATA_CUSTOM_COMPONENTS] = {
        domain: loader.Integration(
            hass, f"custom_components.{domain}", Path(config) / "custom_components" / domain,
            json.loads(_read(config, f"custom_components/{domain}/manifest.json")), set())
        for domain in domains}


def _unused(domain: str = "old_sprinkler") -> Finding:
    return _finding("tidy", "integration_unused", "integration", domain, "remove_unused_integration",
                    params={"unchanged_days": 40})


async def test_integration_remove_deletes_only_that_folder_after_approval(hass, config, data, admin):
    folder, kept = _custom(config, "old_sprinkler"), _custom(config, "new_sprinkler")
    _write(config, "configuration.yaml", "default_config:\n")
    await _know(hass, config, "old_sprinkler", "new_sprinkler")
    finding = await _offered(hass, data, _unused())
    assert finding.fix["kind"] == "security_integration_remove" and finding.manual is None
    key = await _grant(hass, data, admin, finding)
    _result, outcome, approval = await _queue(hass, data, key, "integration_remove", "old_sprinkler")
    assert outcome == "pending_approval" and os.path.isdir(folder)
    preview = approval["diff"]["preview"]
    assert (preview["files"], preview["restorable"], preview["folder"]) == (3, False, "custom_components/old_sprinkler")
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "allowed", result
    assert not os.path.exists(folder) and os.path.isdir(kept) and not data.health.restart_pending


async def test_a_folder_changed_after_review_is_not_deleted(hass, config, data, admin):
    folder = _custom(config, "old_sprinkler")
    _write(config, "configuration.yaml", "default_config:\n")
    await _know(hass, config, "old_sprinkler")
    key = await _grant(hass, data, admin, await _offered(hass, data, _unused()))
    _result, _outcome, approval = await _queue(hass, data, key, "integration_remove", "old_sprinkler")
    path = os.path.join(folder, "__init__.py")
    old = os.stat(path).st_mtime
    _write(config, "custom_components/old_sprinkler/__init__.py", "# mine\n")
    os.utime(path, (old, old))
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome != "allowed", result
    assert os.path.exists(path)


@pytest.mark.parametrize("case", ["yaml", "loaded", "entry", "recent", "dependency", "link", "linked_into", "guardrail", "store"])
async def test_integration_remove_stays_manual_when_the_folder_may_be_needed(hass, config, data, case):
    folder = _custom(config, "old_sprinkler", days=1 if case == "recent" else 40)
    _custom(config, "garden", **({"dependencies": ["old_sprinkler"]} if case == "dependency" else {}))
    _write(config, "configuration.yaml", "old_sprinkler:\n" if case == "yaml" else "default_config:\n")
    if case == "link":
        moved = os.path.join(config, "elsewhere")
        os.rename(folder, moved)
        os.symlink(moved, folder)
    elif case == "linked_into":
        garden = os.path.join(config, "custom_components", "garden")
        os.rename(garden, os.path.join(folder, "garden"))
        os.symlink(os.path.join(folder, "garden"), garden)
        os.utime(folder, (time.time() - 40 * 86400,) * 2)
    await _know(hass, config, "old_sprinkler", "garden")
    if case == "loaded":
        hass.config.components.add("old_sprinkler")
    elif case == "entry":
        MockConfigEntry(domain="old_sprinkler").add_to_hass(hass)
    elif case == "store":
        hass.config.components.add("marketplace")  # set up, but its list cannot be read
    elif case == "guardrail":
        hass.data[DOMAIN] = data
        await data.rules.async_set(hass, "integrations", "old_sprinkler", "read_only")
    finding = await _offered(hass, data, _unused())
    assert finding.fix is None and finding.manual == "remove_unused_integration"
    assert os.path.exists(os.path.join(folder, "manifest.json"))


async def test_an_integration_the_marketplace_installed_is_uninstalled_there(hass, config, data, monkeypatch):
    _custom(config, "old_sprinkler")
    _custom(config, "old_pump")
    _write(config, "configuration.yaml", "default_config:\n")
    await _know(hass, config, "old_sprinkler", "old_pump")
    hass.config.components.add("marketplace")

    async def listed(_hass, command, _payload, **_kwargs):
        assert command == "marketplace/repositories/list"
        return [{"domain": "old_sprinkler", "installed": True}, {"domain": "old_pump", "installed": False}]

    monkeypatch.setattr(integration_remove, "async_ws_command", listed)
    assert (await _offered(hass, data, _unused())).fix is None
    assert (await _offered(hass, data, _unused("old_pump"))).fix["target"] == "integration_remove:old_pump"


# YAML template entries (an agent fix through patch_yaml_config) --------------------------------

TEMPLATES = """\
template:
  - triggers:
      - trigger: time
        at: "06:00:00"
    actions:
      - action: homeassistant.turn_on
        target:
          area_id: herb_garden
    sensor:
      - name: Garden Morning Check
        unique_id: garden_morning_check
        state: "{{ state('sensor.shed_temperature') }}"
"""
_STATE_SPOT = ["template", 0, "sensor", 0, "state"]


def _template_state() -> Finding:
    return _finding("templates", "template_unknown_function", "template", "sensor.garden_morning_check", "yaml_edit",
                    evidence={"spots": [{"path": "config.sensor[0].state", "how": "no_function", "names": ["state"]}]})


def _template_area(spot: str = "config.actions[0].target.area_id") -> Finding:
    return _finding("references", "references_missing_ids", "template", "sensor.garden_morning_check", "yaml_edit",
                    evidence={"refs": [{"path": spot, "kind": "area", "id": "herb_garden"}]})


def _patch(content: str, address: list, expected: str) -> dict:
    return {"file": "configuration.yaml", "address": {"kind": "path", "value": address},
            "change": {"kind": "set", "content": content}, "expected_hash": expected}


async def test_a_yaml_template_finding_offers_an_agent_fix_of_its_own_text(hass, config, data):
    """The text of an entity it makes, yes; a spot in its actions is never the agent's, since what an action names
    it can drive, beyond a Health grant's write scope. So is a spot that is not text, or an unknown entity."""
    _write(config, "configuration.yaml", TEMPLATES)
    finding = await _offered(hass, data, _template_state())
    assert finding.fix == {"kind": "edit_yaml_template", "tool": "patch_yaml_config", "target": "configuration.yaml",
                           "paths": [json.dumps(_STATE_SPOT)], "manual": "yaml_edit"}
    assert finding.manual is None
    assert (await _offered(hass, data, _template_area())).fix is None
    for spot in ("config.actions[0].target.area_id", "config.sensor[0]"):
        text = _finding("templates", "template_unknown_function", "template", "sensor.garden_morning_check", "yaml_edit",
                        evidence={"spots": [{"path": spot}]})
        assert (await _offered(hass, data, text)).fix is None, spot
    other = _finding("templates", "template_unknown_function", "template", "sensor.other", "yaml_edit",
                     evidence={"spots": [{"path": "config.sensor[0].state"}]})
    assert (await _offered(hass, data, other)).fix is None


TEMPLATE_IDS = """\
template:
  - triggers:
      - trigger: state
        entity_id:
          - binary_sensor.gone_door
          - binary_sensor.gate
      - trigger: device
        device_id: gone_device
        domain: light
        type: turned_on
        entity_id: light.gone_lamp
    actions:
      - action: light.turn_on
        target:
          area_id: gone_area
          floor_id: gone_floor
          label_id: [gone_label]
          device_id: gone_speaker
      - if:
          - condition: state
            entity_id: binary_sensor.gone_door
            state: "on"
        then:
          - action: light.turn_on
            target:
              area_id: [gone_area]
    sensor:
      - name: Door Log
        unique_id: door_log
        state: "{{ states('binary_sensor.gone_door') }}"
"""


def _template_gone(kind: str, ident: str) -> Finding:
    entity = {"missing_entities": [ident]}
    return _finding("references", "references_broken" if kind == "entity" else "references_missing_ids", "template",
                    "sensor.door_log", "yaml_edit",
                    evidence=entity if kind == "entity" else {"refs": [{"path": "config", "kind": kind, "id": ident}]})


@pytest.fixture
def template_home(hass, config):
    """A template entry that names something gone of every kind, and a home with one thing of each to pick."""
    _write(config, "configuration.yaml", TEMPLATE_IDS)
    er.async_get(hass).async_get_or_create("sensor", "template", "door_log", suggested_object_id="door_log")
    for entity_id in ("binary_sensor.gate", "binary_sensor.front_door", "sensor.door_log", "light.lamp"):
        hass.states.async_set(entity_id, "on")
    entry = MockConfigEntry(domain="garden")
    entry.add_to_hass(hass)
    area = ar.async_get(hass).async_create("Hallway")
    devices = dr.async_get(hass)
    speaker = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("garden", "speaker")}, name="Speaker")
    devices.async_update_device(speaker.id, area_id=area.id)
    er.async_get(hass).async_get_or_create("switch", "garden", "speaker", config_entry=entry, device_id=speaker.id)
    devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("garden", "empty")}, name="No Entities")
    return {"entity": ("binary_sensor.front_door", "binary_sensor.front_door"), "area": (area.id, "Hallway"),
            "floor": (fr.async_get(hass).async_create("Ground").floor_id, "Ground"),
            "label": (lr.async_get(hass).async_create("Evening").label_id, "Evening"),
            "device": (speaker.id, "Speaker (Hallway)")}


@pytest.mark.parametrize(("kind", "gone", "spots"), [
    ("entity", "binary_sensor.gone_door", 2), ("area", "gone_area", 2), ("floor", "gone_floor", 1),
    ("label", "gone_label", 1), ("device", "gone_speaker", 1)])
async def test_the_picked_replacement_is_written_where_a_template_entry_names_the_gone_one(
        hass, config, data, admin, template_home, kind, gone, spots):
    """Every ID of that kind and value changes, a template that mentions it does not, and templates reload."""
    pick, shown = template_home[kind]
    reloads = []
    hass.services.async_register("template", "reload", lambda call: reloads.append(call.domain))
    finding = await _offered(hass, data, _template_gone(kind, gone))
    assert (finding.fix["kind"], finding.fix["replaces"], finding.fix["restart"]) == (
        "security_template_reference_replace", gone, False)
    assert pick in finding.fix["choices"] and finding.fix.get("choice_names", {}).get(pick, pick) == shown
    assert "No Entities" not in finding.fix.get("choice_names", {}).values()
    key, _ref, outcome, approval = await _pick(hass, data, admin, finding, pick)
    assert outcome == "pending_approval" and approval["diff"]["preview"]["with"] == shown
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "allowed", result
    after = _read(config, "configuration.yaml")
    assert json.loads(_text(result))["spots"] == spots and reloads == ["template"]
    assert load_tagged_lenient(after) == load_tagged_lenient(
        TEMPLATE_IDS.replace(gone, pick).replace(f"states('{pick}')", f"states('{gone}')"))


async def test_the_agent_cannot_pick_a_template_entrys_replacement(hass, config, data, admin, template_home):
    finding = await _offered(hass, data, _template_gone("area", "gone_area"))
    key = await _grant(hass, data, admin, finding)
    result, outcome, _ = await _call_tool(HEALTH_SECURITY_FIX_TOOL, {
        "action": "template_reference_replace", "target": finding.seal().ref}, key, hass, data)
    assert outcome != "pending_approval" and "Health panel" in _text(result)
    assert _read(config, "configuration.yaml") == TEMPLATE_IDS


async def test_an_inline_list_keeps_its_other_items(hass, config, data, template_home):
    """The same list twice over: a template entry's, and a helper's sources once every one is gone."""
    _write(config, "configuration.yaml", TEMPLATE_IDS.replace("area_id: [gone_area]", "area_id: [attic, gone_area, '{{ x }}']"))
    pick, shown = template_home["area"]
    edit = await hass.async_add_executor_job(
        health_repairs.plan_template_reference_replace, hass, "sensor.door_log", "door_log", "area", "gone_area", pick, shown,
        frozenset({pick}))
    actions = load_tagged_lenient(edit.after)["template"][0]["actions"]
    assert actions[1]["then"][0]["target"]["area_id"] == ["attic", pick, "{{ x }}"]
    _write(config, "configuration.yaml", "sensor:\n  - platform: min_max\n    name: Warmest\n"
                                         "    entity_ids: [sensor.gone_1, sensor.gone_2]\n")
    edit = await hass.async_add_executor_job(
        health_repairs.plan_helper_source_replace, hass, "sensor.warmest", None, "sensor.gone_1", "sensor.door_log",
        frozenset({"sensor.door_log"}), frozenset({"min_max"}))
    assert load_tagged_lenient(edit.after)["sensor"][0]["entity_ids"] == ["sensor.door_log", "sensor.gone_2"]


async def test_a_device_triggers_device_and_entity_stay_a_hand_edit(hass, data, template_home):
    """Its type belongs to that device. A finding that names something else too offers that instead."""
    assert (await _offered(hass, data, _template_gone("device", "gone_device"))).fix is None
    assert (await _offered(hass, data, _template_gone("entity", "light.gone_lamp"))).fix is None
    both = _template_gone("device", "gone_device")
    both.evidence["refs"].append({"path": "config", "kind": "area", "id": "gone_area"})
    assert (await _offered(hass, data, both)).fix["replaces"] == "gone_area"


async def test_a_split_device_offers_only_its_parts(hass, data, template_home):
    speaker, _name = template_home["device"]
    finding = _finding("references", "references_split_device", "template", "sensor.door_log", "yaml_edit",
                       evidence={"refs": [{"path": "config", "id": "gone_speaker", "devices": [speaker]}]})
    other = dr.async_get(hass).async_get_or_create(
        config_entry_id=next(iter(hass.config_entries.async_entries("garden"))).entry_id,
        identifiers={("garden", "other")}, name="Another")
    er.async_get(hass).async_get_or_create("switch", "garden", "other", device_id=other.id)
    part_of = health_repairs.device_entry_value
    with patch.object(health_repairs, "device_entry_value", lambda device, name: (
            "gone_speaker" if device.id == speaker and name == "composite_device_id" else part_of(device, name))):
        await _offered(hass, data, finding)
    assert finding.fix["choices"] == [speaker]


async def test_a_health_grant_patches_only_the_template_text_and_templates_reload(hass, config, data, admin):
    """Through the real dispatcher: the read the patch needs, the approved patch, the reload; another spot of
    the same entry, or a value that is not text, is refused before anything is queued."""
    _write(config, "configuration.yaml", TEMPLATES)
    hass.states.async_set("sensor.shed_temperature", "12")
    reloads = []
    hass.services.async_register("template", "reload", lambda call: reloads.append(call.domain))
    key = await _grant(hass, data, admin, await _offered(hass, data, _template_state()))
    read, outcome, _ = await _call_tool("get_yaml_config", {"file": "configuration.yaml"}, key, hass, data)
    assert outcome == "allowed", read
    expected = json.loads(_text(read))["content_hash"]
    fixed = "\"{{ states('sensor.shed_temperature') }}\""
    for refused in (_patch("herb_bed", ["template", 0, "actions", 0, "target", "area_id"], expected),
                    _patch("{action: lock.unlock}", _STATE_SPOT, expected)):
        result, outcome, _ = await _call_tool("patch_yaml_config", refused, key, hass, data)
        assert outcome == "denied" and "own fix" in _text(result), result
    result, outcome, _ = await _call_tool("patch_yaml_config", _patch(fixed, _STATE_SPOT, expected), key, hass, data)
    assert outcome == "pending_approval", result
    approval = data.store.get_pending_approvals()[-1]
    result, outcome, _ = await async_execute_approved_tool("patch_yaml_config", approval["args"], key, hass, data)
    assert outcome == "allowed", result
    assert _read(config, "configuration.yaml") == TEMPLATES.replace("state('sensor", "states('sensor")
    assert json.loads(_text(result))["reloaded"] is True and reloads == ["template"]


# trusted_networks_remove -----------------------------------------------------------------------

CORE = """\
homeassistant:
  name: Home
  auth_providers:
    - type: homeassistant
    # LAN without a password
    - type: trusted_networks
      trusted_networks:
        - 192.168.1.0/24
      allow_bypass_login: true
  time_zone: Europe/Helsinki
"""


@pytest.fixture
async def trusted(hass: HomeAssistant):
    provider = await auth_provider_from_config(hass, hass.auth._store, {
        "type": "trusted_networks", "trusted_networks": ["192.168.1.0/24"]})
    hass.auth._providers[(provider.type, provider.id)] = provider
    yield provider
    hass.auth._providers.pop((provider.type, provider.id), None)


def _trusted(provider_id: str = "") -> Finding:
    return _finding("exposure", "exposure_trusted_networks", "system", f"trusted_networks:{provider_id}", "yaml_edit")


async def test_trusted_networks_remove_drops_that_provider_and_warns(hass, config, data, admin, trusted):
    _write(config, "configuration.yaml", CORE)
    approval, body = await _repair(hass, data, admin, _trusted(), "trusted_networks_remove", "trusted_networks:")
    assert _read(config, "configuration.yaml") == (
        "homeassistant:\n  name: Home\n  auth_providers:\n    - type: homeassistant\n  time_zone: Europe/Helsinki\n")
    preview = approval["diff"]["preview"]
    assert preview["sign_in_asked"] is True and preview["networks"] == ["192.168.1.0/24"]
    assert body["restart_required"] and "asked to sign in" in body["note"]
    # Putting a trusted network back is a protected change, which Phoenix leaves to an administrator's hands.
    restored, outcome, _ = await async_restore_configuration(body["recovery_id"], "before", admin.id, hass, data)
    assert outcome == "invalid_request" and "homeassistant.auth_providers" in _text(restored)


async def test_a_provider_is_named_to_the_agent_without_the_id_someone_chose(hass, config):
    _write(config, "configuration.yaml", CORE.replace("- type: trusted_networks\n", "- type: trusted_networks\n      id: annas_tablet\n"))
    edit = await hass.async_add_executor_job(
        health_repairs.plan_trusted_networks_remove, hass, "trusted_networks:annas_tablet")
    assert edit.result["removed_provider"] == "trusted_networks" and "annas_tablet" not in json.dumps(edit.result)


async def test_the_only_provider_takes_auth_providers_with_it(hass, config, data, admin, trusted):
    text = "homeassistant:\n  name: Home\n  auth_providers:\n    - type: trusted_networks\n      trusted_networks: 192.168.1.0/24\n"
    _write(config, "configuration.yaml", text)
    approval, _body = await _repair(hass, data, admin, _trusted(), "trusted_networks_remove", "trusted_networks:")
    assert _read(config, "configuration.yaml") == "homeassistant:\n  name: Home\n"
    assert approval["diff"]["preview"]["auth_providers_removed"] is True


async def test_trusted_networks_remove_never_leaves_no_password_provider(hass, config, data, trusted):
    text = ("homeassistant:\n  auth_providers:\n    - type: command_line\n      command: /bin/true\n"
            "    - type: trusted_networks\n      trusted_networks: 192.168.1.0/24\n")
    _write(config, "configuration.yaml", text)
    finding = await _offered(hass, data, _trusted())
    assert finding.fix is None and finding.manual == "yaml_edit"
    with pytest.raises(health_repair_yaml.RepairRefused, match="password"):
        await hass.async_add_executor_job(
            health_repairs.plan_trusted_networks_remove, hass, "trusted_networks:")


async def test_trusted_networks_remove_needs_the_running_provider(hass, config, data):
    _write(config, "configuration.yaml", CORE)
    assert (await _offered(hass, data, _trusted())).fix is None


# remote_code_remove ----------------------------------------------------------------------------

FRONTEND = """\
frontend:
  themes: !include_dir_merge_named themes
  extra_module_url:
    - /local/card-mod.js
    - https://cdn.example.com/card.js?v=3  # pinned elsewhere
lovelace:
  mode: yaml
  resources:
    - url: https://cdn.example.com/chart.js
      type: module
    - url: /local/local.js
      type: module
panel_custom:
  - name: my-panel
    sidebar_title: Mine
    module_url: https://panels.example.com/panel.js
"""


async def test_remote_code_remove_removes_one_module_address(hass, config, data, admin):
    hass.data[DATA_EXTRA_MODULE_URL] = SimpleNamespace(urls={"/local/card-mod.js", "https://cdn.example.com/card.js?v=3"})
    _write(config, "configuration.yaml", FRONTEND)
    target = "module:https://cdn.example.com/card.js"
    finding = _finding("core_changes", "frontend_code_remote", "frontend_code", target, "remote_code_yaml")
    _approval, body = await _repair(hass, data, admin, finding, "remote_code_remove", target)
    assert _read(config, "configuration.yaml") == FRONTEND.replace(
        "    - https://cdn.example.com/card.js?v=3  # pinned elsewhere\n", "")
    # The agent may run on a cloud model, so its result never repeats the address.
    assert body["source"] == "module" and body["restart_required"] and "cdn.example.com" not in json.dumps(body)


async def test_remote_code_remove_removes_a_yaml_resource_and_a_panel(hass, config, data, admin, monkeypatch):
    monkeypatch.setattr(health_repairs, "async_lovelace_resources", _resources(
        "yaml", [{"url": "https://cdn.example.com/chart.js", "type": "module"}]))
    hass.data[DATA_PANELS] = {"my-panel": SimpleNamespace(component_name="custom", config={
        "_panel_custom": {"module_url": "https://panels.example.com/panel.js"}})}
    _write(config, "configuration.yaml", FRONTEND)
    resource = "resource:https://cdn.example.com/chart.js"
    await _repair(hass, data, admin, _finding("core_changes", "frontend_code_remote", "frontend_code", resource,
                                              "remote_code_yaml"), "remote_code_remove", resource)
    once = FRONTEND.replace("    - url: https://cdn.example.com/chart.js\n      type: module\n", "")
    assert _read(config, "configuration.yaml") == once
    panel = "panel:https://panels.example.com/panel.js"
    await _repair(hass, data, admin, _finding("core_changes", "frontend_code_remote", "frontend_code", panel,
                                              "remote_code_yaml"), "remote_code_remove", panel)
    assert _read(config, "configuration.yaml") == once.split("panel_custom:")[0]


def _resources(mode: str, items: list[dict]):
    async def read(hass):
        return LovelaceResources(mode, items)
    return read


async def test_remote_code_stays_manual_when_not_written_exactly_once(hass, config, data):
    hass.data[DATA_EXTRA_MODULE_URL] = SimpleNamespace(urls={"https://cdn.example.com/card.js"})
    _write(config, "configuration.yaml", "frontend:\n  extra_module_url:\n    - https://cdn.example.com/card.js\n"
                                         "    - https://cdn.example.com/card.js?v=2\n")
    target = "module:https://cdn.example.com/card.js"
    finding = await _offered(hass, data, _finding("core_changes", "frontend_code_remote", "frontend_code", target,
                                                  "remote_code_yaml"))
    assert finding.fix is None and finding.manual == "remote_code_yaml"
    stored = await _offered(hass, data, _finding("core_changes", "frontend_code_remote", "frontend_code", target,
                                                 "remote_code_resource"))
    assert stored.fix is None


# resource_remove --------------------------------------------------------------------------------

RESOURCES_YAML = """\
lovelace:
  mode: yaml
  resources:
    - url: /local/gone-card.js
      type: module
    - url: /local/weather-card.js
      type: module
"""


async def test_resource_remove_takes_a_yaml_resource_whose_file_is_gone(hass, config, data, admin, monkeypatch):
    monkeypatch.setattr(health_repairs, "async_lovelace_resources", _resources(
        "yaml", [{"url": "/local/gone-card.js", "type": "module"}, {"url": "/local/weather-card.js", "type": "module"}]))
    _write(config, "configuration.yaml", RESOURCES_YAML)
    _write(config, "www/weather-card.js", "x")
    finding = _finding("references", "resource_missing", "resource", "/local/gone-card.js", "yaml_edit",
                       evidence={"url": "/local/gone-card.js"})
    _approval, body = await _repair(hass, data, admin, finding, "resource_remove", "yaml:/local/gone-card.js")
    assert _read(config, "configuration.yaml") == RESOURCES_YAML.replace(
        "    - url: /local/gone-card.js\n      type: module\n", "")
    assert body["restart_required"]
    # The file still there: nothing to remove.
    kept = await _offered(hass, data, _finding("references", "resource_missing", "resource", "/local/weather-card.js",
                                               "yaml_edit", evidence={"url": "/local/weather-card.js"}))
    assert kept.fix is None and kept.manual == "yaml_edit"


@pytest.fixture
async def stored(hass: HomeAssistant, hass_admin_user, config):
    """Storage-mode resources: one card loaded from the store's folder and again from www."""
    assert await async_setup_component(hass, "lovelace", {"lovelace": {}})
    collection = hass.data[LOVELACE_DATA].resources
    await collection.async_create_item({"res_type": "module", "url": "/hacsfiles/button-card/button-card.js"})
    await collection.async_create_item({"res_type": "module", "url": "/local/button-card.js"})
    return collection


async def test_resource_remove_takes_the_stored_copy_outside_the_store(hass, config, data, admin, stored):
    """A duplicate Phoenix did not create is removed only through this repair, after approval; the copy
    the store manages stays."""
    finding = _finding("references", "resource_duplicate", "resource", "duplicate:button-card.js", "remove_resource",
                       evidence={"urls": ["/hacsfiles/button-card/button-card.js", "/local/button-card.js"]})
    offered = await _offered(hass, data, finding)
    assert offered.fix is not None and offered.fix["target"] == "resource_remove:storage:/local/button-card.js"
    finding = _finding("references", "resource_duplicate", "resource", "duplicate:button-card.js", "remove_resource",
                       evidence={"urls": ["/hacsfiles/button-card/button-card.js", "/local/button-card.js"]})
    _approval, body = await _repair(hass, data, admin, finding, "resource_remove", "storage:/local/button-card.js")
    assert body["restart_required"] is False
    assert [item["url"] for item in stored.async_items()] == ["/hacsfiles/button-card/button-card.js"]
    # One copy left, so no duplicate remains to offer a repair for.
    again = await _offered(hass, data, _finding("references", "resource_duplicate", "resource", "duplicate:button-card.js",
                                                "remove_resource", evidence={"urls": ["/hacsfiles/button-card/button-card.js",
                                                                                      "/local/button-card.js"]}))
    assert again.fix is None


def test_of_two_copies_the_one_the_marketplace_updates_stays():
    """The first copy under /local/community/ is rewritten on every update, wherever it is listed."""
    remove = health_repairs._duplicate_to_remove
    community, older = "/local/community/a/a.js?v=1-3.0.0", "/hacsfiles/a/a.js?hacstag=12"
    for other in ("/local/a.js", older, "/local/community/a/a.js?hacstag=12"):
        assert remove([community, other]) == other
    assert remove(["/local/a.js", community]) == "/local/a.js"
    assert remove([older, community]) == older
    assert remove([older, "/hacsfiles/a/a.js?hacstag=13"]) == "/hacsfiles/a/a.js?hacstag=13"
    # Two installed cards that only share a file name: the Marketplace would add either one back.
    assert remove(["/local/community/a/card-x.js", "/local/community/b/card-x.js"]) is None
    assert remove(["/hacsfiles/a/card-x.js", "/local/community/b/card-x.js"]) is None


def test_of_two_copies_the_one_outside_the_store_goes():
    assert health_repairs._duplicate_to_remove(["/hacsfiles/a/a.js", "/local/a.js"]) == "/local/a.js"
    assert health_repairs._duplicate_to_remove(["/local/a.js", "/hacsfiles/a/a.js"]) == "/local/a.js"
    assert health_repairs._duplicate_to_remove(["/local/a.js", "/local/b/a.js"]) == "/local/b/a.js"
    assert health_repairs._duplicate_to_remove(["/local/a.js", "/local/b/a.js", "/local/c/a.js"]) is None


async def test_remote_code_stays_manual_once_home_assistant_no_longer_loads_it(hass, config, data):
    _write(config, "configuration.yaml", FRONTEND)
    target = "module:https://cdn.example.com/card.js"
    finding = await _offered(hass, data, _finding("core_changes", "frontend_code_remote", "frontend_code", target,
                                                  "remote_code_yaml"))
    assert finding.fix is None


# secret_move -----------------------------------------------------------------------------------

API_KEY = "abcdEFGH1234secretvalue"
DB_PASSWORD = "Sup3rS3cretPw"
SECRETS_CONFIG = f"""\
default_config:

notify:
  - name: pushover
    platform: pushover
    api_key: {API_KEY}   # from the Pushover site
recorder:
  db_url: mysql://ha:{DB_PASSWORD}@db.local/ha
  purge_keep_days: 7
"""
SECRETS = "# my secrets\nnotify_pushover_api_key: already-taken\n"


def _secret(target: str) -> Finding:
    problem = "secret_in_url" if target.endswith(":url") else "secret_in_yaml"
    return _finding("secrets", problem, "file", target, "use_secrets")


async def test_secret_move_moves_each_value_under_a_new_name_and_keeps_it_only_in_secrets_yaml(
        hass, config, data, admin, caplog):
    caplog.set_level(logging.DEBUG)
    _write(config, "configuration.yaml", SECRETS_CONFIG)
    _write(config, "secrets.yaml", SECRETS)
    approval, body = await _repair(hass, data, admin, _secret("configuration.yaml"), "secret_move", "configuration.yaml")
    after = SECRETS_CONFIG.replace(API_KEY, "!secret notify_pushover_api_key_2")
    assert _read(config, "configuration.yaml") == after
    assert _read(config, "secrets.yaml") == SECRETS + f"notify_pushover_api_key_2: {API_KEY}\n"
    # The keys and the names made from them are for Review: people choose them.
    assert body["moved"] == 1 and "pushover" not in json.dumps(body)
    assert approval["diff"]["preview"]["keys"] == ["notify.0.api_key"]
    _approval, body = await _repair(hass, data, admin, _secret("configuration.yaml:url"), "secret_move",
                                    "configuration.yaml:url")
    assert _read(config, "configuration.yaml") == after.replace(
        f"mysql://ha:{DB_PASSWORD}@db.local/ha", "!secret recorder_db_url")
    assert _read(config, "secrets.yaml").endswith(f"recorder_db_url: mysql://ha:{DB_PASSWORD}@db.local/ha\n")
    # An API key signs someone in, so even the administrator's Review masks it; nothing the agent
    # reads, logs or Changes keeps it, and the Review names the secret it goes under.
    assert API_KEY not in json.dumps(approval["diff"])
    (version, _second) = data.versions.list_for("yaml_config", "configuration.yaml")
    shown = json.dumps([body, data.config_recovery.records(),
                        [record.__dict__ for record in data.versions.list_for("yaml_config", "configuration.yaml")]],
                       default=str)
    for value in (API_KEY, DB_PASSWORD):
        assert value not in shown and value not in caplog.text and value not in repr(data.audit.mock_calls)
    assert version.before["content"] is None and version.before["withheld"] == "credentials"
    assert approval["diff"]["preview"]["names_added"] == ["notify_pushover_api_key_2"]
    assert not data.config_recovery.records()


async def test_secret_move_creates_secrets_yaml_and_moves_an_included_file(hass, config, data, admin):
    _write(config, "configuration.yaml", "sensor: !include sensors.yaml\n")
    sensors = f"- platform: rest\n  resource: http://x.local\n  password: '{API_KEY}'\n"
    _write(config, "sensors.yaml", sensors)
    _approval, body = await _repair(hass, data, admin, _secret("sensors.yaml"), "secret_move", "sensors.yaml")
    assert _read(config, "sensors.yaml") == sensors.replace(f"'{API_KEY}'", "!secret sensors_rest_password")
    assert _read(config, "secrets.yaml") == f"sensors_rest_password: {API_KEY}\n"
    assert body["file"] == "sensors.yaml"


async def test_a_failed_file_write_puts_secrets_yaml_back(hass, config, data, admin, monkeypatch):
    _write(config, "configuration.yaml", SECRETS_CONFIG)
    _write(config, "secrets.yaml", SECRETS)
    finding = await _offered(hass, data, _secret("configuration.yaml"))
    key = await _grant(hass, data, admin, finding)
    _result, _outcome, approval = await _queue(hass, data, key, "secret_move", "configuration.yaml")

    def refuse(path, text):
        raise WriteError("disk full")  # what Home Assistant's atomic writer raises

    monkeypatch.setattr(health_secret_move, "_write_text", refuse)
    # The core reports the failure as the tool result instead of raising.
    result = await _approve(hass, data, key, approval)
    assert "nothing changed" in _text(result[0])
    assert _read(config, "configuration.yaml") == SECRETS_CONFIG and _read(config, "secrets.yaml") == SECRETS


@pytest.mark.parametrize("text", [
    f"notify:\n  - &pushover\n    api_key: {API_KEY}\nbackup: *pushover\n",  # two places share the value
    'notify:\n  - api_key: "abc\n      def"\n',  # a quoted value over two lines
    "homeassistant:\n  auth_providers:\n    - type: command_line\n      token: abc123def456\n",  # protected key
])
async def test_secret_move_stays_manual_where_a_spot_is_not_exact(hass, config, data, text):
    _write(config, "configuration.yaml", text)
    finding = await _offered(hass, data, _secret("configuration.yaml"))
    assert finding.fix is None and finding.manual == "use_secrets"


async def test_secret_move_refuses_a_secrets_file_changed_after_review(hass, config, data, admin):
    _write(config, "configuration.yaml", SECRETS_CONFIG)
    _write(config, "secrets.yaml", SECRETS)
    finding = await _offered(hass, data, _secret("configuration.yaml"))
    key = await _grant(hass, data, admin, finding)
    _result, _outcome, approval = await _queue(hass, data, key, "secret_move", "configuration.yaml")
    _write(config, "secrets.yaml", SECRETS + "wifi: other\n")
    result, outcome, _ = await _approve(hass, data, key, approval)
    assert outcome == "invalid_request" and _read(config, "configuration.yaml") == SECRETS_CONFIG


# Protected keys: each repair may change only its own -----------------------------------------

async def test_a_repair_may_change_only_the_protected_keys_its_action_names(hass, config):
    text = "http:\n  ip_ban_enabled: false\nhomeassistant:\n  auth_providers:\n    - type: homeassistant\n"
    _write(config, "configuration.yaml", text)
    mount = await hass.async_add_executor_job(health_repair_yaml.locate_domain, hass, "http")
    after = text.replace("false", "true")
    with pytest.raises(health_repair_yaml.RepairRefused, match="http.ip_ban_enabled"):
        health_repair_yaml.check_repair_edit(mount, after)
    with pytest.raises(health_repair_yaml.RepairRefused, match="http.ip_ban_enabled"):
        health_repair_yaml.check_repair_edit(mount, after, frozenset({"homeassistant.auth_providers"}))
    health_repair_yaml.check_repair_edit(mount, after, frozenset({"http.ip_ban_enabled"}))


async def test_an_included_file_is_judged_where_configuration_yaml_loads_it(hass, config):
    _write(config, "configuration.yaml", "frontend: !include frontend.yaml\n")
    _write(config, "frontend.yaml", "extra_module_url:\n  - https://a.example/x.js\n")
    mount = await hass.async_add_executor_job(health_repair_yaml.locate_domain, hass, "frontend")
    assert mount.rel == "frontend.yaml" and mount.prefix == ()
    with pytest.raises(health_repair_yaml.RepairRefused, match="frontend.extra_module_url"):
        health_repair_yaml.check_repair_edit(mount, "extra_module_url: []\n")


# The general YAML tools keep refusing protected keys ------------------------------------------

@pytest.mark.parametrize(("text", "path"), [
    (CORE, ["homeassistant", "auth_providers", 1]),
    (FRONTEND, ["frontend", "extra_module_url", 1]),
    (FRONTEND, ["lovelace", "resources", 0]),
])
async def test_patch_yaml_config_still_refuses_the_protected_spots(hass, config, data, path, text):
    _write(config, "configuration.yaml", text)
    result, outcome, _ = await _call_tool("patch_yaml_config", {
        "address": {"kind": "path", "value": path}, "change": {"kind": "remove"},
        "expected_hash": _file_change_hash(text)}, _yaml_key(), hass, data)
    assert outcome == "invalid_request" and "protected" in _text(result)
    assert _read(config, "configuration.yaml") == text


@_NEEDS_CORE_UPDATE
async def test_a_core_setting_is_not_changed_once_the_request_lost_its_authority(hass):
    from custom_components.phoenix_mcp.pro import health_core_settings as settings
    from custom_components.phoenix_mcp.request_authority import AuthorityChangedError, execution_guard

    def ended():
        raise AuthorityChangedError("ended")

    hass.config.country = "US"
    token = execution_guard.set(ended)
    try:
        with pytest.raises(AuthorityChangedError):
            await settings.CoreChange("core_country", "country", "NL", "US").apply(hass, None, None)
    finally:
        execution_guard.reset(token)
    assert hass.config.country == "US"


@_NEEDS_CORE_UPDATE
async def test_a_core_setting_home_assistant_could_not_save_is_not_called_unchanged(hass):
    from custom_components.phoenix_mcp.pro import health_core_settings as settings

    hass.config.country = "US"
    with patch.object(type(hass.config), "_async_store", side_effect=OSError("disk full")), \
            pytest.raises(HealthRepairFailed) as failed:  # Core cannot: a full disk on demand
        await settings.CoreChange("core_country", "country", "NL", "US").apply(hass, None, None)
    said = json.dumps(failed.value.result[0])
    assert hass.config.country == "NL" and "nothing was changed" not in said and "restart brings the old one" in said
