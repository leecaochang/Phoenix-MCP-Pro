"""set_esphome_yaml, delete_esphome_yaml and rename_esphome_device go only through the Device Builder.

Cases run through the real dispatcher, Confirm gate, guardrails and approved executor, against
device files in a temporary ESPHome folder. The Builder is faked at the client seam with one
that keeps its documented contract: update_config writes only while the file holds `expected`
and answers precondition_failed otherwise, archive moves the file to archive/, and rename
returns its job records. The splice is also checked on its own.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util.dt import utcnow
from pytest_homeassistant.common import async_capture_events

from custom_components.phoenix_mcp import catalog_text
from custom_components.phoenix_mcp.access_key_store import (
    AccessKeyRecord, AccessKeyStore, GlobalSettings, PermissionNode, PermissionTree,
)
from custom_components.phoenix_mcp.const import DOMAIN
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.edition import VERSION_RESTORERS
from custom_components.phoenix_mcp.esphome_builder import BuilderCommandError, BuilderResult, BuilderUnavailable
from custom_components.phoenix_mcp.esphome_yaml import redact_esphome_text
from custom_components.phoenix_mcp.pro import esphome_write
from custom_components.phoenix_mcp.pro.esphome_splice import (
    EsphomeWriteRefused, esphome_shown_file, esphome_splice_text,
)
from custom_components.phoenix_mcp.tool_catalog import build_mcp_tool_list
from custom_components.phoenix_mcp.tool_common import RULE_DENIED_MESSAGE
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool
from custom_components.phoenix_mcp.tools.restore import async_restore_version
from custom_components.phoenix_mcp.version_store import VersionStore
from custom_components.phoenix_mcp.yaml_includes import load_tagged_lenient
from tests.runtime_fixtures import (
    DEVICE_YAML, FakeBuilder, esphome_device_info, esphome_entry, esphome_runtime, firmware_dash,
)

FILE = "rf-blaster1.yaml"
JOB = "abc123def456"
_DASHBOARD = "custom_components.phoenix_mcp.tools.esphome._esphome_dashboard"
_COMMAND = "custom_components.phoenix_mcp.tools.esphome.async_builder_command"
SECRETS = {"MyHomeNetwork", "housepassword1"}
TOOLS = ("set_esphome_yaml", "delete_esphome_yaml", "rename_esphome_device")

# Approval summaries the core catalog does not carry yet; a no-op once it does.
_SUMMARIES = {
    "esphome_yaml.set": "Replace ESPHome device file '{file}'",
    "esphome_yaml.set.device": "Replace ESPHome device file '{file}' of {device} ({count} entities)",
    "esphome_yaml.archive": "Archive ESPHome device file '{file}'",
    "esphome_yaml.archive.device": "Archive ESPHome device file '{file}' of {device} ({count} entities)",
    "esphome.rename": "Rename ESPHome device {device} to {new_name}; compiles and flashes it",
    "esphome.rename.services": "Rename ESPHome device {device} to {new_name}; compiles and flashes it, renaming {count} action services",
}


@pytest.fixture(autouse=True)
def summaries(monkeypatch):
    missing = {key: text for key, text in _SUMMARIES.items() if key not in catalog_text.DIFF_SUMMARY_TEMPLATES}
    monkeypatch.setattr(catalog_text, "DIFF_SUMMARY_TEMPLATES", {**catalog_text.DIFF_SUMMARY_TEMPLATES, **missing})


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


def _key(mode: str = "allow", *, tree: PermissionTree | None = None, **caps) -> AccessKeyRecord:
    base = {"cap_esphome_yaml": "allow", "cap_esphome_flash": "allow", "cap_diagnostics": "allow", **caps}
    return AccessKeyRecord(
        id=str(uuid.uuid4()), name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
        permissions=tree or PermissionTree(domains={"sensor": PermissionNode(state="GREEN")}),
        edition_caps={"cap_esphome_write": mode}, **base,
    )


def _data() -> PhoenixData:
    return PhoenixData(store=ApprovalStore(), rate_limiter=MagicMock(), audit=MagicMock(), versions=VersionStore())


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _body(result: tuple) -> dict:
    return json.loads(_text(result[0]))


def _args(approval) -> dict:
    return approval["args"] if isinstance(approval, dict) else approval.args


def _read(path) -> str | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", newline="") as stream:
        return stream.read()


def _write(path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as stream:
        stream.write(text)


class Builder(FakeBuilder):
    """A Device Builder that keeps update_config's and archive's contracts on the real folder."""

    def __init__(self, root, **by_command) -> None:
        def update(args):
            path = root / args["configuration"]
            if not path.exists():
                raise BuilderCommandError("not_found", f"File not found: {args['configuration']}")
            current = _read(path)
            if current.rstrip("\n") != args["expected"].rstrip("\n"):
                # The real reply quotes a diff of the file, credentials and all.
                raise BuilderCommandError("precondition_failed", f"differs\n-{args['expected']}\n+{current}")
            _write(path, args["content"])
            return None

        def archive(args):
            path = root / args["configuration"]
            if not path.exists():
                raise BuilderCommandError("not_found", "File not found")
            shutil.move(path, root / "archive" / args["configuration"])
            return None

        super().__init__(**{"firmware/get_jobs": [], "devices/update_config": update, "devices/archive": archive,
                            **by_command})


async def _run(tool: str, args: dict, key, hass, data, builder, *, dash=True):
    data.hass = data.hass or hass  # a firmware write is judged by the guardrails, which read the registries
    with patch(_DASHBOARD, return_value=firmware_dash() if dash else None), patch(_COMMAND, builder):
        return await _call_tool(tool, args, key, hass, data)


async def _approve(tool: str, approval, key, hass, data, builder):
    with patch(_DASHBOARD, return_value=firmware_dash()), patch(_COMMAND, builder):
        return await async_execute_approved_tool(tool, _args(approval), key, hass, data)


async def _read_tool(hass, key, file: str = FILE) -> dict:
    with patch(_DASHBOARD, return_value=firmware_dash()):
        result = await _call_tool("get_esphome_yaml", {"file": file}, key, hass, _data())
    assert result[1] == "allowed", result
    return _body(result)


async def _set(hass, key, data, builder, *, edit=None, content=None, file: str = FILE, **extra):
    shown = await _read_tool(hass, key, file)
    text = content if content is not None else edit(shown["content"])
    args = {"file": file, "content": text, "expected_hash": shown["content_hash"], **extra}
    return await _run("set_esphome_yaml", args, key, hass, data, builder)


def _device(hass, esphome_entries, entity_ids=("sensor.rf_blaster1_rssi",), runtime=True):
    return esphome_entry(hass, esphome_entries, entity_ids=entity_ids, runtime=esphome_runtime() if runtime else None,
                         data={"device_name": "rf-blaster1"})


# ---------------------------------------------------------------------------
# Capabilities and listing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
async def test_denied_by_default_and_never_opened_by_pass_through(hass, esphome_dir, tool):
    args = {"file": FILE, "content": DEVICE_YAML, "expected_hash": "x"} if tool == "set_esphome_yaml" else (
        {"file": FILE, "new_name": "renamed"} if tool == "rename_esphome_device" else {"file": FILE})
    for key in (_key("deny"), _key("deny", pass_through=True)):
        builder = Builder(esphome_dir)
        result = await _run(tool, args, key, hass, _data(), builder)
        assert result[1] == "denied" and "Forbidden" in _text(result[0])
        assert builder.calls == []
    assert _read(esphome_dir / FILE) == DEVICE_YAML


@pytest.mark.parametrize("tool,cap", [
    ("set_esphome_yaml", "cap_esphome_yaml"), ("delete_esphome_yaml", "cap_esphome_yaml"),
    ("rename_esphome_device", "cap_esphome_flash"), ("rename_esphome_device", "cap_esphome_yaml"),
])
async def test_each_tool_needs_every_capability_it_declares(hass, esphome_dir, tool, cap):
    args = {"file": FILE, "content": DEVICE_YAML, "expected_hash": "x"} if tool == "set_esphome_yaml" else (
        {"file": FILE, "new_name": "renamed"} if tool == "rename_esphome_device" else {"file": FILE})
    builder = Builder(esphome_dir)
    result = await _run(tool, args, _key(**{cap: "deny"}), hass, _data(), builder)
    assert result[1] == "denied" and builder.calls == []


async def test_the_tools_are_listed_only_for_a_key_holding_the_capability(hass, esphome_dir):
    data = _data()
    data.hass = hass
    with patch(_DASHBOARD, return_value=firmware_dash()):
        assert not set(TOOLS) & {tool["name"] for tool in build_mcp_tool_list(_key("deny"), data)}
        assert set(TOOLS) <= {tool["name"] for tool in build_mcp_tool_list(_key("allow"), data)}


def test_the_version_restorer_is_registered():
    assert VERSION_RESTORERS["esphome_yaml"] is esphome_write.restore_esphome_version


# ---------------------------------------------------------------------------
# set_esphome_yaml
# ---------------------------------------------------------------------------


async def test_a_write_goes_through_the_builder_and_restores_every_masked_value(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    data, builder = _data(), Builder(esphome_dir)
    result = await _set(hass, _key(), data, builder, edit=lambda text: text.replace("baud_rate: 9600", "baud_rate: 115200"))
    assert result[1] == "allowed" and result[2] == f"esphome:{FILE}"
    expected = DEVICE_YAML.replace("baud_rate: 9600", "baud_rate: 115200")
    assert _read(esphome_dir / FILE) == expected
    sent = builder.args_for("devices/update_config")
    assert sent == {"configuration": FILE, "content": expected, "expected": DEVICE_YAML}
    body = _body(result)
    assert body["verified"] is True and "REALAPIKEY" not in json.dumps(body)
    assert body["content_hash"] == (await _read_tool(hass, _key()))["content_hash"]
    (version,) = data.versions.list_for("esphome_yaml", FILE)
    assert version.action == "edit" and version.before["content"] == DEVICE_YAML and version.after["content"] == expected


async def test_a_written_hash_chains_into_the_next_write(hass, esphome_dir):
    data, builder, key = _data(), Builder(esphome_dir), _key()
    first = await _set(hass, key, data, builder, edit=lambda text: text + "logger:\n  level: DEBUG\n")
    content = (await _read_tool(hass, key))["content"].replace("level: DEBUG", "level: INFO")
    second = await _run("set_esphome_yaml", {"file": FILE, "content": content, "expected_hash": _body(first)["content_hash"]},
                        key, hass, data, builder)
    assert second[1] == "allowed" and _read(esphome_dir / FILE).endswith("logger:\n  level: INFO\n")


async def test_expected_hash_is_required_and_a_stale_one_is_refused(hass, esphome_dir):
    builder = Builder(esphome_dir)
    shown = await _read_tool(hass, _key())
    result = await _run("set_esphome_yaml", {"file": FILE, "content": shown["content"]}, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "expected_hash" in _text(result[0])
    result = await _run("set_esphome_yaml", {"file": FILE, "content": shown["content"], "expected_hash": "stale"},
                        _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "changed since you last read it" in _text(result[0])
    _write(esphome_dir / FILE, DEVICE_YAML + "logger:\n")
    result = await _run("set_esphome_yaml", {"file": FILE, "content": shown["content"], "expected_hash": shown["content_hash"]},
                        _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "changed since you last read it" in _text(result[0])
    assert "devices/update_config" not in builder.commands


async def test_a_raw_hash_is_not_the_masked_hash_the_write_checks(hass, esphome_dir):
    """The hash is of the masked view: a hash of the raw file would let a caller test a guessed credential."""
    from custom_components.phoenix_mcp.helpers import content_hash

    shown = await _read_tool(hass, _key())
    assert shown["content_hash"] != content_hash(DEVICE_YAML)
    result = await _run("set_esphome_yaml", {"file": FILE, "content": shown["content"], "expected_hash": content_hash(DEVICE_YAML)},
                        _key(), hass, _data(), Builder(esphome_dir))
    assert result[1] == "invalid_request"


async def test_precondition_failed_is_a_conflict_and_its_text_is_never_relayed(hass, esphome_dir):
    def racing(args):
        raise BuilderCommandError("precondition_failed", f"differs\n+{DEVICE_YAML}")

    builder = Builder(esphome_dir, **{"devices/update_config": racing})
    result = await _set(hass, _key(), _data(), builder, edit=lambda text: text + "logger:\n")
    text = _text(result[0])
    assert result[1] == "invalid_request" and "nothing was written" in text
    assert "realotapassword" not in text and "REALAPIKEY" not in text
    assert _read(esphome_dir / FILE) == DEVICE_YAML


async def test_a_builder_that_stops_answering_leaves_an_uncertain_write(hass, esphome_dir):
    builder = Builder(esphome_dir, **{"devices/update_config": BuilderUnavailable("gone")})
    result = await _set(hass, _key(), _data(), builder, edit=lambda text: text + "logger:\n")
    body = json.loads(_text(result[0]))
    assert result[1] == "invalid_request" and body["status"] == "unknown" and body["retry_safe"] is False
    assert body["file_matches_write"] is False


async def test_without_the_builder_nothing_is_written(hass, esphome_dir):
    shown = await _read_tool(hass, _key())
    builder = Builder(esphome_dir)
    result = await _run("set_esphome_yaml", {"file": FILE, "content": shown["content"] + "logger:\n",
                                             "expected_hash": shown["content_hash"]}, _key(), hass, _data(), builder, dash=False)
    assert result[1] == "invalid_request" and "Device Builder" in _text(result[0])
    assert builder.calls == [] and _read(esphome_dir / FILE) == DEVICE_YAML


@pytest.mark.parametrize("edit,fragment", [
    (lambda text: text.replace("key: __PHOENIX_REDACTED__api.encryption.key__", 'key: "NEWKEY99="'), "changes a masked credential"),
    (lambda text: text.replace("baud_rate: 9600", "baud_rate: 9600\n  password: brandnewpass1"), "writes a credential inline"),
    (lambda text: text + "logger:\n  level: housepassword1\n", "writes a credential inline"),
    (lambda text: text + "http_request:\n  url: https://admin:letmein123@example.com\n", "writes a credential inline"),
    (lambda text: text.replace("key: __PHOENIX_REDACTED__api.encryption.key__", "key: __PHOENIX_REDACTED__ota[0].password__"), "moves a masked value"),
    (lambda text: text.replace("key: __PHOENIX_REDACTED__api.encryption.key__", "key: !secret undefined_key"), "does not define"),
])
async def test_a_credential_written_by_the_agent_is_refused_before_any_approval(hass, esphome_dir, edit, fragment):
    data, builder = _data(), Builder(esphome_dir)
    result = await _set(hass, _key("confirm"), data, builder, edit=edit)
    text = _text(result[0])
    assert result[1] == "invalid_request" and fragment in text, text
    assert "realotapassword" not in text and "REALAPIKEY" not in text
    assert data.store.pending == [] and "devices/update_config" not in builder.commands
    assert _read(esphome_dir / FILE) == DEVICE_YAML


async def test_a_defined_secret_replaces_an_inline_credential(hass, esphome_dir):
    _write(esphome_dir / "secrets.yaml", "wifi_ssid: MyHomeNetwork\nwifi_password: housepassword1\nrf_api_key: xyz\n")
    result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=lambda text: text.replace(
        "key: __PHOENIX_REDACTED__api.encryption.key__", "key: !secret rf_api_key"))
    assert result[1] == "allowed"
    written = _read(esphome_dir / FILE)
    assert "key: !secret rf_api_key" in written and "REALAPIKEY" not in written and 'password: "realotapassword"' in written


async def test_a_hidden_entity_and_a_masked_comment_survive_when_their_lines_are_kept(hass, esphome_dir):
    hass.states.async_set("lock.vault_door", "locked")
    disk = DEVICE_YAML + "binary_sensor:\n  - platform: homeassistant\n    entity_id: lock.vault_door\n" \
                         "http_request:\n  url: https://admin:letmein123@example.com  # rotated by hand\n"
    _write(esphome_dir / FILE, disk)
    shown = await _read_tool(hass, _key())
    assert "vault_door" not in shown["content"] and "letmein123" not in shown["content"]
    result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=lambda text: text + "logger:\n")
    assert result[1] == "allowed" and _read(esphome_dir / FILE) == disk + "logger:\n"


@pytest.mark.parametrize("old,new", [
    ("entity_id: <redacted-entity>", "entity_id: <redacted-entity>  # changed"),
    ("@example.com  # <redacted>", "@example.org  # <redacted>"),
])
async def test_a_changed_line_holding_a_redaction_placeholder_is_refused(hass, esphome_dir, old, new):
    hass.states.async_set("lock.vault_door", "locked")
    _write(esphome_dir / FILE, DEVICE_YAML + "binary_sensor:\n  - platform: homeassistant\n    entity_id: lock.vault_door\n"
                                             "http_request:\n  url: https://admin:letmein123@example.com  # secret here\n")
    builder = Builder(esphome_dir)
    result = await _set(hass, _key(), _data(), builder, edit=lambda text: text.replace(old, new))
    assert result[1] == "invalid_request" and "still holds a masked value" in _text(result[0])
    assert "devices/update_config" not in builder.commands


async def test_a_placeholder_kept_under_its_key_in_a_changed_line_is_restored(hass, esphome_dir):
    result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=lambda text: text.replace(
        "password: __PHOENIX_REDACTED__ota[0].password__", "password: __PHOENIX_REDACTED__ota[0].password__  # OTA"))
    assert result[1] == "allowed" and 'password: "realotapassword"  # OTA' in _read(esphome_dir / FILE)


async def test_a_masked_line_moved_under_another_key_is_refused(hass, esphome_dir):
    result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=lambda text: text.replace(
        "ota:\n  - platform: esphome\n    password: __PHOENIX_REDACTED__ota[0].password__\n",
        "mqtt:\n  broker: example.com\n  password: __PHOENIX_REDACTED__ota[0].password__\n"))
    assert result[1] == "invalid_request" and "moves a masked value" in _text(result[0])
    assert _read(esphome_dir / FILE) == DEVICE_YAML


async def test_a_kept_masked_line_under_a_new_parent_is_refused(hass, esphome_dir):
    """The line is kept as shown, but its parent changed, so its value would land in another component."""
    result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=lambda text: text.replace(
        "ota:\n  - platform: esphome\n", "mqtt:\n  - broker: example.com\n"))
    assert result[1] == "invalid_request" and "somewhere other than where" in _text(result[0])
    assert _read(esphome_dir / FILE) == DEVICE_YAML


async def test_a_new_credential_is_generated_and_never_shown(hass, esphome_dir):
    _write(esphome_dir / FILE, "esphome:\n  name: rf-blaster1\nwifi:\n  ssid: !secret wifi_ssid\n")
    result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=lambda text: text + (
        "api:\n  encryption:\n    key: !phoenix_generate\nota:\n  - platform: esphome\n    password: !phoenix_generate\n"))
    assert result[1] == "allowed"
    written = load_tagged_lenient(_read(esphome_dir / FILE))
    key = written["api"]["encryption"]["key"]
    assert len(base64.b64decode(key, validate=True)) == 32 and len(written["ota"][0]["password"]) >= 24
    assert key not in _text(result[0]) and "!phoenix_generate" not in _read(esphome_dir / FILE)
    assert key not in (await _read_tool(hass, _key()))["content"]


@pytest.mark.parametrize("line,fragment", [
    ("api:\n  encryption:\n    key: !phoenix_generate\n", "already holds a credential"),
    ("logger:\n  level: !phoenix_generate\n", "not a credential field"),
])
async def test_generation_is_refused_where_it_could_strand_a_device(hass, esphome_dir, line, fragment):
    edit = (lambda text: text.replace("api:\n  encryption:\n    key: __PHOENIX_REDACTED__api.encryption.key__\n", line)) \
        if line.startswith("api") else (lambda text: text + line)
    result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=edit)
    assert result[1] == "invalid_request" and fragment in _text(result[0])


# ---------------------------------------------------------------------------
# What a device file reaches past the device
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("block", [
    "external_components:\n  - source: https://example.com/x\n    components: [evil]\n",
    "packages:\n  remote: github://someone/repo/file.yaml@main\n",
    "packages:\n  remote:\n    url: https://example.com/x\n    files: [a.yaml]\n",
    "packages:\n  - https://example.com/x/a.yaml\n",
    "packages:\n  inline:\n    external_components:\n      - source: github://someone/repo\n",
    "web_server:\n  js_url: https://example.com/x.js\n",
    "substitutions:\n  what: external_components\n${what}:\n  - source: https://example.com/x\n",
    "esp8266:\n  board: d1_mini\n  framework:\n    source: https://example.com/framework.zip\n",
])
async def test_code_from_outside_the_file_waits_for_a_person_at_allow(hass, esphome_dir, block):
    """ESPHome runs an external component's Python when it only validates a file, as a shell command is run."""
    data, key, builder = _data(), _key("allow"), Builder(esphome_dir)
    result = await _set(hass, key, data, builder, edit=lambda text: text + block)
    assert result[1] == "pending_approval" and _read(esphome_dir / FILE) == DEVICE_YAML
    diff = data.store.pending[0]["diff"]
    assert {"key": "reviewText.reviewed.outsideCode"} in diff["reviewed_actions_key"]
    result = await _approve("set_esphome_yaml", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "allowed" and _read(esphome_dir / FILE) == DEVICE_YAML + block
    # The same code, reviewed once, does not hold a later change beside it.
    result = await _set(hass, key, data, builder, edit=lambda text: text + "logger:\n")
    assert result[1] == "allowed"


@pytest.mark.parametrize("block", [
    "logger:\n", "packages:\n  shared: !include common/shared.yaml\n",
    "packages:\n  shared: !include\n    file: common/shared.yaml\n    vars: {x: y}\n",
    "substitutions:\n  pin: GPIO4\nsensor:\n  - platform: dht\n    pin: ${pin}\n",
    "esp8266:\n  board: d1_mini\n  framework:\n    version: recommended\n",
])
async def test_ordinary_device_changes_are_still_written_at_allow(hass, esphome_dir, block):
    (esphome_dir / "common").mkdir()
    _write(esphome_dir / "common" / "shared.yaml", "logger:\n")
    result = await _set(hass, _key("allow"), _data(), Builder(esphome_dir), edit=lambda text: text + block)
    assert result[1] == "allowed", _text(result[0])


@pytest.mark.parametrize("block", [
    "substitutions: !include ../secrets.yaml\n",
    "substitutions: !include ../.storage/core.config_entries\n",
    "sensor: !include {file: ../secrets.yaml}\n",
    "substitutions: !include secrets.yaml\n",
    "substitutions: !include .esphome/storage/x.yaml\n",
    "packages: !include_dir_named ../packages\n",
    "substitutions:\n  up: ../secrets\nsensor: !include ${up}.yaml\n",
    "sensor: !include ${unknown}.yaml\n",
    "web_server:\n  js_include: ../secrets.yaml\n",
    "sensor: !include linked.yaml\n",
])
async def test_a_file_outside_the_esphome_folder_is_never_included(hass, esphome_dir, block):
    """ESPHome prints what it includes when it checks a file, so this is refused even for a key on Confirm."""
    (esphome_dir.parent / "secrets.yaml").write_text("garage_note: hunter2-main-value\n")
    os.symlink(esphome_dir.parent / "secrets.yaml", esphome_dir / "linked.yaml")
    data = _data()
    for mode in ("allow", "confirm"):
        result = await _set(hass, _key(mode), data, Builder(esphome_dir), edit=lambda text: text + block)
        assert result[1] == "invalid_request" and "ESPHome folder" in _text(result[0])
    assert data.store.pending == [] and _read(esphome_dir / FILE) == DEVICE_YAML


async def test_the_environment_of_the_esphome_app_is_never_read(hass, esphome_dir):
    result = await _set(hass, _key(), _data(), Builder(esphome_dir),
                        edit=lambda text: text + "substitutions:\n  x: !env_var SUPERVISOR_TOKEN\n")
    assert result[1] == "invalid_request" and "!env_var" in _text(result[0])


async def test_an_include_already_in_the_file_does_not_stop_another_change(hass, esphome_dir):
    before = DEVICE_YAML + "substitutions: !include ../common.yaml\n"
    _write(esphome_dir / FILE, before)
    result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=lambda text: text + "logger:\n")
    assert result[1] == "allowed", _text(result[0])


