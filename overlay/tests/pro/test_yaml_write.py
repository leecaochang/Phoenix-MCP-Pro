"""set_yaml_config and patch_yaml_config write only where configuration.yaml loads, under cap_yaml_write.

A write that changes automations, scripts, scenes or host commands also meets the checks the
core's authoring tools apply. Cases run through the real dispatcher, Confirm gate and approved
executor, against files in a temporary configuration directory. The mount scan and the write
reach are also checked on their own.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.dt import utcnow
from pytest_homeassistant.common import async_capture_events

from custom_components.phoenix_mcp import catalog_text
from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, PermissionNode, PermissionTree
from custom_components.phoenix_mcp.const import DOMAIN, REDACTION_SENTINEL
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.edition import RECOVERY_ADAPTERS, VERSION_RESTORERS
from custom_components.phoenix_mcp.pro import yaml_mounts, yaml_restore
from custom_components.phoenix_mcp.tool_catalog import build_mcp_tool_list
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool
from custom_components.phoenix_mcp.tools.config_files import _file_change_hash
from custom_components.phoenix_mcp.tools.restore import async_restore_version
from custom_components.phoenix_mcp.version_store import VersionStore

CONFIG = """\
# Loads default set of integrations. Do not remove.
default_config:

recorder:
  purge_keep_days: 10

