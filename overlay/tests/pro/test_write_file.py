"""write_file writes only inside the file jail, under its own capability, with recovery and history.

Cases run through the real dispatcher, Confirm gate and approved executor, against files in a
temporary configuration directory.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util.dt import utcnow

from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, PermissionTree
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.edition import RECOVERY_ADAPTERS, VERSION_RESTORERS
from custom_components.phoenix_mcp.helpers import content_hash
from custom_components.phoenix_mcp.pro import file_restore
from custom_components.phoenix_mcp.tool_catalog import build_mcp_tool_list
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool
from custom_components.phoenix_mcp.version_store import VersionStore

CARD = "class ClockCard extends HTMLElement {}\ncustomElements.define('clock-card', ClockCard);\n"
EDITED = CARD.replace("ClockCard", "WallClock")
SECRET = "const token = 'Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.abcdefghijklmnop';\n"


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


def _key(mode: str = "allow", **extra) -> AccessKeyRecord:
    return AccessKeyRecord(
        id=str(uuid.uuid4()), name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
        permissions=PermissionTree(), edition_caps={"cap_file_write": mode}, **extra,
    )


def _data() -> PhoenixData:
    return PhoenixData(store=ApprovalStore(), rate_limiter=MagicMock(), audit=MagicMock(), versions=VersionStore())


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _read(path: str) -> str | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", newline="") as stream:
        return stream.read()


@pytest.fixture
def config(hass: HomeAssistant, tmp_path) -> str:
    hass.config.config_dir = str(tmp_path)
    for folder in ("www", "themes", "custom_templates", ".storage"):
        os.makedirs(tmp_path / folder, exist_ok=True)
    return str(tmp_path)


async def _call(hass, key, data, **args):
    return await _call_tool("write_file", args, key, hass, data)


async def test_denied_by_default_and_never_opened_by_pass_through(hass, config):
    for key in (_key("deny"), _key("deny", pass_through=True)):
        content, outcome, _ = await _call(hass, key, _data(), path="www/clock.js", content=CARD, expected_hash="")
        assert outcome == "denied"
    assert _read(os.path.join(config, "www", "clock.js")) is None


async def test_the_tool_is_listed_only_for_a_key_holding_the_capability(hass, config):
    data = _data()
    data.hass = hass
    assert "write_file" not in {tool["name"] for tool in build_mcp_tool_list(_key("deny"), data)}
    assert "write_file" in {tool["name"] for tool in build_mcp_tool_list(_key("allow"), data)}


async def test_creates_a_file_with_recovery_and_history(hass, config):
    data = _data()
    content, outcome, resource = await _call(hass, _key(), data, path="www/cards/clock.js", content=CARD, expected_hash="")
    assert outcome == "allowed" and resource == "file:www/cards/clock.js"
    body = json.loads(_text(content))
    assert body["action"] == "created" and body["recovery_id"]
    assert _read(os.path.join(config, "www", "cards", "clock.js")) == CARD
    record = data.config_recovery.get(body["recovery_id"])
    assert record["phase"] == "verified" and record["source"]["content"] == CARD
    (version,) = data.versions.list_for("file", "www/cards/clock.js")
    assert version.action == "create" and version.after["content"] == CARD


async def test_replacing_needs_the_hash_of_the_current_file(hass, config):
    path = os.path.join(config, "www", "clock.js")
    data = _data()
    await _call(hass, _key(), data, path="www/clock.js", content=CARD, expected_hash="")
    content, outcome, _ = await _call(hass, _key(), data, path="www/clock.js", content=EDITED, expected_hash="")
    assert outcome == "invalid_request" and "already exists" in _text(content)
    content, outcome, _ = await _call(hass, _key(), data, path="www/clock.js", content=EDITED, expected_hash=content_hash("stale"))
    assert outcome == "invalid_request" and _read(path) == CARD
    content, outcome, _ = await _call(hass, _key(), data, path="www/clock.js", content=EDITED, expected_hash=content_hash(CARD))
    assert outcome == "allowed" and json.loads(_text(content))["action"] == "overwrote"
    assert _read(path) == EDITED


@pytest.mark.parametrize("path", ["../secrets.yaml", ".storage/core.config", "configuration.yaml", "www/../secrets.yaml", "/etc/passwd"])
async def test_only_the_file_jail_is_writable(hass, config, path):
    content, outcome, _ = await _call(hass, _key(), _data(), path=path, content=CARD, expected_hash="")
    assert outcome == "denied"
    assert _read(os.path.join(config, ".storage", "core.config")) is None


async def test_credential_shaped_text_is_refused_before_any_approval(hass, config):
    data = _data()
    content, outcome, _ = await _call(hass, _key("confirm"), data, path="www/a.js", content=CARD + SECRET, expected_hash="")
    assert outcome == "invalid_request" and "line 3" in _text(content) and "eyJ" not in _text(content)
    assert data.store.pending == [] and _read(os.path.join(config, "www", "a.js")) is None
    with open(os.path.join(config, "www", "b.js"), "w", encoding="utf-8") as stream:
        stream.write(SECRET)
    content, outcome, _ = await _call(hass, _key(), data, path="www/b.js", content=CARD, expected_hash=content_hash(SECRET))
    assert outcome == "invalid_request" and _read(os.path.join(config, "www", "b.js")) == SECRET


async def test_confirm_queues_and_the_approval_writes_only_the_reviewed_file(hass, config):
    path = os.path.join(config, "www", "clock.js")
    data = _data()
    key = _key("confirm")
    content, outcome, _ = await _call(hass, key, data, path="www/clock.js", content=CARD, expected_hash="")
    assert outcome == "pending_approval" and _read(path) is None
    (approval,) = data.store.pending
    stored = approval["args"] if isinstance(approval, dict) else approval.args
    _, outcome, _ = await async_execute_approved_tool("write_file", stored, key, hass, data)
    assert outcome == "allowed" and _read(path) == CARD

    await _call(hass, key, data, path="www/clock.js", content=EDITED, expected_hash=content_hash(CARD))
    stored = data.store.pending[-1]["args"] if isinstance(data.store.pending[-1], dict) else data.store.pending[-1].args
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("// a person's edit\n")
    _, outcome, _ = await async_execute_approved_tool("write_file", stored, key, hass, data)
    assert outcome == "invalid_request" and _read(path) == "// a person's edit\n"


async def test_writing_a_theme_reloads_themes(hass, config):
    calls: list[ServiceCall] = []

    async def reload(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("frontend", "reload_themes", reload)
    content, outcome, _ = await _call(hass, _key(), _data(), path="themes/dark.yaml", content="dark:\n  primary-color: black\n", expected_hash="")
    assert outcome == "allowed" and json.loads(_text(content))["post_action"] == "themes_reloaded"
    assert len(calls) == 1


@pytest.mark.parametrize("tag", [
    "!secret db_password", "!env_var HOME", "!include ../secrets.yaml", "!include_dir_named ..", "!vendor_thing x",
])
async def test_a_theme_cannot_gain_a_tag_that_reads_the_host(hass, config, tag):
    with open(os.path.join(config, "secrets.yaml"), "w", encoding="utf-8") as stream:
        stream.write("db_password: dummy-value\n")
    content, outcome, _ = await _call(hass, _key(), _data(), path="themes/leak.yaml",
                                      content=f"leak:\n  primary-color: {tag}\n", expected_hash="")
    assert outcome == "invalid_request" and tag.split(" ", 1)[0] in _text(content)
    data = _data()
    _, outcome, _ = await _call(hass, _key("confirm"), data, path="themes/leak.yaml",
                                content=f"leak:\n  primary-color: {tag}\n", expected_hash="")
    assert outcome == "invalid_request" and data.store.pending == []
    assert _read(os.path.join(config, "themes", "leak.yaml")) is None


async def test_a_tag_already_in_a_theme_stays_and_an_alias_is_followed_once(hass, config):
    path = os.path.join(config, "themes", "kept.yaml")
    before = "kept:\n  primary-color: !secret brand\n"
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(before)
    after = "kept:\n  primary-color: !secret brand\n  accent: &a blue\n  text: *a\n"
    _, outcome, _ = await _call(hass, _key(), _data(), path="themes/kept.yaml", content=after,
                                expected_hash=content_hash(before))
    assert outcome == "allowed" and _read(path) == after


async def test_a_theme_that_does_not_parse_is_refused(hass, config):
    content, outcome, _ = await _call(hass, _key(), _data(), path="themes/broken.yaml",
                                      content="broken: [unclosed\n", expected_hash="")
    assert outcome == "invalid_request" and "does not parse" in _text(content)


async def test_a_file_configuration_yaml_loads_cannot_gain_a_host_tag_but_other_text_can(hass, config):
    with open(os.path.join(config, "configuration.yaml"), "w", encoding="utf-8") as stream:
        stream.write("frontend:\n  themes: !include www/themes.txt\n")
    _, outcome, _ = await _call(hass, _key(), _data(), path="www/themes.txt",
                                content="t:\n  primary-color: !secret db_password\n", expected_hash="")
    assert outcome == "invalid_request" and _read(os.path.join(config, "www", "themes.txt")) is None
    script = "if (!secret) { run(); }\n"
    _, outcome, _ = await _call(hass, _key(), _data(), path="www/app.js", content=script, expected_hash="")
    assert outcome == "allowed" and _read(os.path.join(config, "www", "app.js")) == script


async def test_the_executor_rechecks_host_tags_after_approval(hass, config):
    data, key = _data(), _key("confirm")
    _, outcome, _ = await _call(hass, key, data, path="themes/t.yaml", content="t:\n  primary-color: red\n",
                                expected_hash="")
    assert outcome == "pending_approval"
    args = dict(data.store.pending[0]["args"])
    args["content"] = "t:\n  primary-color: !secret db_password\n"
    content, outcome, _ = await async_execute_approved_tool("write_file", args, key, hass, data)
    assert outcome == "invalid_request" and "!secret" in _text(content)
    assert _read(os.path.join(config, "themes", "t.yaml")) is None


async def test_line_endings_survive_write_and_read_back(hass, config):
    windows = "line one\r\nline two\r\n"
    _, outcome, _ = await _call(hass, _key(), _data(), path="custom_templates/macros.jinja", content=windows, expected_hash="")
    assert outcome == "allowed"
    assert _read(os.path.join(config, "custom_templates", "macros.jinja")) == windows


async def test_restore_adapters_are_registered():
    assert RECOVERY_ADAPTERS["authored_file"] is file_restore.ADAPTER
    assert VERSION_RESTORERS["file"] is file_restore.restore_version


async def test_a_version_restores_the_earlier_content(hass, config):
    path = os.path.join(config, "www", "clock.js")
    data = _data()
    await _call(hass, _key(), data, path="www/clock.js", content=CARD, expected_hash="")
    await _call(hass, _key(), data, path="www/clock.js", content=EDITED, expected_hash=content_hash(CARD))
    _, outcome, _ = await file_restore.restore_version("www/clock.js", {"content": CARD}, _key(), hass, data)
    assert outcome == "allowed" and _read(path) == CARD


async def test_a_recovery_restore_takes_a_receipt_and_removes_a_created_file(hass, config):
    path = os.path.join(config, "www", "clock.js")
    data = _data()
    key = _key()
    content, _, _ = await _call(hass, key, data, path="www/clock.js", content=CARD, expected_hash="")
    rid = json.loads(_text(content))["recovery_id"]
    receipt, outcome, _ = await _call_tool("restore_configuration", {"recovery_id": rid, "side": "before"}, key, hass, data)
    assert outcome == "allowed"
    receipt = json.loads(_text(receipt))
    assert receipt["status"] == "needs_confirmation" and receipt["diff"]["after"] is None
    # The review names the deletion: the file did not exist at the point being restored.
    assert receipt["diff"]["summary_key"] == "diff.restore.file.delete"
    _, outcome, _ = await _call_tool("restore_configuration", {
        "recovery_id": rid, "side": "before",
        "snapshot_digest": receipt["snapshot_digest"], "target_fingerprint": receipt["target_fingerprint"],
    }, key, hass, data)
    assert outcome == "allowed" and _read(path) is None


@pytest.mark.parametrize("gone,summary", [(False, "diff.restore.file.delete"), (True, "diff.restore.file")])
async def test_only_a_restore_that_deletes_is_reviewed_as_a_delete(hass, config, gone, summary):
    data, key = _data(), _key()
    content, _, _ = await _call(hass, key, data, path="www/clock.js", content=CARD, expected_hash="")
    rid = json.loads(_text(content))["recovery_id"]
    if gone:
        os.remove(os.path.join(config, "www", "clock.js"))
    key.edition_caps["cap_file_write"] = "confirm"
    receipt = json.loads(_text((await _call_tool("restore_configuration", {"recovery_id": rid, "side": "before"}, key, hass, data))[0]))
    _, outcome, _ = await _call_tool("restore_configuration", {
        "recovery_id": rid, "side": "before", "snapshot_digest": receipt["snapshot_digest"],
        "target_fingerprint": receipt["target_fingerprint"]}, key, hass, data)
    assert outcome == "pending_approval" and data.store.pending[0]["diff"]["summary_key"] == summary


async def test_a_recovery_restore_refuses_a_file_changed_since_the_receipt(hass, config):
    path = os.path.join(config, "www", "clock.js")
    data = _data()
    key = _key()
    content, _, _ = await _call(hass, key, data, path="www/clock.js", content=CARD, expected_hash="")
    rid = json.loads(_text(content))["recovery_id"]
    receipt = json.loads(_text((await _call_tool("restore_configuration", {"recovery_id": rid, "side": "before"}, key, hass, data))[0]))
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(EDITED)
    content, outcome, _ = await _call_tool("restore_configuration", {
        "recovery_id": rid, "side": "before",
        "snapshot_digest": receipt["snapshot_digest"], "target_fingerprint": receipt["target_fingerprint"],
    }, key, hass, data)
    assert outcome == "invalid_request" and _read(path) == EDITED


async def test_a_write_the_folder_refuses_changes_nothing_and_blocks_nothing(hass, config):
    """Home Assistant's writer raises its own error for a full disk or a read-only folder: nothing was written."""
    data, www = _data(), os.path.join(config, "www")
    os.chmod(www, 0o555)
    try:
        content, outcome, _ = await _call(hass, _key(), data, path="www/a.js", content=CARD, expected_hash="")
    finally:
        os.chmod(www, 0o755)
    assert outcome == "invalid_request" and "nothing changed" in _text(content)
    assert [row["phase"] for row in data.config_recovery.records()] == ["not_applied"]
    content, outcome, _ = await _call(hass, _key(), data, path="www/a.js", content=CARD, expected_hash="")
    assert outcome == "allowed", _text(content)