async def test_validation_output_masks_home_assistants_own_secrets(hass, esphome_dir):
    """A file someone wrote by hand may include the main secrets.yaml, and ESPHome prints what it loads."""
    (esphome_dir.parent / "secrets.yaml").write_text("garage_note: hunter2-main-value\n")
    dump = "substitutions:\n  garage_note: hunter2-main-value\nesphome:\n  name: rf-blaster1\n"
    builder = Builder(esphome_dir, **{
        "devices/validate": BuilderResult(result=None, success=True, exit_code=0, output=dump)})
    shown = await _run("validate_esphome_yaml", {"file": FILE}, _key(), hass, _data(), builder)
    assert shown[1] == "allowed" and "name: rf-blaster1" in _body(shown)["output"]
    assert "hunter2-main-value" not in _text(shown[0])


_READS = "text_sensor:\n  - platform: homeassistant\n    id: relay\n    entity_id: {entity}\n"
_DRIVES = "switch:\n  - platform: homeassistant\n    id: relay\n    entity_id: {entity}\n"
_CALLS = ("interval:\n  - interval: 1min\n    then:\n      - homeassistant.action:\n          action: lock.unlock\n"
          "          data:\n            entity_id: {entity}\n")


@pytest.mark.parametrize("block,state,mode,outcome", [
    (_READS, "YELLOW", None, "allowed"), (_READS, "GREEN", "read_only", "allowed"), (_READS, "GREEN", "hide", "denied"),
    (_READS, None, None, "denied"),
    (_DRIVES, "YELLOW", None, "denied"), (_DRIVES, "GREEN", None, "allowed"), (_DRIVES, "GREEN", "read_only", "denied"),
    (_DRIVES, "GREEN", "confirm", "pending_approval"),
    # A call the device makes always waits for a person, and still needs write access to what it names.
    (_CALLS, "GREEN", None, "pending_approval"), (_CALLS, "YELLOW", None, "denied"), (_CALLS, None, None, "denied"),
])
async def test_a_device_uses_only_home_assistant_entities_the_key_could(hass, esphome_dir, block, state, mode, outcome):
    hass.states.async_set("lock.front_door", "locked")
    data = _data()
    hass.data[DOMAIN] = data
    tree = PermissionTree(domains={"sensor": PermissionNode(state="GREEN")},
                          entities={"lock.front_door": PermissionNode(state=state)} if state else {})
    if mode:
        await data.rules.async_set(hass, "entities", "lock.front_door", mode)
    text = block.format(entity="lock.front_door")
    result = await _set(hass, _key(tree=tree), data, Builder(esphome_dir), edit=lambda before: before + text)
    assert result[1] == outcome, _text(result[0])
    assert (_read(esphome_dir / FILE) == DEVICE_YAML) is (outcome != "allowed")