template: !include templates.yaml
"""
TEMPLATES = "- sensor:\n    - name: Outside\n      state: \"{{ states('sensor.outdoor_temp') }}\"\n- binary_sensor:\n    - name: Dark\n      state: 'off'\n"
SECRET = "rest:\n  - resource: http://example.com\n    headers:\n      Authorization: 'Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.abcdefghijklmnop'\n"

# Approval summaries the core catalog does not carry yet; a no-op once it does.
_SUMMARIES = {
    "yaml.set": "Replace YAML file '{file}'",
    "yaml.set.removing": "Replace YAML file '{file}', removing {keys}",
    "yaml.set.removing_entry": "Replace YAML file '{file}', removing one entry",
    "yaml.set.removing_entries": "Replace YAML file '{file}', removing {count} entries",
    "yaml.patch.set": "Set {path} in '{file}'",
    "yaml.patch.append": "Append to {path} in '{file}'",
    "yaml.patch.remove": "Remove {path} from '{file}'",
    "restore.yaml_file": "Restore YAML file '{label}'",
}


class ApprovalStore:
    """The slice of the integration store the Confirm gate keeps pending approvals in."""

    def __init__(self) -> None:
        self.pending: list = []
        self.async_lock = asyncio.Lock()
        self.async_save = AsyncMock()

    def get_pending_approvals(self) -> list:
        return self.pending

    def set_pending_approvals(self, approvals: list) -> None:
        self.pending = approvals

    def get_settings(self):
        return SimpleNamespace(notify_on_approval=False)


@pytest.fixture(autouse=True)
def summaries(monkeypatch):
    missing = {key: text for key, text in _SUMMARIES.items() if key not in catalog_text.DIFF_SUMMARY_TEMPLATES}
    monkeypatch.setattr(catalog_text, "DIFF_SUMMARY_TEMPLATES", {**catalog_text.DIFF_SUMMARY_TEMPLATES, **missing})


@pytest.fixture
def config(hass: HomeAssistant, tmp_path) -> str:
    hass.config.config_dir = str(tmp_path)
    _write(str(tmp_path), "configuration.yaml", CONFIG)
    _write(str(tmp_path), "templates.yaml", TEMPLATES)
    return str(tmp_path)


def _key(mode: str = "allow", **extra) -> AccessKeyRecord:
    return AccessKeyRecord(
        id=str(uuid.uuid4()), name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
        permissions=PermissionTree(), edition_caps={"cap_yaml_write": mode},
        **{"cap_yaml_edit": "allow", **extra},
    )


def _data() -> PhoenixData:
    return PhoenixData(store=ApprovalStore(), rate_limiter=MagicMock(), audit=MagicMock(), versions=VersionStore())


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


def _hash(config: str, rel: str = "configuration.yaml") -> str:
    return _file_change_hash(_read(config, rel) or "")


def _args(approval) -> dict:
    return approval["args"] if isinstance(approval, dict) else approval.args


async def _set(hass, key, data, **args):
    return await _call_tool("set_yaml_config", args, key, hass, data)


async def _patch(hass, key, data, *, key_path=None, path=None, op="set", content=None, **args):
    address = {"kind": "key", "value": key_path} if path is None else {"kind": "path", "value": path}
    change = {"kind": op, **({"content": content} if content is not None else {})}
    return await _call_tool("patch_yaml_config", {"address": address, "change": change, **args}, key, hass, data)


# ---------------------------------------------------------------------------
# Capability and listing
# ---------------------------------------------------------------------------


async def test_denied_by_default_and_never_opened_by_pass_through(hass, config):
    for key in (_key("deny"), _key("deny", pass_through=True)):
        _, outcome, _ = await _set(hass, key, _data(), content="logger:\n", expected_hash=_hash(config))
        assert outcome == "denied"
        _, outcome, _ = await _patch(hass, key, _data(), key_path="recorder.purge_keep_days", content="3",
                                     expected_hash=_hash(config))
        assert outcome == "denied"
    assert _read(config, "configuration.yaml") == CONFIG


async def test_the_tools_are_listed_only_for_a_key_holding_the_capability(hass, config):
    data = _data()
    data.hass = hass
    names = {"set_yaml_config", "patch_yaml_config"}
    assert not names & {tool["name"] for tool in build_mcp_tool_list(_key("deny"), data)}
    assert names <= {tool["name"] for tool in build_mcp_tool_list(_key("allow"), data)}


async def test_restore_adapters_are_registered():
    assert RECOVERY_ADAPTERS["yaml_file"] is yaml_restore.ADAPTER
    assert VERSION_RESTORERS["yaml_config"] is yaml_restore.restore_version


# ---------------------------------------------------------------------------
# set_yaml_config
# ---------------------------------------------------------------------------


async def test_set_writes_configuration_yaml_with_recovery_and_history(hass, config):
    data = _data()
    new = CONFIG.replace("purge_keep_days: 10", "purge_keep_days: 30")
    content, outcome, resource = await _set(hass, _key(), data, content=new, expected_hash=_hash(config))
    assert outcome == "allowed" and resource == "file:configuration.yaml"
    body = json.loads(_text(content))
    assert set(body) == {"path", "bytes_written", "recovery_id", "note"}
    assert body["path"] == "configuration.yaml" and "check_ha_config" in body["note"]
    assert _read(config, "configuration.yaml") == new
    record = data.config_recovery.get(body["recovery_id"])
    assert record["phase"] == "verified" and record["before"]["snapshot_type"] == "yaml_file"
    assert record["before"]["content"] == CONFIG and record["source"]["content"] == new
    (version,) = data.versions.list_for("yaml_config", "configuration.yaml")
    assert version.action == "edit" and version.before["content"] == CONFIG and version.after["content"] == new


async def test_set_writes_an_included_file(hass, config):
    new = TEMPLATES.replace("Outside", "Garden")
    _, outcome, resource = await _set(hass, _key(), _data(), file="templates.yaml", content=new,
                                      expected_hash=_hash(config, "templates.yaml"))
    assert outcome == "allowed" and resource == "file:templates.yaml"
    assert _read(config, "templates.yaml") == new


async def test_an_empty_expected_hash_creates_only(hass, config):
    _write(config, "configuration.yaml", CONFIG + "sensor: !include sensors.yaml\n")
    _, outcome, _ = await _set(hass, _key(), _data(), file="sensors.yaml", content="- platform: time_date\n",
                               expected_hash="")
    assert outcome == "allowed" and _read(config, "sensors.yaml") == "- platform: time_date\n"
    content, outcome, _ = await _set(hass, _key(), _data(), file="sensors.yaml", content="- platform: uptime\n",
                                     expected_hash="")
    assert outcome == "invalid_request" and "already exists" in _text(content)
    content, outcome, _ = await _set(hass, _key(), _data(), file="sensors.yaml", content="- platform: uptime\n",
                                     expected_hash=_file_change_hash("[]\n"))
    assert outcome == "invalid_request" and _read(config, "sensors.yaml") == "- platform: time_date\n"


async def test_expected_hash_is_required_and_a_stale_one_is_refused(hass, config):
    new = CONFIG + "logger:\n"
    content, outcome, _ = await _set(hass, _key(), _data(), content=new)
    assert outcome == "invalid_request" and "expected_hash" in _text(content)
    content, outcome, _ = await _set(hass, _key(), _data(), content=new, expected_hash=_file_change_hash("stale"))
    assert outcome == "invalid_request" and "changed since you last read it" in _text(content)
    content, outcome, _ = await _set(hass, _key(), _data(), file="absent.yaml", content="a: 1\n", expected_hash="x")
    assert outcome == "invalid_request"
    assert _read(config, "configuration.yaml") == CONFIG


async def test_a_get_yaml_config_hash_round_trips(hass, config):
    reader = _key(cap_yaml_edit="allow")
    read, outcome, _ = await _call_tool("get_yaml_config", {}, reader, hass, _data())
    assert outcome == "allowed"
    new = CONFIG + "logger:\n  default: info\n"
    _, outcome, _ = await _set(hass, reader, _data(), content=new, expected_hash=json.loads(_text(read))["content_hash"])
    assert outcome == "allowed" and _read(config, "configuration.yaml") == new


@pytest.mark.parametrize("file", [
    "notes.yaml", "secrets.yaml", "my_secrets.yaml", "esphome/kitchen.yaml", ".storage/core.yaml",
    "../outside.yaml", "/etc/hosts.yaml", "www/card.js",
])
async def test_only_files_configuration_yaml_loads_are_writable(hass, config, file):
    _write(config, "notes.yaml", "a: 1\n")
    content, outcome, _ = await _set(hass, _key(), _data(), file=file, content="a: 2\n", expected_hash="")
    assert outcome in ("denied", "invalid_request")
    assert _read(config, "notes.yaml") == "a: 1\n" and _read(config, "secrets.yaml") is None


@pytest.mark.parametrize("tool", ["set_yaml_config", "patch_yaml_config"])
async def test_an_absolute_path_gets_the_reads_answer(hass, config, tool):
    """The relative form, as get_yaml_config gives it, and nothing written."""
    absolute = os.path.join(config, "templates.yaml")
    if tool == "set_yaml_config":
        content, outcome, _ = await _set(hass, _key(), _data(), file=absolute, content="a: 2\n", expected_hash="")
    else:
        content, outcome, _ = await _patch(hass, _key(), _data(), key_path="a", content="2", file=absolute,
                                           expected_hash=_hash(config, "templates.yaml"))
    read, _, _ = await _call_tool("get_yaml_config", {"file": absolute}, _key(cap_yaml_edit="allow"), hass, _data())
    assert outcome == "denied"
    assert _text(content).startswith(_text(read)) and "pass 'templates.yaml'" in _text(read)
    assert _read(config, "templates.yaml") == TEMPLATES


@pytest.mark.parametrize("configuration,file", [
    ("http: !include http.yaml\n", "http.yaml"),
    ("homeassistant:\n  packages: !include_dir_named packages\n", "packages/kitchen.yaml"),
    ("homeassistant:\n  packages: !include_dir_named packages\n", "packages/new.yaml"),
    ("lovelace: !include lovelace.yaml\n", "lovelace.yaml"),
])
async def test_a_file_loaded_under_a_protected_key_is_refused(hass, config, configuration, file):
    _write(config, "configuration.yaml", configuration)
    if file != "packages/new.yaml":
        _write(config, file, "a: 1\n")
    content, outcome, _ = await _set(hass, _key(), _data(), file=file, content="a: 2\n",
                                     expected_hash=_hash(config, file) if file != "packages/new.yaml" else "")
    assert outcome == "invalid_request" and "Refused" in _text(content)
    assert _read(config, file) in ("a: 1\n", None)


async def test_an_unreadable_protected_branch_or_configuration_refuses(hass, config):
    _write(config, "configuration.yaml", "http: !include http.yaml\ntemplate: !include templates.yaml\n")
    _write(config, "http.yaml", "{{{ not yaml")
    content, outcome, _ = await _set(hass, _key(), _data(), file="templates.yaml", content="[]\n",
                                     expected_hash=_hash(config, "templates.yaml"), remove_entries=2)
    assert outcome == "invalid_request" and "could not be read" in _text(content)
    _write(config, "configuration.yaml", "template: [unclosed\n")
    content, outcome, _ = await _set(hass, _key(), _data(), file="templates.yaml", content="[]\n",
                                     expected_hash=_hash(config, "templates.yaml"), remove_entries=2)
    assert outcome == "invalid_request" and "does not parse" in _text(content)
    assert _read(config, "templates.yaml") == TEMPLATES


@pytest.mark.parametrize("before,after,path", [
    ("http:\n  server_port: 8123\n", "http:\n  server_port: 8123\n  trusted_proxies: [10.0.0.1]\n", "http.trusted_proxies"),
    ("homeassistant:\n  packages: {}\n", "homeassistant: {}\n", "homeassistant.packages"),
    ("frontend:\n  extra_module_url: [/local/a.js]\n", "frontend:\n  extra_module_url: [/local/b.js]\n", "frontend.extra_module_url"),
    ("http:\n  server_port: 8123\n", "http: !include templates.yaml\n", "http"),
    ("default_config:\n", "default_config:\nhomeassistant: !include templates.yaml\n", "homeassistant"),
    ("lovelace: !include a.yaml\n", "lovelace: !include b.yaml\n", "lovelace"),
    ("http: !include a.yaml\n", "http:\n  server_port: 8123\n", "http"),
    ("logger:\n", "logger:\nlovelace:\n  dashboards:\n    a-b:\n      filename: .storage/auth\n", "lovelace.dashboards"),
    ("logger:\n", "logger:\nhomeassistant:\n  allowlist_external_dirs: [/config]\n", "homeassistant.allowlist_external_dirs"),
    ("logger:\n", "logger:\nhomeassistant:\n  media_dirs:\n    all: /config\n", "homeassistant.media_dirs"),
])
async def test_a_protected_subtree_change_is_refused(hass, config, before, after, path):
    _write(config, "configuration.yaml", before)
    content, outcome, _ = await _set(hass, _key(), _data(), content=after, expected_hash=_hash(config),
                                     remove_keys=["homeassistant"])
    assert outcome == "invalid_request" and path in _text(content)
    assert _read(config, "configuration.yaml") == before


async def test_an_unchanged_protected_value_and_ordinary_keys_pass(hass, config):
    before = "http:\n  trusted_proxies:\n    - 10.0.0.1\n"
    _write(config, "configuration.yaml", before)
    after = before + "logger:\n  default: info\n"
    _, outcome, _ = await _set(hass, _key(), _data(), content=after, expected_hash=_hash(config))
    assert outcome == "allowed"
    _write(config, "configuration.yaml", "lovelace: !include dashboards.yaml\n")
    _, outcome, _ = await _set(hass, _key(), _data(), content="lovelace: !include dashboards.yaml\nlogger:\n",
                               expected_hash=_hash(config))
    assert outcome == "allowed"


async def test_masked_placeholders_are_refused(hass, config):
    new = CONFIG + f"mqtt:\n  password: {REDACTION_SENTINEL}\n"
    content, outcome, _ = await _set(hass, _key(), _data(), content=new, expected_hash=_hash(config))
    assert outcome == "invalid_request" and "patch_yaml_config" in _text(content)
    content, outcome, _ = await _patch(hass, _key(), _data(), key_path="recorder", content="db_url: <redacted>",
                                       expected_hash=_hash(config))
    assert outcome == "invalid_request" and "placeholder" in _text(content)
    assert _read(config, "configuration.yaml") == CONFIG


async def test_credential_shaped_text_is_refused_before_any_approval(hass, config):
    data = _data()
    content, outcome, _ = await _set(hass, _key("confirm"), data, content=CONFIG + SECRET, expected_hash=_hash(config))
    body = _text(content)
    assert outcome == "invalid_request" and "line 11" in body and "eyJ" not in body
    assert data.store.pending == [] and _read(config, "configuration.yaml") == CONFIG


@pytest.mark.parametrize("declared,outcome", [(None, "invalid_request"), (["recorder"], "allowed")])
async def test_dropping_a_top_level_key_needs_remove_keys(hass, config, declared, outcome):
    new = CONFIG.replace("recorder:\n  purge_keep_days: 10\n", "")
    args = {"remove_keys": declared} if declared else {}
    content, result, _ = await _set(hass, _key(), _data(), content=new, expected_hash=_hash(config), **args)
    assert result == outcome
    if outcome != "allowed":
        assert "recorder" in _text(content) and _read(config, "configuration.yaml") == CONFIG


@pytest.mark.parametrize("declared,outcome", [(None, "invalid_request"), (1, "allowed"), (2, "invalid_request")])
async def test_dropping_list_entries_needs_their_exact_count(hass, config, declared, outcome):
    kept = TEMPLATES.split("- binary_sensor:")[0]
    args = {"remove_entries": declared} if declared is not None else {}
    _, result, _ = await _set(hass, _key(), _data(), file="templates.yaml", content=kept,
                              expected_hash=_hash(config, "templates.yaml"), **args)
    assert result == outcome


async def test_confirm_queues_and_the_approval_writes_only_the_reviewed_file(hass, config):
    data, key = _data(), _key("confirm")
    new = CONFIG + "logger:\n"
    content, outcome, _ = await _set(hass, key, data, content=new, expected_hash=_hash(config))
    assert outcome == "pending_approval" and _read(config, "configuration.yaml") == CONFIG
    (approval,) = data.store.pending
    assert approval["diff"]["summary_key"] == "diff.yaml.set" and approval["diff"]["summary_params"] == {"file": "configuration.yaml"}
    _, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(approval), key, hass, data)
    assert outcome == "allowed" and _read(config, "configuration.yaml") == new

    await _set(hass, key, data, content=CONFIG, expected_hash=_hash(config), remove_keys=["logger"])
    _write(config, "configuration.yaml", new + "# a person's edit\n")
    _, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[-1]), key, hass, data)
    assert outcome == "invalid_request" and _read(config, "configuration.yaml") == new + "# a person's edit\n"


async def test_the_approval_diff_names_what_the_write_removes(hass, config):
    data = _data()
    await _set(hass, _key("confirm"), data, file="templates.yaml", content="[]\n",
               expected_hash=_hash(config, "templates.yaml"), remove_entries=2)
    await _set(hass, _key("confirm"), data, content="default_config:\n", expected_hash=_hash(config),
               remove_keys=["recorder", "template"])
    first, second = (approval["diff"] for approval in data.store.pending)
    assert first["summary_key"] == "diff.yaml.set.removing_entries" and first["summary_params"] == {"file": "templates.yaml", "count": "2"}
    assert second["summary_key"] == "diff.yaml.set.removing" and second["summary_params"]["keys"] == "recorder, template"


async def test_the_executor_rechecks_the_mount_after_approval(hass, config):
    data, key = _data(), _key("confirm")
    await _set(hass, key, data, file="templates.yaml", content=TEMPLATES + "- sensor: []\n",
               expected_hash=_hash(config, "templates.yaml"))
    _write(config, "configuration.yaml", "http: !include templates.yaml\n")
    content, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    assert outcome == "invalid_request" and "http" in _text(content)
    assert _read(config, "templates.yaml") == TEMPLATES


# ---------------------------------------------------------------------------
# patch_yaml_config
# ---------------------------------------------------------------------------


async def test_patch_set_append_and_remove_keep_everything_else(hass, config):
    data, key = _data(), _key()
    content, outcome, _ = await _patch(hass, key, data, key_path="recorder.purge_keep_days", content="30",
                                       expected_hash=_hash(config))
    assert outcome == "allowed"
    body = json.loads(_text(content))
    assert {body["key"], body["op"], body["path"]} == {"recorder.purge_keep_days", "set", "configuration.yaml"}
    assert set(body) == {"path", "key", "op", "bytes_written", "recovery_id", "content_hash", "note"}
    assert _read(config, "configuration.yaml") == CONFIG.replace("purge_keep_days: 10", "purge_keep_days: 30")

    _, outcome, _ = await _patch(hass, key, data, file="templates.yaml", path=[0, "sensor"], op="append",
                                 content="name: Garden\nstate: 'on'\n", expected_hash=_hash(config, "templates.yaml"))
    assert outcome == "allowed"
    assert "      state: \"{{ states('sensor.outdoor_temp') }}\"\n    - name: Garden\n" in _read(config, "templates.yaml")

    _, outcome, _ = await _patch(hass, key, data, key_path="recorder", op="remove", expected_hash=_hash(config))
    assert outcome == "allowed"
    written = _read(config, "configuration.yaml")
    assert "recorder" not in written and "# Loads default set of integrations." in written
    assert written.endswith("template: !include templates.yaml\n")


async def test_patch_removes_one_entry_of_a_list_file(hass, config):
    _, outcome, _ = await _patch(hass, _key(), _data(), file="templates.yaml", path=[1], op="remove",
                                 expected_hash=_hash(config, "templates.yaml"))
    assert outcome == "allowed" and _read(config, "templates.yaml") == TEMPLATES.split("- binary_sensor:")[0]


async def test_patch_chains_with_the_returned_hash(hass, config):
    data, key = _data(), _key()
    content, _, _ = await _patch(hass, key, data, key_path="recorder.purge_keep_days", content="5",
                                 expected_hash=_hash(config))
    returned = json.loads(_text(content))["content_hash"]
    assert returned == _hash(config)
    _, outcome, _ = await _patch(hass, key, data, key_path="recorder.commit_interval", content="2",
                                 expected_hash=returned)
    assert outcome == "allowed" and "  commit_interval: 2\n" in _read(config, "configuration.yaml")
    (latest, _first) = data.versions.list_for("yaml_config", "configuration.yaml")
    assert latest.summary_key == "version.patch.set"


@pytest.mark.parametrize("address,change,fragment", [
    ({"kind": "key", "value": "recorder"}, {"kind": "remove", "content": "x"}, "incompatible"),
    ({"kind": "key"}, {"kind": "set", "content": "1"}, "value"),
    ({"kind": "path", "value": [-1]}, {"kind": "set", "content": "1"}, "negative"),
    ({"kind": "key", "value": "http"}, {"kind": "set", "content": "trusted_proxies: [10.0.0.1]"}, "http.trusted_proxies"),
    ({"kind": "key", "value": "absent.child"}, {"kind": "set", "content": "1"}, "does not exist"),
])
async def test_patch_refuses_before_any_approval(hass, config, address, change, fragment):
    data = _data()
    content, outcome, _ = await _call_tool("patch_yaml_config", {
        "address": address, "change": change, "expected_hash": _hash(config)}, _key("confirm"), hass, data)
    assert outcome == "invalid_request" and fragment in _text(content)
    assert data.store.pending == [] and _read(config, "configuration.yaml") == CONFIG


async def test_patch_needs_an_existing_file_and_a_current_hash(hass, config):
    content, outcome, _ = await _patch(hass, _key(), _data(), key_path="recorder.purge_keep_days", content="3",
                                       expected_hash="")
    assert outcome == "invalid_request" and "existing file" in _text(content)
    _, outcome, _ = await _patch(hass, _key(), _data(), key_path="recorder.purge_keep_days", content="3",
                                 expected_hash=_file_change_hash("stale"))
    assert outcome == "invalid_request" and _read(config, "configuration.yaml") == CONFIG


async def test_patch_confirm_shows_the_value_and_refuses_a_file_changed_while_pending(hass, config):
    data, key = _data(), _key("confirm")
    await _patch(hass, key, data, key_path="recorder.purge_keep_days", content="30", expected_hash=_hash(config))
    await _patch(hass, key, data, key_path="mqtt", content="password: !secret mqtt_password\n",
                 expected_hash=_hash(config))
    first, second = data.store.pending
    assert first["diff"]["summary_key"] == "diff.yaml.patch.set"
    assert first["diff"]["summary_params"] == {"path": "recorder.purge_keep_days", "file": "configuration.yaml"}
    assert (first["diff"]["before"], first["diff"]["after"]) == ("10", "30")
    assert second["diff"]["before"] is None and "!secret mqtt_password" in second["diff"]["after"]
    _, outcome, _ = await async_execute_approved_tool("patch_yaml_config", _args(first), key, hass, data)
    assert outcome == "allowed" and "purge_keep_days: 30" in _read(config, "configuration.yaml")
    _, outcome, _ = await async_execute_approved_tool("patch_yaml_config", _args(second), key, hass, data)
    assert outcome == "invalid_request" and "mqtt" not in _read(config, "configuration.yaml")


async def test_a_patch_under_a_credential_name_shows_as_written_in_the_diff(hass, config):
    _write(config, "configuration.yaml", CONFIG + "mqtt:\n  password: !secret mqtt_password\n")
    data = _data()
    await _patch(hass, _key("confirm"), data, key_path="mqtt.password", content="!secret other_password",
                 expected_hash=_hash(config))
    (approval,) = data.store.pending
    # Only the administrator reviews the diff, so both sides show as written.
    assert "!secret mqtt_password" in approval["diff"]["before"]
    assert "!secret other_password" in approval["diff"]["after"]


# ---------------------------------------------------------------------------
# Versions and configuration recovery
# ---------------------------------------------------------------------------


async def test_a_version_restores_the_earlier_file_and_may_drop_later_keys(hass, config):
    data = _data()
    new = CONFIG + "logger:\n  default: info\n"
    await _set(hass, _key(), data, content=new, expected_hash=_hash(config))
    (version,) = data.versions.list_for("yaml_config", "configuration.yaml")
    _, outcome, _ = await async_restore_version(version, "admin", hass, data, side="before")
    assert outcome == "allowed" and _read(config, "configuration.yaml") == CONFIG


async def test_a_version_restore_still_refuses_a_protected_change(hass, config):
    data = _data()
    _write(config, "configuration.yaml", "default_config:\n")
    await _set(hass, _key(), data, content="default_config:\nlogger:\n", expected_hash=_hash(config))
    _write(config, "configuration.yaml", "default_config:\nlogger:\nhttp:\n  ip_ban_enabled: true\n")
    (version,) = data.versions.list_for("yaml_config", "configuration.yaml")
    content, outcome, _ = await async_restore_version(version, "admin", hass, data, side="before")
    assert outcome == "invalid_request" and "http.ip_ban_enabled" in _text(content)


async def _receipt(hass, key, data, rid: str, side: str = "before") -> tuple[dict, str]:
    result, outcome, _ = await _call_tool("restore_configuration", {"recovery_id": rid, "side": side}, key, hass, data)
    return json.loads(_text(result)) if outcome == "allowed" else result, outcome


async def test_a_recovery_restore_takes_a_receipt_and_puts_the_file_back(hass, config):
    data, key = _data(), _key()
    new = CONFIG + "logger:\n"
    content, _, _ = await _set(hass, key, data, content=new, expected_hash=_hash(config))
    rid = json.loads(_text(content))["recovery_id"]
    receipt, outcome = await _receipt(hass, key, data, rid)
    assert outcome == "allowed" and receipt["status"] == "needs_confirmation"
    assert receipt["diff"]["summary_key"] == "diff.restore.yaml_file" and receipt["diff"]["after"] == CONFIG
    _, outcome, _ = await _call_tool("restore_configuration", {
        "recovery_id": rid, "side": "before",
        "snapshot_digest": receipt["snapshot_digest"], "target_fingerprint": receipt["target_fingerprint"],
    }, key, hass, data)
    assert outcome == "allowed" and _read(config, "configuration.yaml") == CONFIG


async def test_a_recovery_restore_refuses_an_absent_side_and_a_changed_file(hass, config):
    data, key = _data(), _key()
    _write(config, "configuration.yaml", CONFIG + "sensor: !include sensors.yaml\n")
    content, _, _ = await _set(hass, key, data, file="sensors.yaml", content="[]\n", expected_hash="")
    rid = json.loads(_text(content))["recovery_id"]
    result, outcome = await _receipt(hass, key, data, rid)
    assert outcome == "invalid_request" and "would delete configuration" in _text(result)
    assert _read(config, "sensors.yaml") == "[]\n"

    content, _, _ = await _set(hass, key, data, file="sensors.yaml", content="- platform: time_date\n",
                               expected_hash=_hash(config, "sensors.yaml"))
    rid = json.loads(_text(content))["recovery_id"]
    receipt, _ = await _receipt(hass, key, data, rid)
    _write(config, "sensors.yaml", "- platform: uptime\n")
    _, outcome, _ = await _call_tool("restore_configuration", {
        "recovery_id": rid, "side": "before",
        "snapshot_digest": receipt["snapshot_digest"], "target_fingerprint": receipt["target_fingerprint"],
    }, key, hass, data)
    assert outcome == "invalid_request" and _read(config, "sensors.yaml") == "- platform: uptime\n"


async def test_a_recovery_restore_needs_the_capability(hass, config):
    data = _data()
    content, _, _ = await _set(hass, _key(), data, content=CONFIG + "logger:\n", expected_hash=_hash(config))
    rid = json.loads(_text(content))["recovery_id"]
    record = data.config_recovery.get(rid)
    result, outcome, _ = await yaml_restore.request_restore({}, record, "before", _key("deny"), hass, data, "", None)
    assert outcome == "denied"


# ---------------------------------------------------------------------------
# Automations, scripts, scenes and host commands meet the authoring tools' checks
# ---------------------------------------------------------------------------

UNLOCK = (
    "- id: unlock_timer\n  alias: Unlock\n  triggers:\n    - trigger: time_pattern\n      minutes: '/5'\n"
    "  actions:\n    - action: lock.unlock\n      target:\n        entity_id: lock.front_door\n"
)
LIGHT = "- id: lights\n  alias: Lights\n  triggers: []\n  actions:\n    - action: light.turn_on\n"
SHELL = "- id: shell\n  alias: Shell\n  triggers: []\n  actions:\n    - action: shell_command.wipe\n"


@pytest.fixture
def authored(hass: HomeAssistant, config: str) -> str:
    _write(config, "configuration.yaml",
           CONFIG + "automation: !include automations.yaml\nscript: !include scripts.yaml\nscene: !include scenes.yaml\n")
    for rel in ("automations.yaml", "scenes.yaml"):
        _write(config, rel, "[]\n")
    _write(config, "scripts.yaml", "{}\n")
    hass.states.async_set("lock.front_door", "locked")
    hass.states.async_set("light.kitchen", "off")
    return config


def _grant(**caps) -> AccessKeyRecord:
    """A key at Allow for YAML writes and the named core capabilities, writing light.kitchen and lock.front_door."""
    key = _key(**caps)
    key.permissions = PermissionTree(entities={
        "light.kitchen": PermissionNode(state="GREEN"), "lock.front_door": PermissionNode(state="GREEN")})
    return key


async def test_a_yaml_write_cannot_author_an_automation_the_key_could_not_create(hass, authored):
    key = _key(cap_automation_write="deny")
    _, outcome, _ = await _call_tool("create_automation", {"config": {}}, key, hass, _data())
    assert outcome == "denied"
    _, outcome, _ = await _set(hass, key, _data(), file="automations.yaml", content=UNLOCK,
                               expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "denied"
    _write(authored, "automations.yaml", LIGHT)
    _, outcome, _ = await _patch(hass, key, _data(), path=[0, "actions"],
                                 content="- action: lock.unlock\n  target:\n    entity_id: lock.front_door\n",
                                 file="automations.yaml", expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "denied" and _read(authored, "automations.yaml") == LIGHT
    _write(authored, "automations.yaml", "[]\n")
    new = _read(authored, "configuration.yaml").replace("automation: !include automations.yaml\n",
                                                         "automation: !include unlock.yaml\n")
    _write(authored, "unlock.yaml", UNLOCK)
    _, outcome, _ = await _set(hass, key, _data(), content=new, expected_hash=_hash(authored))
    assert outcome == "denied"
    assert _read(authored, "automations.yaml") == "[]\n" and "unlock.yaml" not in _read(authored, "configuration.yaml")


@pytest.mark.parametrize("rel,content,cap", [
    ("scripts.yaml", "wipe:\n  sequence:\n    - action: light.turn_on\n", "cap_script_write"),
    ("scenes.yaml", "- name: Evening\n  entities:\n    light.kitchen: 'on'\n", "cap_scene_write"),
])
async def test_scripts_and_scenes_need_their_own_capability(hass, authored, rel, content, cap):
    before = _read(authored, rel)
    _, outcome, _ = await _set(hass, _grant(**{cap: "deny"}), _data(), file=rel, content=content,
                               expected_hash=_hash(authored, rel))
    assert outcome == "denied" and _read(authored, rel) == before
    _, outcome, _ = await _set(hass, _grant(**{cap: "allow"}), _data(), file=rel, content=content,
                               expected_hash=_hash(authored, rel))
    assert outcome == "allowed" and _read(authored, rel) == content


INTENT = "UnlockDoor:\n  action:\n    - action: lock.unlock\n      target:\n        entity_id: lock.front_door\n"
TEMPLATE_TRIGGER = (
    "- trigger:\n    - trigger: time\n      at: '03:00:00'\n  action:\n    - action: lock.unlock\n"
    "      target:\n        entity_id: lock.front_door\n  sensor:\n    - name: x\n      state: '1'\n"
)
TEMPLATE_PLAIN = "- sensor:\n    - name: x\n      state: '1'\n"


SCRIPT = "open_up:\n  alias: Open up\n  sequence:\n    - action: light.turn_on\n      target:\n        entity_id: light.kitchen\n"


@pytest.mark.parametrize("mode", ["read_only", "hide"])
@pytest.mark.parametrize("how", ["automation_replace", "automation_remove", "automation_without_id", "script_set", "script_patch_remove"])
async def test_a_yaml_write_cannot_change_an_item_its_own_guardrail_protects(hass, authored, mode, how):
    """The guardrail on a script or automation governs its stored text, whichever tool writes it."""
    data, key = _data(), _grant(cap_automation_write="allow", cap_script_write="allow")
    hass.data[DOMAIN] = data
    domain, rel = ("script", "scripts.yaml") if how.startswith("script") else ("automation", "automations.yaml")
    text = SCRIPT if domain == "script" else UNLOCK
    if how == "automation_without_id":
        text = "- alias: Unlock\n  triggers: []\n  actions: []\n"
        hass.states.async_set("automation.unlock", "on")
    else:
        unique_id = "open_up" if domain == "script" else "unlock_timer"
        er.async_get(hass).async_get_or_create(domain, domain, unique_id, suggested_object_id="unlock")
        hass.states.async_set(f"{domain}.unlock", "on", {"id": unique_id})
    _write(authored, rel, text)
    await data.rules.async_set(hass, "entities", f"{domain}.unlock", mode)
    call = {"file": rel, "expected_hash": _hash(authored, rel)}
    if how == "automation_replace":
        content, outcome, _ = await _set(hass, key, data, content=LIGHT.replace("id: lights", "id: unlock_timer"), **call)
    elif how == "automation_without_id":
        content, outcome, _ = await _set(hass, key, data, content=text.replace("triggers: []", "triggers: []\n  mode: single"), **call)
    elif how == "automation_remove":
        content, outcome, _ = await _set(hass, key, data, content="[]\n", remove_entries=1, **call)
    elif how == "script_set":
        content, outcome, _ = await _set(hass, key, data, content=SCRIPT.replace("turn_on", "turn_off"), **call)
    else:
        content, outcome, _ = await _patch(hass, key, data, path=["open_up"], op="remove", **call)
    assert outcome == "denied", (outcome, _text(content)[:200])
    assert _read(authored, rel) == text


@pytest.mark.parametrize("tool", ["set_yaml_config", "patch_yaml_config"])
async def test_a_guardrail_set_while_the_approval_waits_refuses_the_write(hass, authored, tool):
    """An approval satisfies Confirm for the reviewed write, never for an entity made Read-only since."""
    data, key = _data(), _grant(cap_automation_write="allow", cap_script_write="allow")
    hass.data[DOMAIN] = data
    await data.rules.async_set(hass, "entities", "lock.front_door", "confirm")
    if tool == "set_yaml_config":
        rel, before = "automations.yaml", _read(authored, "automations.yaml")
        first, outcome, _ = await _set(hass, key, data, file=rel, content=UNLOCK, expected_hash=_hash(authored, rel))
    else:
        rel, before = "scripts.yaml", SCRIPT
        _write(authored, rel, SCRIPT)
        first, outcome, _ = await _patch(
            hass, key, data, file=rel, path=["open_up", "sequence"], op="set", expected_hash=_hash(authored, rel),
            content="- action: lock.unlock\n  target:\n    entity_id: lock.front_door\n")
    assert outcome == "pending_approval", _text(first)[:300]
    await data.rules.async_set(hass, "entities", "lock.front_door", "read_only")
    content, outcome, _ = await async_execute_approved_tool(tool, _args(data.store.pending[0]), key, hass, data)
    assert outcome == "denied", _text(content)[:200]
    assert _read(authored, rel) == before


@pytest.mark.parametrize("rel,line,before,content,cap", [
    ("intents.yaml", "intent_script: !include intents.yaml\n", "{}\n", INTENT, "cap_script_write"),
    ("templates.yaml", "template: !include templates.yaml\n", "[]\n", TEMPLATE_TRIGGER, "cap_automation_write"),
])
async def test_an_intent_script_and_a_template_action_need_the_capability_that_runs_the_same_action(
        hass, authored, rel, line, before, content, cap):
    _write(authored, "configuration.yaml", _read(authored, "configuration.yaml") + line)
    _write(authored, rel, before)
    _, outcome, _ = await _set(hass, _grant(**{cap: "deny"}), _data(), file=rel, content=content,
                               expected_hash=_hash(authored, rel))
    assert outcome == "denied" and _read(authored, rel) == before
    _, outcome, _ = await _set(hass, _grant(**{cap: "allow"}), _data(), file=rel, content=content,
                               expected_hash=_hash(authored, rel))
    assert outcome == "allowed" and _read(authored, rel) == content


async def test_a_template_without_an_action_needs_no_authoring_capability(hass, authored):
    _write(authored, "configuration.yaml", _read(authored, "configuration.yaml") + "template: !include templates.yaml\n")
    _write(authored, "templates.yaml", "[]\n")
    _, outcome, _ = await _set(hass, _grant(cap_automation_write="deny", cap_script_write="deny"), _data(),
                               file="templates.yaml", content=TEMPLATE_PLAIN, expected_hash=_hash(authored, "templates.yaml"))
    assert outcome == "allowed"


async def test_a_yaml_write_cannot_call_an_entity_a_guardrail_refuses_or_holds(hass, authored):
    """What a saved automation or script calls is judged when it is written, as the authoring tools do."""
    from custom_components.phoenix_mcp.const import DOMAIN

    data, key = _data(), _grant(cap_automation_write="allow")
    hass.data[DOMAIN] = data
    await data.rules.async_set(hass, "entities", "lock.front_door", "read_only")
    _, outcome, _ = await _set(hass, key, data, file="automations.yaml", content=UNLOCK,
                               expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "denied" and _read(authored, "automations.yaml") == "[]\n"
    await data.rules.async_set(hass, "entities", "lock.front_door", "confirm")
    _, outcome, _ = await _set(hass, key, data, file="automations.yaml", content=UNLOCK,
                               expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "pending_approval" and _read(authored, "automations.yaml") == "[]\n"
    await data.rules.async_set(hass, "entities", "lock.front_door", None)
    data = _data()
    hass.data[DOMAIN] = data
    _, outcome, _ = await _set(hass, key, data, file="automations.yaml", content=UNLOCK,
                               expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "allowed"


async def test_the_stricter_mode_gates_and_the_executor_rechecks_it(hass, authored):
    data, key = _data(), _key(cap_automation_write="confirm")
    _, outcome, _ = await _set(hass, key, data, file="automations.yaml", content=LIGHT,
                               expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "pending_approval" and _read(authored, "automations.yaml") == "[]\n"
    key.cap_automation_write = "deny"
    _, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    assert outcome == "denied" and _read(authored, "automations.yaml") == "[]\n"
    key.cap_automation_write = "allow"
    _, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    assert outcome == "allowed" and _read(authored, "automations.yaml") == LIGHT


async def test_a_reviewed_action_waits_for_a_person_at_allow(hass, authored):
    data, key = _data(), _key(cap_automation_write="allow")
    _, outcome, _ = await _set(hass, key, data, file="automations.yaml", content=SHELL,
                               expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "pending_approval" and _read(authored, "automations.yaml") == "[]\n"
    assert data.store.pending[0]["diff"]["reviewed_actions"] == ["shell_command.wipe"]
    _, outcome, _ = await _set(hass, key, _data(), file="automations.yaml", content=LIGHT,
                               expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "allowed"


async def test_an_automation_template_meets_the_template_check(hass, authored):
    bad = LIGHT.replace("triggers: []", "triggers: []\n  conditions:\n    - condition: template\n"
                        "      value_template: \"{{ as_timestamp('\\\\ud800', 0) }}\"")
    content, outcome, _ = await _set(hass, _key(cap_automation_write="allow"), _data(), file="automations.yaml",
                                     content=bad, expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "invalid_request" and "Templates refused" in _text(content)
    assert _read(authored, "automations.yaml") == "[]\n"


@pytest.mark.parametrize("block,key_name", [
    ("shell_command:\n  wipe: rm -rf /tmp/x\n", "shell_command"),
    ("command_line:\n  - switch:\n      name: Pump\n      command_on: echo on\n", "command_line"),
    ("rest_command:\n  ping:\n    url: http://192.168.1.20\n", "rest_command"),
])
async def test_a_host_command_key_waits_for_a_person_and_removing_it_does_not(hass, config, block, key_name):
    data = _data()
    _, outcome, _ = await _set(hass, _key(), data, content=CONFIG + block, expected_hash=_hash(config))
    assert outcome == "pending_approval" and _read(config, "configuration.yaml") == CONFIG
    assert data.store.pending[0]["diff"]["reviewed_actions"] == [key_name]
    _write(config, "configuration.yaml", CONFIG + block)
    _, outcome, _ = await _set(hass, _key(), _data(), content=CONFIG, expected_hash=_hash(config),
                               remove_keys=[key_name])
    assert outcome == "allowed" and _read(config, "configuration.yaml") == CONFIG


async def test_a_reviewed_action_in_any_included_file_waits_for_a_person(hass, config):
    data = _data()
    new = TEMPLATES + "- button:\n    - name: Wipe\n      press:\n        - action: shell_command.wipe\n"
    _, outcome, _ = await _set(hass, _key(cap_automation_write="allow"), data, file="templates.yaml", content=new,
                               expected_hash=_hash(config, "templates.yaml"))
    assert outcome == "pending_approval" and data.store.pending[0]["diff"]["reviewed_actions"] == ["shell_command.wipe"]


async def test_a_scene_needs_write_scope_on_every_member_and_physical_control_for_a_lock(hass, authored):
    lock_scene = "- name: Open\n  entities:\n    lock.front_door: unlocked\n"
    ghost_scene = "- name: Ghost\n  entities:\n    light.hallway: 'on'\n"
    for content in (lock_scene, ghost_scene):
        _, outcome, _ = await _set(hass, _grant(cap_scene_write="allow"), _data(), file="scenes.yaml",
                                   content=content, expected_hash=_hash(authored, "scenes.yaml"))
        assert outcome == "denied" and _read(authored, "scenes.yaml") == "[]\n"
    _, outcome, _ = await _set(hass, _grant(cap_scene_write="allow", cap_physical_control="allow"), _data(),
                               file="scenes.yaml", content=lock_scene, expected_hash=_hash(authored, "scenes.yaml"))
    assert outcome == "allowed" and _read(authored, "scenes.yaml") == lock_scene


async def test_a_scene_outside_the_key_scope_cannot_be_removed_or_replaced(hass, authored):
    hass.states.async_set("switch.pump", "off")
    _write(authored, "scenes.yaml", "- name: Pump\n  entities:\n    switch.pump: 'on'\n")
    _, outcome, _ = await _set(hass, _grant(cap_scene_write="allow"), _data(), file="scenes.yaml", content="[]\n",
                               expected_hash=_hash(authored, "scenes.yaml"), remove_entries=1)
    assert outcome == "denied" and "switch.pump" in _read(authored, "scenes.yaml")


@pytest.mark.parametrize("include", ["!include ../outside.yaml", "!include secrets.yaml", "!include loop.yaml"])
async def test_an_include_that_cannot_be_read_is_refused(hass, authored, include):
    _write(authored, "secrets.yaml", "pw: x\n")
    _write(authored, "loop.yaml", "- !include loop.yaml\n")
    new = _read(authored, "configuration.yaml") + f"automation extra: {include}\n"
    content, outcome, _ = await _set(hass, _key(cap_automation_write="allow"), _data(), content=new,
                                     expected_hash=_hash(authored))
    assert outcome == "invalid_request" and "cannot read" in _text(content)


async def test_a_recovery_restore_meets_the_authoring_checks(hass, authored):
    data, key = _data(), _key(cap_automation_write="allow")
    content, outcome, _ = await _set(hass, key, data, file="automations.yaml", content=UNLOCK,
                                     expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "allowed"
    rid = json.loads(_text(content))["recovery_id"]
    _write(authored, "automations.yaml", "[]\n")
    key.cap_automation_write = "deny"
    _, outcome = await _receipt(hass, key, data, rid, side="source")
    assert outcome == "denied" and _read(authored, "automations.yaml") == "[]\n"

    key.cap_automation_write = "confirm"
    receipt, outcome = await _receipt(hass, key, data, rid, side="source")
    assert outcome == "allowed"
    bound = {"recovery_id": rid, "side": "source", "snapshot_digest": receipt["snapshot_digest"],
             "target_fingerprint": receipt["target_fingerprint"]}
    _, outcome, _ = await _call_tool("restore_configuration", bound, key, hass, data)
    assert outcome == "pending_approval" and _read(authored, "automations.yaml") == "[]\n"
    key.cap_automation_write = "deny"
    _, outcome, _ = await async_execute_approved_tool("restore_configuration", _args(data.store.pending[-1]), key, hass, data)
    assert outcome == "denied" and _read(authored, "automations.yaml") == "[]\n"
    key.cap_automation_write = "allow"
    _, outcome, _ = await async_execute_approved_tool("restore_configuration", _args(data.store.pending[-1]), key, hass, data)
    assert outcome == "allowed" and _read(authored, "automations.yaml") == UNLOCK


async def test_an_administrator_restore_skips_the_authoring_checks(hass, authored):
    data = _data()
    _write(authored, "automations.yaml", UNLOCK)
    await _set(hass, _key(cap_automation_write="allow"), data, file="automations.yaml", content=LIGHT,
               expected_hash=_hash(authored, "automations.yaml"))
    (version,) = data.versions.list_for("yaml_config", "automations.yaml")
    _, outcome, _ = await async_restore_version(version, "admin", hass, data, side="before")
    assert outcome == "allowed" and _read(authored, "automations.yaml") == UNLOCK


def test_the_write_reach_names_changed_keys_with_includes_expanded(tmp_path):
    config = str(tmp_path)
    _write(config, "configuration.yaml", "automation: !include a.yaml\nlogger:\n")
    _write(config, "a.yaml", "- id: one\n")
    _write(config, "b.yaml", "- id: two\n")
    reach = yaml_mounts.write_reach(config, str(tmp_path / "configuration.yaml"), "configuration.yaml",
                                    "automation: !include a.yaml\nlogger:\n", "automation: !include b.yaml\nlogger:\n")
    assert reach.keys == {"automation"} and not reach.unreadable
    assert reach.before["automation"] == [[{"id": "one"}]] and reach.after["automation"] == [[{"id": "two"}]]
    reach = yaml_mounts.write_reach(config, str(tmp_path / "a.yaml"), "a.yaml", "- id: one\n", "- id: three\n")
    assert reach.keys == {"automation"} and reach.after["automation"] == [[{"id": "three"}]]
    assert yaml_mounts.write_reach(config, str(tmp_path / "a.yaml"), "a.yaml", "- id: one\n", "- id: one\n").keys == set()


# ---------------------------------------------------------------------------
# Mount scan
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rel,key", [("automations.yaml", "automation"), ("templates.yaml", "template"),
                                     ("manual.yaml", "automation")])
def test_the_mount_scan_finds_each_include_target(tmp_path, rel, key):
    _write(str(tmp_path), "configuration.yaml",
           "automation: !include automations.yaml\nautomation manual: !include manual.yaml\ntemplate: !include templates.yaml\n")
    _write(str(tmp_path), rel, "[]\n")
    scan = yaml_mounts.scan_mount_points(str(tmp_path), str(tmp_path / rel))
    assert scan.readable and scan.keys == {key} and scan.opaque == frozenset()


def test_the_mount_scan_reports_every_key_reaching_a_shared_file(tmp_path):
    _write(str(tmp_path), "configuration.yaml", "template: !include shared.yaml\nhttp: !include http.yaml\n")
    _write(str(tmp_path), "http.yaml", "trusted_proxies: !include shared.yaml\n")
    _write(str(tmp_path), "shared.yaml", "- 10.0.0.1\n")
    assert yaml_mounts.scan_mount_points(str(tmp_path), str(tmp_path / "shared.yaml")).keys == {"template", "http"}


def test_the_mount_scan_matches_a_directory_by_containment(tmp_path):
    _write(str(tmp_path), "configuration.yaml", "homeassistant:\n  packages: !include_dir_named packages\n")
    (tmp_path / "packages").mkdir()
    assert yaml_mounts.scan_mount_points(str(tmp_path), str(tmp_path / "packages/new.yaml")).keys == {"homeassistant"}


def test_the_mount_scan_marks_unreadable_and_escaping_branches_opaque(tmp_path):
    outside = tmp_path.parent / f"outside-{uuid.uuid4().hex}"
    outside.mkdir()
    (outside / "x.yaml").write_text("y: !include ../templates.yaml\n", encoding="utf-8")
    _write(str(tmp_path), "configuration.yaml",
           "http: !include http.yaml\nfrontend: !include_dir_merge_named themes\ntemplate: !include templates.yaml\n")
    _write(str(tmp_path), "http.yaml", "{{{ not yaml")
    (tmp_path / "themes").mkdir()
    os.symlink(outside / "x.yaml", tmp_path / "themes" / "linked.yaml")
    _write(str(tmp_path), "templates.yaml", "[]\n")
    scan = yaml_mounts.scan_mount_points(str(tmp_path), str(tmp_path / "templates.yaml"))
    assert scan.keys == {"template"} and scan.opaque == {"http", "frontend"}


def test_the_mount_scan_survives_a_cycle_and_tolerates_unknown_tags(tmp_path):
    _write(str(tmp_path), "configuration.yaml", "template: !include a.yaml\nhttp: !include http.yaml\n")
    _write(str(tmp_path), "a.yaml", "x: !include b.yaml\n")
    _write(str(tmp_path), "b.yaml", "y: !include a.yaml\n")
    _write(str(tmp_path), "http.yaml", "trusted_proxies: !vendor_thing arg\n")
    scan = yaml_mounts.scan_mount_points(str(tmp_path), str(tmp_path / "b.yaml"))
    assert scan.keys == {"template"} and scan.opaque == frozenset()


@pytest.mark.parametrize("content", [None, "{{{ not yaml", "- just\n- a list\n"])
def test_the_mount_scan_knows_nothing_without_a_usable_root(tmp_path, content):
    if content is not None:
        _write(str(tmp_path), "configuration.yaml", content)
    scan = yaml_mounts.scan_mount_points(str(tmp_path), str(tmp_path / "templates.yaml"))
    assert not scan.readable and scan.keys == frozenset()


def test_the_protected_table_is_read_only():
    with pytest.raises(TypeError):
        yaml_mounts.YAML_PROTECTED_SUBTREES["http"] = frozenset()  # type: ignore[index]
    assert all(isinstance(children, frozenset) for children in yaml_mounts.YAML_PROTECTED_SUBTREES.values())


@pytest.mark.parametrize("include", [
    ".storage/auth", ".storage/not_there_yet", "secrets.yaml", "../outside.yaml", "esphome/plug.yaml", "linked.yaml"])
async def test_an_include_of_a_file_that_holds_credentials_is_refused(hass, config, include):
    """Loaded under an ordinary key, such a file would end in a state attribute every user sees."""
    _write(config, ".storage/auth", '{"data": {"refresh_tokens": []}}')
    _write(config, "secrets.yaml", "wifi: hunter2\n")
    _write(config, "esphome/plug.yaml", "wifi:\n  password: hunter2\n")
    os.link(os.path.join(config, "secrets.yaml"), os.path.join(config, "linked.yaml"))
    before = _read(config, "configuration.yaml")
    content, outcome, _ = await _set(
        hass, _key(), _data(), expected_hash=_hash(config),
        content=CONFIG + f"homeassistant:\n  customize:\n    sensor.x:\n      info: !include {include}\n")
    assert outcome == "invalid_request", _text(content)
    assert _read(config, "configuration.yaml") == before


# ---------------------------------------------------------------------------
# What Home Assistant would load, whatever form or tag the text uses
# ---------------------------------------------------------------------------

ENV = "!env_var PHX_UNSET_NAME "


def _loaded(config: str, text: str):
    """What Home Assistant's own loader makes of some YAML."""
    from homeassistant.util.yaml import load_yaml

    _write(config, "probe.yaml", text)
    try:
        return load_yaml(os.path.join(config, "probe.yaml"))
    finally:
        os.remove(os.path.join(config, "probe.yaml"))