async def test_the_history_names_the_file_that_was_written(hass, config):
    data = _data()
    os.symlink(os.path.join(config, "themes"), os.path.join(config, "www", "shared"))
    for path, written in (("www/a.js ", "www/a.js"), ("www/shared/b.txt", "www/shared/b.txt")):
        content, outcome, _ = await _call(hass, _key(), data, path=path, content=CARD, expected_hash="")
        assert outcome == "allowed", _text(content)
        version = data.versions.list_recent()[0]
        assert os.path.realpath(os.path.join(config, version.resource_id)) == os.path.realpath(os.path.join(config, written))


@pytest.mark.parametrize(("configuration", "path", "outcome"), [
    ("shell_command: !include www/cmds.yaml\n", "www/cmds.yaml", "invalid_request"),
    ("automation: !include_dir_merge_list themes/\n", "themes/night.yaml", "invalid_request"),
    ("frontend: !include themes/frontend.yaml\n", "themes/frontend.yaml", "invalid_request"),
    ("frontend:\n  themes: !include_dir_merge_named themes\n", "themes/night.yaml", "allowed"),
    ("logger:\n", "www/cmds.yaml", "allowed"),
])
async def test_a_file_the_configuration_loads_belongs_to_the_yaml_tools(hass, config, configuration, path, outcome):
    """The YAML tools review what a configuration file does; a theme is the only one write_file may change."""
    with open(os.path.join(config, "configuration.yaml"), "w", encoding="utf-8") as stream:
        stream.write(configuration)
    content, result, _ = await _call(hass, _key(), _data(), path=path, content="wipe: 'echo hi'\n", expected_hash="")
    assert result == outcome, _text(content)
    assert (_read(os.path.join(config, path)) is not None) is (outcome == "allowed")