def _named(events: list) -> list[tuple[str, str]]:
    return [(event.data["entity_id"], event.data["rule_applied"]) for event in events]


@pytest.mark.parametrize("mode", ["read_only", "hide", None])
@pytest.mark.parametrize("form", ["drives", "calls", "reads", "drives_group"])
async def test_a_device_file_a_guardrail_refuses_tells_the_owner_which_entity(hass, esphome_dir, form, mode):
    """One event for the held entity. Read-only still lets a device show it, so that write goes through without one."""
    hass.states.async_set("lock.front_door", "locked")
    hass.states.async_set("lock.all", "locked", {"entity_id": ["lock.front_door"]})
    data = _data()
    hass.data[DOMAIN] = data
    tree = PermissionTree(domains={"lock": PermissionNode(state="GREEN"), "sensor": PermissionNode(state="GREEN")})
    if mode:
        await data.rules.async_set(hass, "entities", "lock.front_door", mode)
    events = async_capture_events(hass, f"{DOMAIN}_rule_blocked")
    entity = "lock.all" if form == "drives_group" else "lock.front_door"
    block = {"reads": _READS, "calls": _CALLS}.get(form, _DRIVES).format(entity=entity)
    result = await _set(hass, _key(tree=tree), data, Builder(esphome_dir), edit=lambda text: text + block)
    await hass.async_block_till_done()
    refused = mode == "hide" or (mode == "read_only" and form != "reads")
    assert (result[1] == "denied") is refused, _text(result[0])
    assert _named(events) == ([(entity, f"rule:{mode}")] if refused else [])