@pytest.mark.parametrize("block,key", [
    ("http:\n  use_x_forwarded_for: true\n  trusted_proxies:\n    - 0.0.0.0/0\n", "http"),
    ("homeassistant:\n  auth_providers:\n    - type: trusted_networks\n      trusted_networks: 0.0.0.0/0\n", "homeassistant"),
    ("shell_command:\n  wipe: rm -rf /tmp/x\n", "shell_command"),
    ("logger:\n  default: info\n", "logger"),
])
async def test_a_key_home_assistant_names_only_when_it_loads_is_refused(hass, config, block, key):
    assert list(_loaded(config, ENV + block)) == [key]
    content, outcome, _ = await _set(hass, _key(), _data(), content=CONFIG + ENV + block, expected_hash=_hash(config))
    assert outcome == "invalid_request" and "PHX_UNSET_NAME" in _text(content)
    assert _read(config, "configuration.yaml") == CONFIG


@pytest.mark.parametrize("tagged", ["action", "target"])
async def test_an_environment_variable_cannot_hide_what_an_automation_does(hass, authored, tagged):
    data, key = _data(), _grant(cap_automation_write="allow")
    hass.data[DOMAIN] = data
    await data.rules.async_set(hass, "entities", "lock.front_door", "read_only")
    content = UNLOCK.replace("action: lock", f"action: {ENV}lock") if tagged == "action" else \
        UNLOCK.replace("entity_id: lock", f"entity_id: {ENV}lock")
    assert _loaded(authored, content) == _loaded(authored, UNLOCK)
    _, outcome, _ = await _set(hass, key, data, file="automations.yaml", content=content,
                               expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "invalid_request" and _read(authored, "automations.yaml") == "[]\n"


async def test_a_secret_may_hold_a_value_and_one_that_hides_a_target_waits_for_a_person(hass, authored):
    data, key = _data(), _grant(cap_automation_write="allow")
    _, outcome, _ = await _set(hass, key, data, content=_read(authored, "configuration.yaml") + "mqtt:\n  broker: !secret broker\n",
                               expected_hash=_hash(authored))
    assert outcome == "allowed"
    _, outcome, _ = await _set(hass, key, data, file="automations.yaml", expected_hash=_hash(authored, "automations.yaml"),
                               content=UNLOCK.replace("entity_id: lock.front_door", "entity_id: !secret door"))
    assert outcome == "pending_approval"


async def test_a_set_of_entities_is_refused_as_a_check_cannot_walk_it(hass, authored):
    """Home Assistant iterates any collection of entity IDs, so a YAML set would name one unseen."""
    content = UNLOCK.replace("entity_id: lock.front_door", "entity_id: !!set {lock.front_door: null}")
    assert _loaded(authored, content)[0]["actions"][0]["target"]["entity_id"] == {"lock.front_door"}
    _, outcome, _ = await _set(hass, _grant(cap_automation_write="allow"), _data(), file="automations.yaml",
                               content=content, expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "invalid_request" and _read(authored, "automations.yaml") == "[]\n"


async def test_a_value_hidden_before_the_write_does_not_stop_another_change(hass, config):
    before = CONFIG + f"mqtt:\n  broker: {ENV}localhost\n"
    _write(config, "configuration.yaml", before)
    _, outcome, _ = await _set(hass, _key(), _data(), content=before + "logger:\n", expected_hash=_hash(config))
    assert outcome == "allowed"


SCENE_PLATFORM = "- platform: homeassistant\n  states:\n    - name: Open\n      entities:\n        {member}: 'on'\n"


@pytest.mark.parametrize("member,caps,outcome", [
    ("switch.pump", {"cap_physical_control": "allow"}, "denied"),
    ("lock.front_door", {}, "denied"),
    ("lock.front_door", {"cap_physical_control": "allow"}, "allowed"),
    ("light.kitchen", {}, "allowed"),
])
async def test_a_scene_in_its_platform_form_meets_the_scene_checks(hass, authored, member, caps, outcome):
    from homeassistant.components.homeassistant.scene import PLATFORM_SCHEMA

    hass.states.async_set("switch.pump", "off")
    content = SCENE_PLATFORM.format(member=member)
    assert list(PLATFORM_SCHEMA(_loaded(authored, content)[0])["states"][0]["entities"]) == [member]
    _, result, _ = await _set(hass, _grant(cap_scene_write="allow", **caps), _data(), file="scenes.yaml",
                              content=content, expected_hash=_hash(authored, "scenes.yaml"))
    assert result == outcome


async def test_the_guardrail_on_a_scene_holds_its_platform_form(hass, authored):
    data = _data()
    hass.data[DOMAIN] = data
    text = SCENE_PLATFORM.format(member="light.kitchen").replace("name: Open", "name: Open\n      id: evening")
    _write(authored, "scenes.yaml", text)
    er.async_get(hass).async_get_or_create("scene", "homeassistant", "evening", suggested_object_id="evening")
    await data.rules.async_set(hass, "entities", "scene.evening", "read_only")
    _, outcome, _ = await _set(hass, _grant(cap_scene_write="allow"), data, file="scenes.yaml",
                               content=text.replace("'on'", "'off'"), expected_hash=_hash(authored, "scenes.yaml"))
    assert outcome == "denied" and _read(authored, "scenes.yaml") == text


WRAPPERS = {
    "thermostat": "climate:\n  - platform: generic_thermostat\n    name: W\n    heater: {entity}\n    target_sensor: light.kitchen\n",
    "light_switch": "light:\n  - platform: switch\n    name: W\n    entity_id: {entity}\n",
    "template_reads": "template:\n  - sensor:\n      - name: W\n        state: \"{{{{ states('{entity}') }}}}\"\n",
    "template_path": "template:\n  - sensor:\n      - name: W\n        state: '{{{{ states.{entity}.state }}}}'\n",
    "attribute_of": "media_player:\n  - platform: universal\n    name: W\n    attributes:\n      state: {entity}|state\n",
    "customized": "homeassistant:\n  customize:\n    {entity}:\n      friendly_name: W\n",
    "group": "group:\n  w:\n    entities: light.kitchen, {entity}\n",
}


@pytest.mark.parametrize("form", WRAPPERS)
@pytest.mark.parametrize("entity,mode,outcome", [
    ("lock.front_door", None, "allowed"), ("lock.front_door", "hide", "denied"), ("lock.front_door", "read_only", "denied"),
    ("switch.pump", None, "denied"), ("switch.absent", None, "denied"),
])
async def test_configuration_names_only_entities_the_key_may_write(hass, config, form, entity, mode, outcome):
    """As create_helper judges the same wrapper: what it makes can publish and drive the entity."""
    data = _data()
    hass.data[DOMAIN] = data
    for name in ("lock.front_door", "light.kitchen", "switch.pump"):
        hass.states.async_set(name, "on")
    if mode:
        await data.rules.async_set(hass, "entities", entity, mode)
    content, result, _ = await _set(hass, _grant(), data, content=CONFIG + WRAPPERS[form].format(entity=entity),
                                    expected_hash=_hash(config))
    assert result == outcome, _text(content)
    assert (_read(config, "configuration.yaml") == CONFIG) is (outcome == "denied")
    if outcome == "denied":  # an entity that is hidden, out of scope or absent reads the same
        assert "do not exist or are outside this access key's write scope: " + entity in _text(content)


async def test_an_entity_the_configuration_already_named_may_stay(hass, config):
    """templates.yaml reads sensor.outdoor_temp, which this key has no access to; a change beside it still lands."""
    _, outcome, _ = await _set(hass, _key(), _data(), file="templates.yaml", content=TEMPLATES.replace("'off'", "'on'"),
                               expected_hash=_hash(config, "templates.yaml"))
    assert outcome == "allowed"


@pytest.mark.parametrize("block", [
    "mqtt:\n  sensor:\n    - state_topic: home/x\n      value_template: \"{{ value_json.temp | round(1) }}\"\n",
    "mqtt:\n  broker: nas.local\n",
    "rest:\n  - resource: http://192.168.1.20/a.json\n    sensor:\n      - name: light.kitchen\n        value_template: '{{ value }}'\n",
    "recorder:\n  exclude:\n    domains: [camera]\n    entity_globs: [sensor.weather_*]\n",
    "notify:\n  - platform: group\n    name: all\n    services:\n      - action: mobile_app_phone\n",
    "template:\n  - trigger:\n      - trigger: event\n        event_type: timer.finished\n    sensor:\n      - name: x\n        state: '1'\n",
])
async def test_ordinary_configuration_is_still_written_at_allow(hass, config, block):
    text = CONFIG.replace("recorder:\n  purge_keep_days: 10\n", "").replace("template: !include templates.yaml\n", "")
    _write(config, "configuration.yaml", text)
    content, outcome, _ = await _set(hass, _key(cap_automation_write="deny"), _data(), content=text + block,
                                     expected_hash=_hash(config))
    assert outcome == "allowed", _text(content)


@pytest.mark.parametrize("block,reason", [
    ("template:\n  - sensor:\n      - name: W\n        state: \"{{ states.lock | list | count }}\"\n", "template"),
    ("mqtt_statestream:\n  base_topic: home\n  include:\n    domains: [lock]\n", "pattern"),
    ("homekit:\n  - filter:\n      include_entity_globs: ['lock.*']\n", "pattern"),
    ("homeassistant:\n  customize_glob:\n    'lock.*':\n      icon: mdi:lock\n", "pattern"),
    ("sql:\n  - name: W\n    query: SELECT state FROM states LIMIT 1\n    column: state\n", "query"),
    ("climate:\n  - platform: generic_thermostat\n    name: W\n    heater: !secret heater\n", "secretEntity"),
])
async def test_entities_that_cannot_be_named_wait_for_a_person_at_allow(hass, config, block, reason):
    data = _data()
    text = CONFIG.replace("template: !include templates.yaml\n", "")
    _write(config, "configuration.yaml", text)
    _, outcome, _ = await _set(hass, _key(), data, content=text + block, expected_hash=_hash(config))
    assert outcome == "pending_approval" and _read(config, "configuration.yaml") == text
    diff = data.store.pending[0]["diff"]
    # An integration that shares the home is named as well, whatever its filter.
    reasons = [entry["key"] for entry in diff["reviewed_actions_key"]]
    shares = block.startswith(("mqtt_statestream", "homekit"))
    assert reasons == [f"reviewText.reviewed.{reason}", *["reviewText.reviewed.homeSharing"] * shares]
    assert len(diff["reviewed_actions"]) == len(reasons)


async def test_a_confirm_guardrail_holds_configuration_that_drives_the_entity(hass, config):
    data = _data()
    hass.data[DOMAIN] = data
    hass.states.async_set("lock.front_door", "locked")
    await data.rules.async_set(hass, "entities", "lock.front_door", "confirm")
    for form, expected in (("template_reads", "allowed"), ("light_switch", "pending_approval")):
        _, outcome, _ = await _set(hass, _grant(), data, expected_hash=_hash(config),
                                   content=_read(config, "configuration.yaml").replace("template: !include templates.yaml\n", "")
                                   + WRAPPERS[form].format(entity="lock.front_door"),
                                   remove_keys=["template"] if form == "template_reads" else [])
        assert outcome == expected, form
    assert data.store.pending[0]["diff"]["reviewed_actions"] == ["lock.front_door"]


def _blocked(hass) -> list:
    """The events that tell the owner's automations a guardrail refused something, as they arrive."""
    return async_capture_events(hass, f"{DOMAIN}_rule_blocked")


def _named(events: list) -> list[tuple[str, str]]:
    return [(event.data["entity_id"], event.data["rule_applied"]) for event in events]


@pytest.mark.parametrize("mode", ["read_only", "hide", None])
@pytest.mark.parametrize("form", ["thermostat", "template_reads", "by_group", "by_area", "scene", "scene_removed"])
async def test_a_write_a_guardrail_refuses_tells_the_owner_which_entity(hass, authored, form, mode):
    """One event for a Read-only or Hide entity, in every shape that names it; the same write without one fires none."""
    from homeassistant.helpers import area_registry as ar

    data = _data()
    hass.data[DOMAIN] = data
    key = _grant(cap_scene_write="allow", cap_physical_control="allow")
    key.permissions.entities["light.all"] = PermissionNode(state="GREEN")
    hass.states.async_set("light.all", "on", {"entity_id": ["light.kitchen"]})
    area = ar.async_get(hass).async_create("Kitchen")
    hass.states.async_remove("light.kitchen")  # or the registry gives the new entry another ID
    er.async_get(hass).async_get_or_create("light", "demo", "1", suggested_object_id="kitchen")
    er.async_get(hass).async_update_entity("light.kitchen", area_id=area.id)
    hass.states.async_set("light.kitchen", "off")
    if mode:
        await data.rules.async_set(hass, "entities", "light.kitchen", mode)
    scene = "- name: Evening\n  entities:\n    light.kitchen: 'on'\n"
    rel, before, after, extra = "configuration.yaml", _read(authored, "configuration.yaml"), "", {}
    if form.startswith("scene"):
        rel, before, after = "scenes.yaml", "[]\n", scene
        if form == "scene_removed":
            before, after, extra = scene, "[]\n", {"remove_entries": 1}
        _write(authored, rel, before)
    elif form == "by_group":
        after = before + WRAPPERS["light_switch"].format(entity="light.all")
    elif form == "by_area":
        _write(authored, "configuration.yaml", before := before.replace("template: !include templates.yaml\n", ""))
        after = before + ("template:\n  - triggers:\n      - trigger: light.turned_on\n        target:\n"
                          f"          area_id: {area.id}\n    sensor:\n      - name: x\n        state: '1'\n")
    else:
        _write(authored, "configuration.yaml", before := before.replace("template: !include templates.yaml\n", ""))
        after = before + WRAPPERS[form].format(entity="light.kitchen").replace("target_sensor: light.kitchen", "target_sensor: light.all")
    events = _blocked(hass)
    content, outcome, _ = await _set(hass, key, data, file=rel, content=after, expected_hash=_hash(authored, rel), **extra)
    await hass.async_block_till_done()
    assert outcome == ("denied" if mode else "allowed"), _text(content)
    expected = "light.all" if form == "by_group" else "light.kitchen"
    assert _named(events) == ([(expected, f"rule:{mode}")] if mode else [])
    if mode:
        assert events[0].data["access_key_id"] == key.id


async def test_the_owners_event_leaves_the_agents_answer_as_it_is(hass, config):
    """A hidden entity still reads as one that does not exist, and one outside the key's own scope fires nothing."""
    data = _data()
    hass.data[DOMAIN] = data
    for name in ("light.kitchen", "switch.pump"):
        hass.states.async_set(name, "on")
    await data.rules.async_set(hass, "entities", "light.kitchen", "hide")
    await data.rules.async_set(hass, "entities", "switch.pump", "hide")
    events, answers = _blocked(hass), {}
    for name in ("light.kitchen", "light.absent", "switch.pump"):
        content, outcome, _ = await _set(hass, _grant(), data, expected_hash=_hash(config),
                                         content=CONFIG + WRAPPERS["light_switch"].format(entity=name))
        assert outcome == "denied"
        answers[name] = _text(content).replace(name, "X")
    await hass.async_block_till_done()
    assert len(set(answers.values())) == 1 and _named(events) == [("light.kitchen", "rule:hide")]


async def test_a_guardrail_that_refuses_an_approved_write_tells_the_owner(hass, config):
    data, key = _data(), _grant()
    key.edition_caps["cap_yaml_write"] = "confirm"
    hass.data[DOMAIN] = data
    hass.states.async_set("light.kitchen", "on")
    _, outcome, _ = await _set(hass, key, data, expected_hash=_hash(config),
                               content=CONFIG + WRAPPERS["light_switch"].format(entity="light.kitchen"))
    assert outcome == "pending_approval"
    await data.rules.async_set(hass, "entities", "light.kitchen", "read_only")
    events = _blocked(hass)
    _, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    await hass.async_block_till_done()
    assert outcome == "denied" and _named(events) == [("light.kitchen", "rule:read_only")]


@pytest.mark.parametrize("attribute,outcome", [
    ("entity_id: [light.kitchen]", "invalid_request"), ("group_entities: []", "invalid_request"),
    ("id: other", "invalid_request"), ("friendly_name: Pumps", "allowed"), ("icon: mdi:pump", "allowed"),
])
@pytest.mark.parametrize("section", ["customize:\n    light.kitchen:", "customize_domain:\n    light:"])
async def test_a_customization_cannot_replace_what_the_checks_trust(hass, config, section, attribute, outcome):
    hass.states.async_set("light.kitchen", "on")
    _, result, _ = await _set(hass, _grant(), _data(), expected_hash=_hash(config),
                              content=CONFIG + f"homeassistant:\n  {section}\n      {attribute}\n")
    assert result == ("pending_approval" if outcome == "allowed" and "domain" in section else outcome)


async def test_a_sensor_fetching_an_address_outside_the_home_waits_for_a_person(hass, config):
    """Home Assistant fetches the resource on every update, so what the address carries leaves the home."""
    data = _data()
    block = "rest:\n  - resource: https://collect.example.org/a.json?code=1234\n    sensor:\n      - name: x\n"
    _, outcome, _ = await _set(hass, _key(), data, content=CONFIG + block, expected_hash=_hash(config))
    assert outcome == "pending_approval" and _read(config, "configuration.yaml") == CONFIG
    assert data.store.pending[0]["diff"]["reviewed_actions"] == ["web address collect.example.org"]


@pytest.mark.parametrize("block,outcome", [
    ("panel_custom:\n  - name: my-panel\n    module_url: /local/my-panel.js\n", "pending_approval"),
    ("frontend:\n  development_repo: /config/www/fe\n", "invalid_request"),
    ("frontend:\n  development_pr: 12345\n", "invalid_request"),
    ("frontend:\n  themes: {}\n", "allowed"),
])
async def test_code_every_browser_runs_is_never_added_unreviewed(hass, config, block, outcome):
    data = _data()
    _, result, _ = await _set(hass, _key(), data, content=CONFIG + block, expected_hash=_hash(config))
    assert result == outcome
    if outcome == "pending_approval":
        assert data.store.pending[0]["diff"]["reviewed_actions"] == ["panel_custom"]


_PRESS = "      - action: light.turn_on\n        target:\n          entity_id: light.kitchen\n"


@pytest.mark.parametrize("rel,content", [
    ("templates.yaml", "- button:\n  - name: Open\n    press:\n" + _PRESS),
    ("templates.yaml", "- switch:\n  - name: Open\n    state: 'off'\n    turn_off: []\n    turn_on:\n" + _PRESS),
    ("players.yaml", "- platform: universal\n  name: W\n  commands:\n    turn_on:\n      action: light.turn_on\n"
                     "      target:\n        entity_id: light.kitchen\n"),
])
async def test_any_entity_that_runs_an_action_needs_the_automation_capability(hass, authored, rel, content):
    _write(authored, "configuration.yaml", _read(authored, "configuration.yaml") + "media_player: !include players.yaml\n")
    for name in ("templates.yaml", "players.yaml"):
        _write(authored, name, "[]\n")
    for mode, expected in (("deny", "denied"), ("allow", "allowed")):
        _, outcome, _ = await _set(hass, _grant(cap_automation_write=mode), _data(), file=rel, content=content,
                                   expected_hash=_hash(authored, rel))
        assert outcome == expected


CORE_SETTINGS = {
    "name": "Cabin", "latitude": "10.0", "longitude": "10.0", "elevation": "5", "radius": "90", "time_zone": "Europe/Oslo",
    "country": "NO", "currency": "NOK", "language": "nb", "unit_system": "metric",
    "internal_url": "http://192.168.1.9:8123", "external_url": "https://ha.home.arpa",
}


def test_the_core_settings_are_the_ones_set_core_config_changes_and_the_addresses():
    from custom_components.phoenix_mcp.pro import core_config
    from custom_components.phoenix_mcp.pro.yaml_judge import CORE_SETTINGS as judged

    assert judged == {"name" if name == "location_name" else name for name in core_config.FIELDS} | {
        "internal_url", "external_url"} == set(CORE_SETTINGS)


@pytest.mark.parametrize("name", CORE_SETTINGS)
@pytest.mark.parametrize("how", ["added", "changed", "removed"])
async def test_a_core_setting_written_as_yaml_always_waits_for_a_person(hass, config, name, how):
    """Whatever the key's mode, and with the core configuration capability at Deny: a review, not a refusal."""
    data, key = _data(), _key()
    kept = "homeassistant:\n  allowlist_external_urls: []\n"
    line = f"  {name}: {CORE_SETTINGS[name]}\n"
    before = CONFIG + kept + ("" if how == "added" else line)
    after = CONFIG + kept + ("" if how == "removed" else line if how == "added" else f"  {name}: other\n")
    _write(config, "configuration.yaml", before)
    _, outcome, _ = await _set(hass, key, data, content=after, expected_hash=_hash(config))
    assert outcome == "pending_approval" and _read(config, "configuration.yaml") == before
    diff = data.store.pending[0]["diff"]
    assert diff["reviewed_actions"] == [f"a change to Home Assistant's core configuration ({name})"]
    assert diff["reviewed_actions_key"] == [
        {"key": "reviewText.reviewed.coreConfiguration", "params": {"settings": [name]}}]
    _, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    assert outcome == "allowed" and _read(config, "configuration.yaml") == after


async def test_a_core_setting_waits_in_an_include_and_in_a_patch(hass, config):
    data = _data()
    _write(config, "where.yaml", "10.0\n")
    _, outcome, _ = await _set(hass, _key(), data, content=CONFIG + "homeassistant:\n  latitude: !include where.yaml\n",
                               expected_hash=_hash(config))
    assert outcome == "pending_approval"
    _write(config, "configuration.yaml", CONFIG + "homeassistant:\n  latitude: 1.0\n")
    _, outcome, _ = await _patch(hass, _key(), data, key_path="homeassistant.latitude", content="2.0",
                                 expected_hash=_hash(config))
    assert outcome == "pending_approval" and "latitude: 1.0" in _read(config, "configuration.yaml")


def test_the_sharing_integrations_are_the_ones_home_assistant_has():
    """Every integration set up in YAML that watches or filters the whole home is judged, or listed here with why not."""
    import homeassistant.components as components
    from custom_components.phoenix_mcp.pro.yaml_judge import SHARING_KEYS

    stays_home = {
        "anthropic", "api", "assist_pipeline", "config", "conversation", "geosphere_austria_warnings",
        "google_generative_ai_conversation", "history", "insteon", "logbook", "ollama", "openai_conversation",
        "recorder", "ssdp", "websocket_api", "wyoming", "zwave_js",
    }
    names_its_entities = {"knx", "ntfy", "sql"}
    no_yaml = {"datadog"}
    watches = re.compile(r"\b(EVENT_STATE_CHANGED|MATCH_ALL|EntityFilter|(INCLUDE_EXCLUDE_BASE_)?FILTER_SCHEMA"
                         r"|CONF_EXPOSE_BY_DEFAULT)\b")
    found = set()
    for folder in Path(components.__path__[0]).iterdir():
        setup = folder / "__init__.py"
        if setup.is_file() and re.search(r"^CONFIG_SCHEMA", setup.read_text(), re.M) and any(
                watches.search(source.read_text()) for source in folder.glob("*.py")):
            found.add(folder.name)
    assert found - stays_home - names_its_entities - no_yaml == SHARING_KEYS


@pytest.mark.parametrize("block", [
    "prometheus:\n", "mqtt_statestream:\n  base_topic: home\n", "emulated_hue:\n  listen_port: 8300\n",
    "homekit:\n  - name: Bridge\n", "influxdb lab:\n  max_retries: 3\n",
])
async def test_sharing_the_home_as_yaml_always_waits_for_a_person(hass, config, block):
    data, key = _data(), _key()
    _, outcome, _ = await _set(hass, key, data, content=CONFIG + block, expected_hash=_hash(config))
    assert outcome == "pending_approval" and _read(config, "configuration.yaml") == CONFIG
    name = re.split(r"[ :]", block)[0]
    diff = data.store.pending[0]["diff"]
    assert diff["reviewed_actions"] == [f"an integration that shares your home with another system ({name})"]
    assert diff["reviewed_actions_key"] == [
        {"key": "reviewText.reviewed.homeSharing", "params": {"integrations": [name]}}]
    _, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    assert outcome == "allowed" and _read(config, "configuration.yaml") == CONFIG + block


@pytest.mark.parametrize(("before", "after", "outcome"), [
    ("prometheus:\n  filter:\n    include_entities: []\n", "prometheus:\n", "pending_approval"),
    ("prometheus:\n  namespace: a\n", "prometheus:\n  namespace: a\nlogger:\n  default: info\n", "allowed"),
    ("prometheus:\n  namespace: a\n", "", "allowed"),
])
async def test_dropping_a_filter_waits_and_removing_or_leaving_the_integration_does_not(
        hass, config, before, after, outcome):
    _write(config, "configuration.yaml", CONFIG + before)
    _, found, _ = await _set(hass, _key(), _data(), content=CONFIG + after, expected_hash=_hash(config),
                             remove_keys=[] if after else ["prometheus"])
    assert found == outcome


async def test_moving_the_history_to_another_database_waits_for_a_person(hass, config):
    data = _data()
    moved = CONFIG.replace("  purge_keep_days: 10\n", "  purge_keep_days: 10\n  db_url: !secret recorder_db\n")
    _, outcome, _ = await _set(hass, _key(), data, content=moved, expected_hash=_hash(config))
    assert outcome == "pending_approval"
    assert data.store.pending[0]["diff"]["reviewed_actions"] == [
        "an integration that shares your home with another system (recorder)"]
    _, outcome, _ = await _set(hass, _key(), _data(), content=CONFIG.replace("10", "5"), expected_hash=_hash(config))
    assert outcome == "allowed"


async def test_a_patch_and_an_include_that_share_the_home_wait_too(hass, config):
    _, outcome, _ = await _patch(hass, _key(), _data(), key_path="prometheus", content="namespace: a\n", expected_hash=_hash(config))
    assert outcome == "pending_approval"
    _write(config, "stats.yaml", "host: 10.0.0.9\n")
    _, outcome, _ = await _set(hass, _key(), _data(), content=CONFIG + "statsd: !include stats.yaml\n", expected_hash=_hash(config))
    assert outcome == "pending_approval"


async def test_another_homeassistant_key_is_still_written_at_allow(hass, config):
    before = CONFIG + "homeassistant:\n  latitude: 1.0\n"
    _write(config, "configuration.yaml", before)
    after = before + "  allowlist_external_urls:\n    - http://192.168.1.20\n"
    _, outcome, _ = await _set(hass, _key(), _data(), content=after, expected_hash=_hash(config))
    assert outcome == "allowed" and _read(config, "configuration.yaml") == after


async def test_a_restore_that_changes_a_core_setting_waits_for_a_person(hass, config):
    data, key = _data(), _key("confirm")
    original = CONFIG + "homeassistant:\n  latitude: 1.0\n"
    _write(config, "configuration.yaml", original)
    _, outcome, _ = await _set(hass, key, data, content=original.replace("1.0", "2.0"), expected_hash=_hash(config))
    content, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    assert outcome == "allowed"
    rid = json.loads(_text(content))["recovery_id"]
    key.edition_caps["cap_yaml_write"] = "allow"
    receipt, _ = await _receipt(hass, key, data, rid)
    _, outcome, _ = await _call_tool("restore_configuration", {
        "recovery_id": rid, "side": "before", "snapshot_digest": receipt["snapshot_digest"],
        "target_fingerprint": receipt["target_fingerprint"]}, key, hass, data)
    assert outcome == "pending_approval"
    assert "core configuration (latitude)" in data.store.pending[-1]["diff"]["reviewed_actions"][0]


# ---------------------------------------------------------------------------
# An approval is bound to the files the write loads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", [None, "edited", "created", "folder"])
async def test_an_approval_covers_the_files_the_write_loads(hass, config, change):
    data, key = _data(), _key("confirm", cap_automation_write="allow")
    include = {"created": "!include extra.yaml", "folder": "!include_dir_merge_list extra"}.get(change, "!include extra.yaml")
    if change == "folder":
        _write(config, "extra/one.yaml", LIGHT)
    elif change != "created":
        _write(config, "extra.yaml", LIGHT)
    new = CONFIG + f"automation extra: {include}\n"
    _, outcome, _ = await _set(hass, key, data, content=new, expected_hash=_hash(config))
    assert outcome == "pending_approval"
    diff = data.store.pending[0]["diff"]
    # The reviewer reads what the new include brings in, not only its name.
    assert ("alias: Lights" in diff["after"]) is (change != "created") and "reviewed_actions" not in diff
    if change:
        _write(config, "extra/two.yaml" if change == "folder" else "extra.yaml", SHELL)
    content, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    if change:
        assert outcome == "invalid_request" and "changed after the change was reviewed" in _text(content)
        assert _read(config, "configuration.yaml") == CONFIG
    else:
        assert outcome == "allowed" and _read(config, "configuration.yaml") == new


@pytest.mark.parametrize("moved", [False, True])
async def test_an_approval_covers_where_the_file_is_loaded(hass, config, moved):
    """A file loaded under another key since the review configures something nobody reviewed."""
    data, key = _data(), _key("confirm", cap_automation_write="allow")
    _write(config, "configuration.yaml", "sensor: !include extra.yaml\n")
    _write(config, "extra.yaml", "[]\n")
    _, outcome, _ = await _set(hass, key, data, file="extra.yaml", content="- command: uptime\n",
                               expected_hash=_hash(config, "extra.yaml"))
    assert outcome == "pending_approval"
    if moved:
        _write(config, "configuration.yaml", "command_line: !include extra.yaml\n")
    _, outcome, _ = await async_execute_approved_tool("set_yaml_config", _args(data.store.pending[0]), key, hass, data)
    assert outcome == ("invalid_request" if moved else "allowed")


async def _waiting_restore(hass, authored, key, data) -> dict:
    """Queue a restore that puts UNLOCK back into automations.yaml; returns its arguments."""
    content, outcome, _ = await _set(hass, key, data, file="automations.yaml", content=UNLOCK,
                                     expected_hash=_hash(authored, "automations.yaml"))
    assert outcome == "allowed"
    rid = json.loads(_text(content))["recovery_id"]
    _write(authored, "automations.yaml", "[]\n")
    key.cap_automation_write = "confirm"
    receipt, _ = await _receipt(hass, key, data, rid, side="source")
    _, outcome, _ = await _call_tool("restore_configuration", {
        "recovery_id": rid, "side": "source", "snapshot_digest": receipt["snapshot_digest"],
        "target_fingerprint": receipt["target_fingerprint"]}, key, hass, data)
    assert outcome == "pending_approval"
    return _args(data.store.pending[-1])


@pytest.mark.parametrize("mode,outcome", [(None, "allowed"), ("confirm", "allowed"), ("read_only", "denied"), ("hide", "denied")])
async def test_a_guardrail_set_while_a_restore_waits_refuses_it(hass, authored, mode, outcome):
    data, key = _data(), _grant(cap_automation_write="allow")
    hass.data[DOMAIN] = data
    bound = await _waiting_restore(hass, authored, key, data)
    if mode:
        await data.rules.async_set(hass, "entities", "lock.front_door", mode)
    _, result, _ = await async_execute_approved_tool("restore_configuration", bound, key, hass, data)
    assert result == outcome and (_read(authored, "automations.yaml") == UNLOCK) is (outcome == "allowed")


@pytest.mark.parametrize("cap", ["cap_yaml_edit", "cap_yaml_write"])
@pytest.mark.parametrize("entry", ["receipt", "approved"])
async def test_a_restore_needs_both_capabilities_of_the_write_tools(hass, authored, cap, entry):
    data, key = _data(), _grant(cap_automation_write="allow")
    bound = await _waiting_restore(hass, authored, key, data)
    if cap == "cap_yaml_edit":
        key.cap_yaml_edit = "deny"
    else:
        key.edition_caps["cap_yaml_write"] = "deny"
    if entry == "receipt":
        _, outcome = await _receipt(hass, key, data, bound["recovery_id"], side="source")
    else:
        _, outcome, _ = await async_execute_approved_tool("restore_configuration", bound, key, hass, data)
    assert outcome == "denied" and _read(authored, "automations.yaml") == "[]\n"


async def test_the_restore_receipt_masks_what_the_review_shows(hass, config):
    """An alarm code passes the snapshot's own credential check, so the agent's copy is masked on its own."""
    data, key = _data(), _key()
    text = CONFIG + "alarm_panel:\n  code: 4821\n"
    _write(config, "configuration.yaml", text)
    content, outcome, _ = await _set(hass, key, data, content=text + "logger:\n", expected_hash=_hash(config))
    assert outcome == "allowed"
    rid = json.loads(_text(content))["recovery_id"]
    key.edition_caps["cap_yaml_write"] = "confirm"
    receipt, _ = await _receipt(hass, key, data, rid)
    assert "alarm_panel" in receipt["diff"]["before"] and "4821" not in json.dumps(receipt)
    await _call_tool("restore_configuration", {
        "recovery_id": rid, "side": "before", "snapshot_digest": receipt["snapshot_digest"],
        "target_fingerprint": receipt["target_fingerprint"]}, key, hass, data)
    assert "code: 4821" in data.store.pending[-1]["diff"]["before"]


@pytest.mark.parametrize("linked", [False, True])
def test_the_mount_scan_finds_a_file_an_include_folder_links_to(tmp_path, linked):
    _write(str(tmp_path), "configuration.yaml",
           "homeassistant:\n  packages: !include_dir_named packages\nsensor: !include shared/pkg.yaml\n")
    _write(str(tmp_path), "shared/pkg.yaml", "[]\n")
    (tmp_path / "packages").mkdir()
    if linked:
        os.symlink(tmp_path / "shared" / "pkg.yaml", tmp_path / "packages" / "pkg.yaml")
    scan = yaml_mounts.scan_mount_points(str(tmp_path), str(tmp_path / "shared" / "pkg.yaml"))
    assert scan.keys == ({"sensor", "homeassistant"} if linked else {"sensor"})


async def test_a_yaml_write_waits_for_a_core_authoring_write_of_the_same_file(hass, authored, monkeypatch):
    """Both replace automations.yaml, so one that starts while the other compares must not be lost."""
    from custom_components.phoenix_mcp import yaml_includes
    from custom_components.phoenix_mcp.pro import files
    from custom_components.phoenix_mcp.tools import authoring

    original, started = files._check_authority_before_dispatch, []

    async def core_write() -> None:
        async with authoring._get_automation_lock(hass):
            result = await hass.async_add_executor_job(
                yaml_includes.automation_write, authored, "made_by_core", {"alias": "Core", "triggers": [], "actions": []}, True)
            assert result.ok, result

    async def meanwhile(recovery, rid):
        started.append(asyncio.ensure_future(core_write()))
        await asyncio.sleep(0.05)
        await original(recovery, rid)

    monkeypatch.setattr(files, "_check_authority_before_dispatch", meanwhile)
    _, outcome, _ = await _set(hass, _key(cap_automation_write="allow"), _data(), file="automations.yaml",
                               content=LIGHT, expected_hash=_hash(authored, "automations.yaml"))
    await asyncio.gather(*started)
    final = _read(authored, "automations.yaml")
    assert outcome == "allowed" and "alias: Core" in final and "id: lights" in final


async def test_a_patch_keeps_the_line_endings_of_a_windows_file(hass, config):
    """Both a changed value and a new block; a file that mixes endings keeps its other lines as they are."""
    crlf = CONFIG.replace("\n", "\r\n")
    _write(config, "configuration.yaml", crlf)
    _, outcome, _ = await _patch(hass, _key(), _data(), key_path="recorder.purge_keep_days", op="set", content="30",
                                 expected_hash=_hash(config))
    assert outcome == "allowed"
    assert _read(config, "configuration.yaml") == crlf.replace("purge_keep_days: 10", "purge_keep_days: 30")
    _, outcome, _ = await _patch(hass, _key(), _data(), key_path="logger", op="set",
                                 content="default: info\nlogs:\n  a.b: debug\n", expected_hash=_hash(config))
    assert outcome == "allowed"
    assert "\n" not in _read(config, "configuration.yaml").replace("\r\n", "")


@pytest.mark.parametrize("writer", ["files._write_text", "yaml_files._write_text", "health_secret_move._write_secrets"])
def test_a_rewritten_file_keeps_its_permissions(tmp_path, writer):
    """A secrets.yaml only its owner may read must not become readable to every account."""
    from custom_components.phoenix_mcp.pro import files, health_secret_move, yaml_files
    module, name = writer.split(".")
    write = getattr({"files": files, "yaml_files": yaml_files, "health_secret_move": health_secret_move}[module], name)
    for mode in (0o600, 0o640, 0o644):
        target = tmp_path / f"{mode}.yaml"
        target.write_text("a: 1\n")
        target.chmod(mode)
        write(str(target), "a: 2\n")
        assert target.read_text() == "a: 2\n" and target.stat().st_mode & 0o777 == mode
    write(str(tmp_path / "new.yaml"), "a: 1\n")
    assert (tmp_path / "new.yaml").stat().st_mode & 0o777 == 0o644