@pytest.mark.parametrize("mode", ["read_only", "hide", None])
async def test_a_file_pointed_at_a_held_device_tells_the_owner(hass, esphome_dir, esphome_entries, mode):
    """The new text names a second adopted device; its entity is what the guardrail holds."""
    _device(hass, esphome_entries)
    esphome_entry(hass, esphome_entries, entity_ids=("sensor.porch_rssi",), title="Porch", data={"device_name": "porch"},
                  runtime=esphome_runtime(device_info=esphome_device_info(name="porch")))
    data = _data()
    hass.data[DOMAIN] = data
    if mode:
        await data.rules.async_set(hass, "entities", "sensor.porch_rssi", mode)
    events = async_capture_events(hass, f"{DOMAIN}_rule_blocked")
    result = await _set(hass, _key(), data, Builder(esphome_dir),
                        edit=lambda text: text.replace("name: rf-blaster1", "name: porch"))
    await hass.async_block_till_done()
    assert (result[1] == "denied") is bool(mode), _text(result[0])
    assert _named(events) == ([("sensor.porch_rssi", f"rule:{mode}")] if mode else [])


async def test_a_substitution_cannot_hide_the_entity_a_device_reads(hass, esphome_dir):
    """The entity is judged with the file's substitutions filled in, also when only a substitution changes."""
    hass.states.async_set("lock.front_door", "locked")
    hass.states.async_set("sensor.porch", "1")
    before = DEVICE_YAML + "substitutions:\n  what: sensor.porch\n" + _READS.format(entity="${what}")
    _write(esphome_dir / FILE, before)
    result = await _set(hass, _key(), _data(), Builder(esphome_dir),
                        edit=lambda text: text.replace("what: sensor.porch", "what: lock.front_door"))
    assert result[1] == "denied" and _read(esphome_dir / FILE) == before
    data = _data()
    result = await _set(hass, _key(), data, Builder(esphome_dir),
                        edit=lambda text: text.replace("entity_id: ${what}", "entity_id: ${other}"))
    assert result[1] == "pending_approval"
    assert data.store.pending[0]["diff"]["reviewed_actions_key"] == [{"key": "reviewText.reviewed.computedOption"}]


async def test_a_device_never_reads_an_attribute_that_holds_a_credential(hass, esphome_dir):
    hass.states.async_set("sensor.porch", "1")
    for attribute, outcome in (("access_token", "invalid_request"), ("unit_of_measurement", "allowed")):
        result = await _set(hass, _key(), _data(), Builder(esphome_dir), edit=lambda text: text + _READS.format(
            entity=f"sensor.porch\n    attribute: {attribute}"))
        assert result[1] == outcome


async def test_confirm_queues_and_the_approval_writes_only_the_reviewed_file(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _set(hass, key, data, builder, edit=lambda text: text + "logger:\n")
    assert result[1] == "pending_approval" and builder.calls == []
    (approval,) = data.store.pending
    diff = approval["diff"]
    assert diff["summary_key"] == "diff.esphome_yaml.set.device"
    assert diff["summary_params"] == {"file": FILE, "device": "rf-blaster1", "count": 1}
    # Review shows the file as written; the agent's reply stays clean.
    assert "REALAPIKEY" in diff["before"] and "logger:" in diff["after"]
    assert "realotapassword" not in json.dumps(result[0]) and "REALAPIKEY" not in json.dumps(result[0])
    assert diff["preview"]["entities"] == ["sensor.rf_blaster1_rssi"] and diff["preview"]["flashes_device"] is False
    result = await _approve("set_esphome_yaml", approval, key, hass, data, builder)
    assert result[1] == "allowed" and _read(esphome_dir / FILE) == DEVICE_YAML + "logger:\n"


async def test_a_file_changed_while_pending_is_refused(hass, esphome_dir):
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    await _set(hass, key, data, builder, edit=lambda text: text + "logger:\n")
    _write(esphome_dir / FILE, DEVICE_YAML + "# a person's edit\n")
    result = await _approve("set_esphome_yaml", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and _read(esphome_dir / FILE) == DEVICE_YAML + "# a person's edit\n"
    assert "devices/update_config" not in builder.commands


async def test_a_credential_changed_while_pending_is_refused_though_the_masked_view_is_the_same(hass, esphome_dir):
    """The approval binds the file itself, so a change the mask hides still stops it."""
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    await _set(hass, key, data, builder, edit=lambda text: text + "logger:\n")
    rotated = DEVICE_YAML.replace("realotapassword", "rotatedpassword")
    _write(esphome_dir / FILE, rotated)
    assert (await _read_tool(hass, key))["content_hash"] == _args(data.store.pending[0])["expected_hash"]
    result = await _approve("set_esphome_yaml", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and _read(esphome_dir / FILE) == rotated
    assert "devices/update_config" not in builder.commands


async def test_an_approval_needs_the_capability_when_it_runs(hass, esphome_dir):
    data, builder = _data(), Builder(esphome_dir)
    await _set(hass, _key("confirm"), data, builder, edit=lambda text: text + "logger:\n")
    result = await _approve("set_esphome_yaml", data.store.pending[0], _key("deny"), hass, data, builder)
    assert result[1] == "denied" and _read(esphome_dir / FILE) == DEVICE_YAML


# ---------------------------------------------------------------------------
# Scope and orphans
# ---------------------------------------------------------------------------


async def test_a_device_outside_the_scope_looks_like_a_missing_file(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    outside = _key(tree=PermissionTree(domains={"light": PermissionNode(state="GREEN")}))
    replies = []
    for file in (FILE, "absent.yaml"):
        for tool, args in (("set_esphome_yaml", {"file": file, "content": "a: 1\n", "expected_hash": "x"}),
                           ("delete_esphome_yaml", {"file": file}),
                           ("rename_esphome_device", {"file": file, "new_name": "renamed"})):
            builder = Builder(esphome_dir)
            result = await _run(tool, args, outside, hass, _data(), builder)
            replies.append(_text(result[0]))
            assert result[1] in ("denied", "not_found") and builder.calls == []
    assert len(set(replies)) == 1
    assert _read(esphome_dir / FILE) == DEVICE_YAML


async def test_a_self_contained_orphan_follows_the_capability(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    _write(esphome_dir / "new-plug.yaml", "esphome:\n  name: new-plug\n")
    outside = _key(tree=PermissionTree(domains={"light": PermissionNode(state="GREEN")}))
    result = await _set(hass, outside, _data(), Builder(esphome_dir), file="new-plug.yaml",
                        edit=lambda text: text + "logger:\n")
    assert result[1] == "allowed"


_RETARGETED = {
    "name": "esphome:\n  name: rf-blaster1\n",
    "address": "esphome:\n  name: new-plug\nwifi:\n  use_address: rf-blaster1.local\n",
}


@pytest.mark.parametrize("content", list(_RETARGETED.values()), ids=list(_RETARGETED))
async def test_a_file_cannot_be_pointed_at_a_device_outside_the_write_scope(hass, esphome_dir, esphome_entries, content):
    _device(hass, esphome_entries)
    orphan = "esphome:\n  name: new-plug\n"
    _write(esphome_dir / "new-plug.yaml", orphan)
    outside, builder = _key(tree=PermissionTree(domains={"light": PermissionNode(state="GREEN")})), Builder(esphome_dir)
    result = await _set(hass, outside, _data(), builder, file="new-plug.yaml", content=content)
    missing = await _run("set_esphome_yaml", {"file": FILE, "content": "a: 1\n", "expected_hash": "x"},
                         outside, hass, _data(), Builder(esphome_dir))
    assert result[1] == "denied" and _text(result[0]) == _text(missing[0])
    assert _read(esphome_dir / "new-plug.yaml") == orphan and "devices/update_config" not in builder.commands
    # The file is still the orphan the key could read.
    assert (await _read_tool(hass, outside, "new-plug.yaml"))["content"] == orphan


async def test_the_card_names_the_device_a_file_is_pointed_at(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    _write(esphome_dir / "new-plug.yaml", "esphome:\n  name: new-plug\n")
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _set(hass, key, data, builder, file="new-plug.yaml", content=_RETARGETED["name"])
    assert result[1] == "pending_approval"
    diff = data.store.pending[0]["diff"]
    assert diff["summary_params"] == {"file": "new-plug.yaml", "device": "rf-blaster1", "count": 1}
    assert diff["preview"]["device"] == "rf-blaster1" and diff["preview"]["entities"] == ["sensor.rf_blaster1_rssi"]


async def test_an_approval_pointing_a_file_at_a_device_is_refused_once_the_device_left_the_scope(
    hass, esphome_dir, esphome_entries,
):
    _device(hass, esphome_entries)
    orphan = "esphome:\n  name: new-plug\n"
    _write(esphome_dir / "new-plug.yaml", orphan)
    data, builder = _data(), Builder(esphome_dir)
    await _set(hass, _key("confirm"), data, builder, file="new-plug.yaml", content=_RETARGETED["name"])
    narrowed = _key("confirm", tree=PermissionTree(domains={"light": PermissionNode(state="GREEN")}))
    result = await _approve("set_esphome_yaml", data.store.pending[0], narrowed, hass, data, builder)
    assert result[1] == "denied" and _read(esphome_dir / "new-plug.yaml") == orphan
    assert "devices/update_config" not in builder.commands


async def test_a_file_that_could_reach_an_adopted_device_needs_every_device_in_scope(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    _write(esphome_dir / "shared.yaml", "packages:\n  base: !include common.yaml\nesphome:\n  name: shared\n")
    _write(esphome_dir / "common.yaml", "logger:\n")
    outside = _key(tree=PermissionTree(domains={"light": PermissionNode(state="GREEN")}))
    builder = Builder(esphome_dir)
    result = await _run("set_esphome_yaml", {"file": "shared.yaml", "content": "a: 1\n", "expected_hash": "x"},
                        outside, hass, _data(), builder)
    # Only the read-only validation that tries to settle the owner reaches the Device Builder.
    assert result[1] == "denied" and set(builder.commands) <= {"devices/validate"}


@pytest.mark.parametrize("file", ["secrets.yaml", "archive/old-device.yaml", ".device-builder.json", "../configuration.yaml"])
async def test_files_outside_the_jail_are_refused(hass, esphome_dir, file):
    builder = Builder(esphome_dir)
    result = await _run("set_esphome_yaml", {"file": file, "content": "a: 1\n", "expected_hash": "x"},
                        _key(), hass, _data(), builder)
    assert result[1] in ("invalid_request", "denied", "not_found") and builder.calls == []
    result = await _run("delete_esphome_yaml", {"file": file}, _key(), hass, _data(), builder)
    assert result[1] in ("invalid_request", "denied", "not_found") and builder.calls == []


# ---------------------------------------------------------------------------
# delete_esphome_yaml
# ---------------------------------------------------------------------------


async def test_archive_shows_the_file_and_the_entities_then_archives(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries, entity_ids=("sensor.rf_blaster1_rssi", "sensor.rf_blaster1_uptime"))
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _run("delete_esphome_yaml", {"file": FILE}, key, hass, data, builder)
    assert result[1] == "pending_approval" and "devices/archive" not in builder.commands
    (approval,) = data.store.pending
    diff = approval["diff"]
    assert diff["summary_key"] == "diff.esphome_yaml.archive.device" and diff["summary_params"]["count"] == 2
    assert "REALAPIKEY" in diff["before"] and diff["after"] is None
    assert "realotapassword" not in json.dumps(result[0]) and "REALAPIKEY" not in json.dumps(result[0])
    assert diff["preview"]["entities"] == ["sensor.rf_blaster1_rssi", "sensor.rf_blaster1_uptime"]
    result = await _approve("delete_esphome_yaml", approval, key, hass, data, builder)
    body = _body(result)
    assert result[1] == "allowed" and body["archived"] is True and body["verified"] is True
    assert builder.args_for("devices/archive") == {"configuration": FILE}
    assert _read(esphome_dir / FILE) is None and _read(esphome_dir / "archive" / FILE) == DEVICE_YAML
    (version,) = data.versions.list_for("esphome_yaml", FILE)
    assert version.action == "delete" and version.before["content"] == DEVICE_YAML and version.after is None


async def test_archive_never_uses_the_forbidden_delete(hass, esphome_dir):
    builder = Builder(esphome_dir)
    await _run("delete_esphome_yaml", {"file": FILE}, _key(), hass, _data(), builder)
    assert "devices/delete" not in builder.commands and "devices/archive" in builder.commands


async def test_archive_is_refused_while_a_build_runs_and_after_a_change_while_pending(hass, esphome_dir):
    running = Builder(esphome_dir, **{"firmware/get_jobs": [{"job_id": "running-1", "configuration": FILE, "status": "running"}]})
    result = await _run("delete_esphome_yaml", {"file": FILE}, _key(), hass, _data(), running)
    assert result[1] == "invalid_request" and "running-1" in _text(result[0]) and "devices/archive" not in running.commands
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    await _run("delete_esphome_yaml", {"file": FILE}, key, hass, data, builder)
    _write(esphome_dir / FILE, DEVICE_YAML + "logger:\n")
    result = await _approve("delete_esphome_yaml", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and "devices/archive" not in builder.commands
    assert _read(esphome_dir / FILE) == DEVICE_YAML + "logger:\n"


@pytest.mark.parametrize(("code", "relayed"), [("invalid_args", True), ("precondition_failed", False)])
async def test_an_archive_refusal_relays_only_an_argument_reason_scrubbed(hass, esphome_dir, code, relayed):
    """The Builder refuses to archive a device below devices/; its reason is relayed, a diff never is."""
    def archive(args):
        raise BuilderCommandError(code, "Archiving is not supported yet here, near REALAPIKEY123456=")

    builder = Builder(esphome_dir, **{"devices/archive": archive})
    result = await _run("delete_esphome_yaml", {"file": FILE}, _key(), hass, _data(), builder)
    text = _text(result[0])
    assert result[1] == "invalid_request" and "nothing was archived" in text
    assert ("not supported yet" in text) is relayed and "REALAPIKEY123456=" not in text
    assert _read(esphome_dir / FILE) == DEVICE_YAML


async def test_a_file_changed_just_before_the_archive_is_not_archived(hass, esphome_dir):
    """devices/archive takes no expected text, so the file is compared once more right before it."""
    calls = []

    def jobs(args):
        calls.append(args)
        if len(calls) == 2:
            _write(esphome_dir / FILE, DEVICE_YAML + "logger:\n")
        return []

    builder = Builder(esphome_dir, **{"firmware/get_jobs": jobs})
    result = await _run("delete_esphome_yaml", {"file": FILE}, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "nothing was archived" in _text(result[0])
    assert "devices/archive" not in builder.commands and _read(esphome_dir / FILE) == DEVICE_YAML + "logger:\n"


async def test_a_file_that_does_not_parse_is_archived_and_shown_to_the_reviewer(hass, esphome_dir):
    broken = "api:\n  encryption: [REALAPIKEY123456=\n"
    _write(esphome_dir / FILE, broken)
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _run("delete_esphome_yaml", {"file": FILE}, key, hass, data, builder)
    assert result[1] == "pending_approval" and "REALAPIKEY" not in json.dumps(result[0])
    assert data.store.pending[0]["diff"]["before"] == broken
    result = await _approve("delete_esphome_yaml", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "allowed" and _read(esphome_dir / "archive" / FILE) == broken


async def test_a_file_that_does_not_parse_is_not_written(hass, esphome_dir):
    _write(esphome_dir / FILE, "api: [unclosed\n")
    builder = Builder(esphome_dir)
    result = await _run("set_esphome_yaml", {"file": FILE, "content": "api: {}\n", "expected_hash": "x"},
                        _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "does not parse" in _text(result[0]) and builder.calls == []


async def test_a_missing_file_is_not_archived(hass, esphome_dir):
    builder = Builder(esphome_dir)
    result = await _run("delete_esphome_yaml", {"file": "absent.yaml"}, _key(), hass, _data(), builder)
    assert result[1] == "not_found" and builder.calls == []


# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------


async def test_a_version_restores_the_earlier_file_with_its_credentials(hass, esphome_dir):
    data, builder = _data(), Builder(esphome_dir)
    await _set(hass, _key(), data, builder, edit=lambda text: text.replace(
        "key: __PHOENIX_REDACTED__api.encryption.key__", "key: !secret wifi_password"))
    (version,) = data.versions.list_for("esphome_yaml", FILE)
    with patch(_DASHBOARD, return_value=firmware_dash()), patch(_COMMAND, builder):
        result = await async_restore_version(version, "admin", hass, data, side="before")
    assert result[1] == "allowed" and _read(esphome_dir / FILE) == DEVICE_YAML
    latest = data.versions.list_for("esphome_yaml", FILE)[0]
    assert latest.action == "rollback"


async def test_an_archived_file_is_restored_by_unarchiving_it_first(hass, esphome_dir):
    data, builder = _data(), Builder(esphome_dir)
    await _run("delete_esphome_yaml", {"file": FILE}, _key(), hass, data, builder)
    (version,) = data.versions.list_for("esphome_yaml", FILE)
    with patch(_DASHBOARD, return_value=firmware_dash()), patch(_COMMAND, builder):
        result = await async_restore_version(version, "admin", hass, data, side="before")
    assert result[1] == "invalid_request" and "Unarchive" in _text(result[0])
    assert "devices/update_config" not in builder.commands


# ---------------------------------------------------------------------------
# rename_esphome_device
# ---------------------------------------------------------------------------

RENAMED = {"configuration": "new-name.yaml", "job": {"job_id": "j-compile", "status": "queued"},
           "tail_job": {"job_id": "j-flash", "status": "queued"}}


async def _rename(hass, esphome_dir, args, *, key=None, data=None, builder=None):
    builder = builder or Builder(esphome_dir, **{"devices/rename": RENAMED})
    result = await _run("rename_esphome_device", args, key or _key(), hass, data or _data(), builder)
    return result, builder


@pytest.mark.parametrize("bad", ["Has-Capitals", "under_scores", "-leading", "trailing-", "", "a" * 40, 7, "dots.in.name"])
async def test_an_invalid_name_is_refused_before_anything_is_sent(hass, esphome_dir, bad):
    result, builder = await _rename(hass, esphome_dir, {"file": FILE, "new_name": bad})
    assert result[1] == "invalid_request" and "devices/rename" not in builder.commands


@pytest.mark.parametrize("friendly", ["", "line\nbreak", "x" * 121, "<redacted>"])
async def test_an_invalid_friendly_name_is_refused(hass, esphome_dir, friendly):
    result, builder = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name", "new_friendly_name": friendly})
    assert result[1] == "invalid_request" and "devices/rename" not in builder.commands


@pytest.mark.parametrize("text,name", [
    ("esphome:\n  name: real-device-name\n", "real-device-name"),
    ("substitutions:\n  name: bt-proxy-aabbcc\nesphome:\n  name: ${name}\n", "bt-proxy-aabbcc"),
    ("esphome: [oops\n", "imported"),
])
async def test_the_current_name_comes_from_the_file(hass, esphome_dir, text, name):
    _write(esphome_dir / "imported.yaml", text)
    result, builder = await _rename(hass, esphome_dir, {"file": "imported.yaml", "new_name": name})
    assert result[1] == "invalid_request" and "already has that name" in _text(result[0])
    assert "devices/rename" not in builder.commands


async def test_an_in_place_rename_is_allowed_and_an_existing_target_is_not(hass, esphome_dir):
    _write(esphome_dir / "imported.yaml", "esphome:\n  name: real-device-name\n")
    result, builder = await _rename(hass, esphome_dir, {"file": "imported.yaml", "new_name": "imported"})
    assert result[1] == "allowed" and builder.args_for("devices/rename") == {"configuration": "imported.yaml", "new_name": "imported"}
    _write(esphome_dir / "taken.yaml", "esphome:\n  name: taken\n")
    result, builder = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "taken"})
    assert result[1] == "invalid_request" and "already exists" in _text(result[0]) and "devices/rename" not in builder.commands


async def test_a_running_build_is_never_replaced_by_a_rename(hass, esphome_dir):
    builder = Builder(esphome_dir, **{"firmware/get_jobs": [{"job_id": "running-1", "configuration": FILE, "status": "running"}]})
    result, _ = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, builder=builder)
    assert result[1] == "invalid_request" and "running-1" in _text(result[0]) and "devices/rename" not in builder.commands


async def test_both_jobs_of_the_chain_are_reported_and_followable(hass, esphome_dir):
    result, builder = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name", "new_friendly_name": "New Name"})
    body = _body(result)
    assert result[1] == "allowed" and (body["job_id"], body["tail_job_id"]) == ("j-compile", "j-flash")
    assert body["new_file"] == "new-name.yaml" and body["new_friendly_name"] == "New Name"
    assert "wait_for_esphome_job" in body["note"] and "NOTHING is left half-applied" in body["note"]
    assert builder.args_for("devices/rename") == {"configuration": FILE, "new_name": "new-name", "new_friendly_name": "New Name"}
    # The upload runs under the old file, which the rename removes: both jobs are judged by the new one.
    from custom_components.phoenix_mcp.tools import esphome as esphome_tools
    for job_id in ("j-compile", "j-flash"):
        assert esphome_tools._esphome_job_file(hass, {"job_id": job_id, "configuration": FILE}) == "new-name.yaml"


async def test_the_wait_tool_follows_the_flash_behind_the_compile(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    _write(esphome_dir / "new-name.yaml", DEVICE_YAML.replace("name: rf-blaster1", "name: new-name"))
    jobs = {"j-compile": {"job_id": "j-compile", "configuration": "new-name.yaml", "status": "completed", "output": []},
            "j-flash": {"job_id": "j-flash", "configuration": FILE, "status": "completed", "depends_on": "j-compile",
                        "output": []}}
    builder = Builder(esphome_dir, **{
        "firmware/get_job": lambda args: jobs[args["job_id"]],
        "firmware/get_jobs": lambda args: [job for job in jobs.values()
                                           if not args.get("configuration") or job["configuration"] == args["configuration"]],
        "firmware/follow_job": BuilderResult(result={"status": "completed"}, output=""),
    })
    result = await _run("wait_for_esphome_job", {"job_id": "j-compile", "timeout": 1}, _key(), hass, _data(), builder)
    body = _body(result)
    assert result[1] == "allowed" and body["upload"]["job_id"] == "j-flash" and body["flashed"] is True


async def test_a_configuration_only_rename_says_the_device_was_not_flashed(hass, esphome_dir):
    builder = Builder(esphome_dir, **{"devices/rename": {"configuration": FILE, "job": None}})
    result, _ = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, builder=builder)
    body = _body(result)
    assert body["config_only"] is True and body["flashed"] is False and "job_id" not in body
    assert "NOT as a completed device rename" in body["note"]


async def test_a_job_it_cannot_read_is_uncertain_rather_than_config_only(hass, esphome_dir):
    builder = Builder(esphome_dir, **{"devices/rename": {"configuration": FILE, "job": {"identifier": "j-new-shape"}}})
    result, _ = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, builder=builder)
    text = _text(result[0])
    assert result[1] == "invalid_request" and "cannot read" in text and "config_only" not in text
    assert json.loads(text)["retry_safe"] is False


async def test_a_rename_the_builder_never_answered_is_uncertain(hass, esphome_dir):
    builder = Builder(esphome_dir, **{"devices/rename": BuilderUnavailable("gone")})
    result, _ = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, builder=builder)
    body = json.loads(_text(result[0]))
    assert result[1] == "invalid_request" and body["status"] == "unknown" and body["retry_safe"] is False


async def test_config_only_is_never_taken_from_the_caller(hass, esphome_dir):
    result, builder = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name", "config_only": True})
    assert result[1] == "invalid_request" and 'Unknown argument "config_only"' in _text(result[0])
    assert builder.calls == []


async def test_a_builder_refusal_is_relayed_without_the_file_text(hass, esphome_dir):
    builder = Builder(esphome_dir, **{"devices/rename": BuilderCommandError("invalid_args", "bad config: key realotapassword")})
    result, _ = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, builder=builder)
    assert result[1] == "invalid_request" and "invalid_args" in _text(result[0]) and "realotapassword" not in _text(result[0])


async def test_the_rename_card_names_the_action_services_that_break(hass, esphome_dir, esphome_entries):
    runtime = esphome_runtime(services={1: SimpleNamespace(name="transmit", args=[])})
    esphome_entry(hass, esphome_entries, runtime=runtime, data={"device_name": "rf-blaster1"})
    data, key = _data(), _key(cap_esphome_flash="confirm")
    result, builder = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, key=key, data=data)
    assert result[1] == "pending_approval" and "devices/rename" not in builder.commands
    (approval,) = data.store.pending
    diff = approval["diff"]
    assert approval["cap_name"] == "cap_esphome_flash"
    assert diff["summary_key"] == "diff.esphome.rename.services" and diff["summary_params"]["count"] == 1
    assert diff["preview"]["action_services_renamed"] == ["esphome.rf_blaster1_transmit > esphome.new_name_transmit"]
    assert diff["preview"]["compiles_and_flashes"] is True
    assert diff["preview"]["warning_key"] == "reviewText.esphome.firmware"
    assert diff["preview"]["warnings_key"] == [{
        "key": "reviewText.esphome.rename.actions",
        "params": {"actions": ["esphome.rf_blaster1_transmit > esphome.new_name_transmit"]}}]
    assert diff["preview"]["note_key"] == "reviewText.esphome.rename.kept" and "history" in diff["preview"]["note"]
    result = await _approve("rename_esphome_device", approval, key, hass, data, builder)
    assert result[1] == "allowed" and builder.commands.count("devices/rename") == 1


@pytest.mark.parametrize("write,flash,cap", [("confirm", "allow", "cap_esphome_write"), ("allow", "confirm", "cap_esphome_flash"),
                                             ("allow", "allow", None)])
async def test_confirm_on_either_capability_queues_the_rename(hass, esphome_dir, write, flash, cap):
    data = _data()
    result, builder = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"},
                                    key=_key(write, cap_esphome_flash=flash), data=data)
    if cap is None:
        assert result[1] == "allowed"
    else:
        assert result[1] == "pending_approval" and data.store.pending[0]["cap_name"] == cap
        assert "devices/rename" not in builder.commands


async def test_a_file_changed_while_a_rename_is_pending_is_refused(hass, esphome_dir):
    data, key = _data(), _key("confirm")
    result, builder = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, key=key, data=data)
    assert result[1] == "pending_approval"
    _write(esphome_dir / FILE, DEVICE_YAML + "logger:\n")
    result = await _approve("rename_esphome_device", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and "devices/rename" not in builder.commands


async def test_an_offline_device_card_never_promises_a_file_only_rename(hass, esphome_dir, esphome_entries):
    esphome_entry(hass, esphome_entries, runtime=esphome_runtime(available=False), data={"device_name": "rf-blaster1"})
    data = _data()
    await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, key=_key("confirm"), data=data)
    preview = data.store.pending[0]["diff"]["preview"]
    assert preview["device_online"] is False
    assert preview["warnings_key"] == [{"key": "reviewText.esphome.rename.offline"}] and "might still try" in preview["warnings"][0]


# ---------------------------------------------------------------------------
# Guardrails
# ---------------------------------------------------------------------------


async def _rules_data(hass) -> PhoenixData:
    store = MagicMock(spec=AccessKeyStore)
    pending: list = []
    store.async_lock = asyncio.Lock()
    store.async_save = AsyncMock()
    store.get_settings.return_value = GlobalSettings()
    store.get_pending_approvals.side_effect = lambda: pending
    store.set_pending_approvals.side_effect = lambda rows: pending.__setitem__(slice(None), rows)
    data = PhoenixData(store=store, rate_limiter=MagicMock(), audit=MagicMock())
    hass.data[DOMAIN] = data
    return data


def _second_entity(hass, esphome_entries) -> str:
    entry = _device(hass, esphome_entries, entity_ids=("sensor.rf_blaster1_rssi", "sensor.rf_blaster1_zz"))
    return sorted(row.entity_id for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id))[1]


@pytest.mark.parametrize("via_executor", [False, True], ids=["tool", "executor"])
async def test_one_read_only_entity_refuses_the_rename(hass, esphome_dir, esphome_entries, via_executor):
    entity_id = _second_entity(hass, esphome_entries)
    data = await _rules_data(hass)
    await data.rules.async_set(hass, "entities", entity_id, "read_only")
    builder = Builder(esphome_dir, **{"devices/rename": RENAMED})
    with patch(_DASHBOARD, return_value=firmware_dash()), patch(_COMMAND, builder):
        if via_executor:
            from custom_components.phoenix_mcp.pro.esphome_rename import _execute_rename_esphome_device
            result = await _execute_rename_esphome_device({"file": FILE, "new_name": "new-name"}, _key(), hass, data)
        else:
            result = await _call_tool("rename_esphome_device", {"file": FILE, "new_name": "new-name"}, _key(), hass, data)
    assert result[1] == "denied" and _text(result[0]) == RULE_DENIED_MESSAGE
    assert "devices/rename" not in builder.commands and data.store.get_pending_approvals() == []


async def test_a_confirm_guardrail_is_approved_once_and_not_past_a_tightened_one(hass, esphome_dir, esphome_entries):
    entity_id = _second_entity(hass, esphome_entries)
    data = await _rules_data(hass)
    await data.rules.async_set(hass, "entities", entity_id, "confirm")
    key, builder = _key(), Builder(esphome_dir, **{"devices/rename": RENAMED})
    with patch(_DASHBOARD, return_value=firmware_dash()), patch(_COMMAND, builder):
        pending = await _call_tool("rename_esphome_device", {"file": FILE, "new_name": "new-name"}, key, hass, data,
                                   request_id="rid")
        assert pending[1] == "pending_approval" and "devices/rename" not in builder.commands
        approval = data.store.get_pending_approvals()[0]
        assert approval["tool_name"] == "rename_esphome_device"
        refused = await async_execute_approved_tool("rename_esphome_device", approval["args"], _key(cap_esphome_flash="deny"),
                                                    hass, data)
        assert refused[1] == "denied"
        done = await async_execute_approved_tool("rename_esphome_device", approval["args"], key, hass, data)
        assert done[1] == "allowed" and builder.commands.count("devices/rename") == 1
        await data.rules.async_set(hass, "entities", entity_id, "read_only")
        again = await async_execute_approved_tool("rename_esphome_device", approval["args"], key, hass, data)
    assert again[1] == "denied" and builder.commands.count("devices/rename") == 1


async def test_the_file_tools_act_on_no_entity_for_the_guardrails(hass, esphome_dir, esphome_entries):
    entity_id = _second_entity(hass, esphome_entries)
    data = await _rules_data(hass)
    data.versions = VersionStore()
    await data.rules.async_set(hass, "entities", entity_id, "read_only")
    result = await _set(hass, _key(), data, Builder(esphome_dir), edit=lambda text: text + "logger:\n")
    assert result[1] == "allowed"


# ---------------------------------------------------------------------------
# The splice on its own
# ---------------------------------------------------------------------------


def _splice(new: str, disk: str = DEVICE_YAML, keys=frozenset({"wifi_ssid", "wifi_password"}), **kwargs) -> str:
    shown = esphome_shown_file(disk, SECRETS, None, lambda text: text)
    return esphome_splice_text(new, shown, SECRETS, keys, None, **kwargs)


def test_an_untouched_masked_file_splices_back_byte_for_byte():
    masked = redact_esphome_text(DEVICE_YAML, SECRETS)[0]
    assert _splice(masked) == DEVICE_YAML


def test_line_endings_follow_the_written_text():
    masked = redact_esphome_text(DEVICE_YAML, SECRETS)[0].replace("\n", "\r\n")
    assert _splice(masked) == DEVICE_YAML.replace("\n", "\r\n")


def test_the_restore_waiver_covers_literals_only():
    with pytest.raises(EsphomeWriteRefused):
        _splice(DEVICE_YAML)
    assert _splice(DEVICE_YAML, restoring=True) == DEVICE_YAML
    with pytest.raises(EsphomeWriteRefused, match="does not define"):
        _splice(DEVICE_YAML.replace("!secret wifi_ssid", "!secret nope"), restoring=True)
    with pytest.raises(EsphomeWriteRefused, match="no masked value"):
        _splice("api:\n  encryption:\n    key: __PHOENIX_REDACTED__api.encryption.key__\n",
                disk="api:\n  encryption:\n    key: !secret k\n", keys={"k"}, restoring=True)


def test_an_unreadable_secrets_file_does_not_block_secret_references():
    masked = redact_esphome_text(DEVICE_YAML, SECRETS)[0]
    assert "!secret anything" in _splice(masked.replace("key: __PHOENIX_REDACTED__api.encryption.key__",
                                                         "key: !secret anything"), keys=None)


@pytest.mark.parametrize("path_yaml", [
    "wifi:\n  password: !phoenix_generate\n", "wifi:\n  ssid: !phoenix_generate\n",
    "wifi:\n  networks:\n    - password: !phoenix_generate\n",
])
def test_the_house_wifi_credentials_are_never_generated(path_yaml):
    with pytest.raises(EsphomeWriteRefused, match="API and OTA"):
        _splice(path_yaml, disk="esphome:\n  name: x\n")


@pytest.mark.parametrize("path_yaml", [
    "wifi:\n  ap:\n    password: !phoenix_generate\n",
    "wifi:\n  eap:\n    password: !phoenix_generate\n",
    "wifi:\n  networks:\n    - eap:\n        password: !phoenix_generate\n",
    "mqtt:\n  password: !phoenix_generate\n",
])
def test_only_api_and_ota_credentials_are_generated(path_yaml):
    with pytest.raises(EsphomeWriteRefused, match="API and OTA"):
        _splice(path_yaml, disk="esphome:\n  name: x\n")


@pytest.mark.parametrize(("path_yaml", "route"), [
    ("api:\n  encryption:\n    key: !phoenix_generate\n", ("api", "encryption", "key")),
    ("ota:\n  - platform: esphome\n    password: !phoenix_generate\n", ("ota", 0, "password")),
])
def test_api_and_ota_credentials_are_generated(path_yaml, route):
    value = load_tagged_lenient(_splice(path_yaml, disk="esphome:\n  name: x\n"))
    for step in route:
        value = value[step]
    assert isinstance(value, str) and len(value) >= 24


def test_two_generations_never_produce_the_same_value():
    new = "esphome:\n  name: x\napi:\n  encryption:\n    key: !phoenix_generate\n"
    keys = {load_tagged_lenient(_splice(new, disk="esphome:\n  name: x\n"))["api"]["encryption"]["key"] for _ in range(5)}
    assert len(keys) == 5


def test_a_text_that_does_not_parse_is_refused_without_quoting_the_file():
    with pytest.raises(EsphomeWriteRefused, match="not valid YAML") as refused:
        _splice("api: [unclosed\n")
    assert "REALAPIKEY" not in str(refused.value)


@pytest.mark.parametrize(("domains", "mode", "outcome"), [
    (("sensor",), None, "denied"), (("sensor", "switch"), None, "allowed"), (("sensor", "switch"), "read_only", "denied")])
async def test_a_rename_answers_for_the_device_already_going_by_the_new_name(
        hass, esphome_dir, esphome_entries, domains, mode, outcome):
    """Taking another adopted device's name cuts that device off, so its scope and guardrails count too."""
    esphome_entry(hass, esphome_entries, entity_ids=("sensor.rf_blaster1_rssi",), runtime=esphome_runtime(),
                  data={"device_name": "rf-blaster1"})
    esphome_entry(hass, esphome_entries, entity_ids=("switch.kitchen_plug_relay",), title="Kitchen plug",
                  runtime=esphome_runtime(esphome_device_info(name="kitchen-plug", mac_address="AA:BB:CC:00:00:02")),
                  data={"device_name": "kitchen-plug"})
    _write(esphome_dir / "kitchen-main.yaml", "esphome:\n  name: kitchen-plug\n")
    data, builder = _data(), Builder(esphome_dir, **{"devices/rename": RENAMED})
    hass.data[DOMAIN] = data
    data.hass = hass
    if mode:
        await data.rules.async_set(hass, "entities", "switch.kitchen_plug_relay", mode)
    key = _key(tree=PermissionTree(domains={name: PermissionNode(state="GREEN") for name in domains}))
    result = await _run("rename_esphome_device", {"file": FILE, "new_name": "kitchen-plug"}, key, hass, data, builder)
    assert result[1] == outcome, _text(result[0])
    assert ("devices/rename" in builder.commands) is (outcome == "allowed")


async def test_an_expression_may_not_compute_with_a_secret(hass, esphome_dir):
    """ESPHome prints a computed value where it masks the secret itself; the name alone stays a reference."""
    _write(esphome_dir / "secrets.yaml", "wifi_password: RealWifiPass99\n")
    for expression, refused in (("${pw | upper}", True), ("${ pw + 'x' }", True), ("${pw}", False)):
        _write(esphome_dir / FILE, DEVICE_YAML)
        data, key = _data(), _key()
        hass.data[DOMAIN] = data
        shown = await _read_tool(hass, key)
        content = f"substitutions:\n  pw: !secret wifi_password\n{shown['content']}\ntext_sensor:\n  - {{platform: template, name: \"{expression}\"}}\n"
        builder = Builder(esphome_dir)
        result = await _run("set_esphome_yaml", {"file": FILE, "content": content, "expected_hash": shown["content_hash"]},
                            key, hass, data, builder)
        assert ("expression" in _text(result[0])) is refused, (expression, _text(result[0])[:300])


@pytest.mark.parametrize("answer", [BuilderUnavailable("gone"), {"configuration": FILE, "job": {"identifier": "j"}}],
                         ids=["no answer", "unreadable job"])
async def test_a_rename_whose_outcome_is_unknown_leaves_a_log_line(hass, esphome_dir, caplog, answer):
    builder = Builder(esphome_dir, **{"devices/rename": answer})
    result, _ = await _rename(hass, esphome_dir, {"file": FILE, "new_name": "new-name"}, builder=builder)
    assert json.loads(_text(result[0]))["status"] == "unknown"
    assert [record for record in caplog.records if record.name.endswith("pro.esphome_rename")
            and record.levelname == "WARNING"]
