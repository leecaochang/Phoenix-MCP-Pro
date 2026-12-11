"""add_esphome_component, the automation tools, create_esphome_device and restore_esphome_version.

Cases run through the real dispatcher, Confirm gate and approved executor, against device files in
a temporary ESPHome folder. The Device Builder is faked at the client seam with one that keeps the
1.28.1 contracts these tools rely on: add_component with a draft `yaml` merges without saving,
update_config saves only while the file holds `expected`, the automation commands answer a line
splice and save only with save true (guarded by `expected`), create refuses a name in use, and
version_history serves listed versions and restores one by sha.
"""

from __future__ import annotations

import asyncio
import json
import os
import textwrap
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.util.dt import utcnow

from custom_components.phoenix_mcp import catalog_text
from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, PermissionNode, PermissionTree
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.edition import EDITION
from custom_components.phoenix_mcp.esphome_builder import (
    _ALLOWED_COMMANDS, BuilderCommandError, BuilderResult, BuilderUnavailable,
)
from custom_components.phoenix_mcp.esphome_yaml import apply_line_splice
from custom_components.phoenix_mcp.pro.esphome_draft import esphome_builder_dry_run
from custom_components.phoenix_mcp.tool_catalog import build_mcp_tool_list
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool
from custom_components.phoenix_mcp.version_store import VersionStore
from tests.runtime_fixtures import DEVICE_YAML, FakeBuilder, esphome_entry, esphome_runtime, firmware_dash

FILE = "rf-blaster1.yaml"
_DASHBOARD = "custom_components.phoenix_mcp.tools.esphome._esphome_dashboard"
_COMMAND = "custom_components.phoenix_mcp.tools.esphome.async_builder_command"
PLANTED = ("REALAPIKEY", "realotapassword", "OLDROTATEDPASS99")
TOOLS = ("add_esphome_component", "set_esphome_automation", "delete_esphome_automation", "create_esphome_device",
         "restore_esphome_version")
AUTO_YAML = DEVICE_YAML + "\nscript:\n  - id: blink\n    then:\n      - logger.log: blink\n"
DHT_BLOCK = "\nsensor:\n  - platform: dht\n    pin: GPIO4\n"
SHA_OLD = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
SHA_NEW = "b1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
OLD_VERSION = DEVICE_YAML.replace("realotapassword", "OLDROTATEDPASS99").replace("baud_rate: 9600", "baud_rate: 4800")
GENERATED = 'esphome:\n  name: {name}\n\napi:\n  encryption:\n    key: "GENERATEDKEY0123456789abcdefghijklmnopqrstu="\n' \
            "\nwifi:\n  ssid: !secret wifi_ssid\n  password: !secret wifi_password\n"

# Approval summaries the core catalog does not carry yet; a no-op once it does.
_SUMMARIES = {
    "esphome_component.add": "Add {component} to ESPHome device file '{file}'",
    "esphome_component.add.device": "Add {component} to ESPHome device file '{file}' for {device} (entities: {count})",
    "esphome_automation.set": "Save automation {automation} in ESPHome device file '{file}'",
    "esphome_automation.set.device": "Save automation {automation} in ESPHome device file '{file}' for {device} (entities: {count})",
    "esphome_automation.delete": "Remove automation {automation} from ESPHome device file '{file}'",
    "esphome_automation.delete.device": "Remove automation {automation} from ESPHome device file '{file}' for {device} (entities: {count})",
    "esphome_device.create": "Create ESPHome device file '{file}' for a new device {name}",
    "esphome_version.restore": "Restore ESPHome device file '{file}' to version {version}",
    "esphome_version.restore.device": "Restore ESPHome device file '{file}' for {device} to version {version} (entities: {count})",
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
    base = {"cap_esphome_yaml": "allow", "cap_diagnostics": "allow", **caps}
    return AccessKeyRecord(
        id=str(uuid.uuid4()), name="t", access_key_hash="x", created_at=utcnow(), created_by="u",
        permissions=tree or PermissionTree(domains={"sensor": PermissionNode(state="GREEN")}),
        edition_caps={"cap_esphome_write": mode}, **base,
    )


def _outside() -> AccessKeyRecord:
    return _key(tree=PermissionTree(domains={"light": PermissionNode(state="GREEN")}))


def _data() -> PhoenixData:
    return PhoenixData(store=ApprovalStore(), rate_limiter=MagicMock(), audit=MagicMock(), versions=VersionStore())


def _text(result) -> str:
    return result[0]["content"][0]["text"]


def _body(result) -> dict:
    return json.loads(_text(result))


def _read(path) -> str | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", newline="") as stream:
        return stream.read()


def _write(path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as stream:
        stream.write(text)


def _clean(value) -> None:
    dumped = json.dumps(value, default=str)
    for planted in PLANTED:
        assert planted not in dumped, planted


def _blink_lines(text: str) -> tuple[int, int] | None:
    lines = text.splitlines(keepends=True)
    try:
        first = lines.index("  - id: blink\n") + 1
    except ValueError:
        return None
    last = first
    while last < len(lines) and lines[last].startswith("    "):
        last += 1
    return first, last


def _rows(text: str) -> list[dict]:
    found = _blink_lines(text)
    if found is None:
        return []
    first, last = found
    raw = textwrap.dedent("".join(text.splitlines(keepends=True)[first - 1:last]))
    return [{"location": {"kind": "script", "id": "blink"}, "label": "blink", "from_line": first, "to_line": last,
             "raw_yaml": raw, "automation": {"actions": []}}]


def _render(text: str, args: dict, deleting: bool) -> dict:
    """The splice the Builder's writer answers: replace the row, insert after the file, or remove the row."""
    loc = args["location"]
    rows = [row for row in _rows(text) if row["location"] == loc]
    if args.get("expected") is not None:
        if not rows or rows[0]["raw_yaml"].rstrip("\n") != args["expected"].rstrip("\n"):
            raise BuilderCommandError("precondition_failed", f"differs\n{text}")
    if deleting:
        if not rows:
            raise BuilderCommandError("invalid_args", "no automation there")
        return {"fromLine": rows[0]["from_line"], "toLine": rows[0]["to_line"], "replacement": ""}
    body = "".join(f"      - {action['action_id']}: {next(iter(action.get('params', {}).values()), 'x')}\n"
                   for action in args["automation"]["actions"])
    replacement = f"  - id: {loc['id']}\n    then:\n{body}"
    if rows:
        return {"fromLine": rows[0]["from_line"], "toLine": rows[0]["to_line"], "replacement": replacement}
    count = len(text.splitlines())
    return {"fromLine": count + 1, "toLine": count, "replacement": replacement}


BUILDER_VERSION = "1.28.1"


class Builder(FakeBuilder):
    """A Device Builder that keeps the write contracts on the real folder."""

    def __init__(self, root, *, block: str = DHT_BLOCK, versions: dict | None = None, **by_command) -> None:
        self.versions = versions if versions is not None else {FILE: {SHA_OLD: OLD_VERSION, SHA_NEW: DEVICE_YAML}}

        def update(args):
            path = root / args["configuration"]
            if not path.exists():
                raise BuilderCommandError("not_found", "File not found")
            current = _read(path)
            if current.rstrip("\n") != args["expected"].rstrip("\n"):
                raise BuilderCommandError("precondition_failed", f"differs\n+{current}")
            _write(path, args["content"])

        def add_component(args):
            if not isinstance(args.get("yaml"), str):
                raise AssertionError("add_component without a draft would save")
            return {"yaml": args["yaml"] + block}

        def parse(args):
            return _rows(args["yaml"] if "yaml" in args else _read(root / args["configuration"]))

        def automation(deleting):
            def handler(args):
                if args.get("save"):
                    assert "yaml" not in args
                    path = root / args["configuration"]
                    text = _read(path)
                    diff = _render(text, args, deleting)
                    _write(path, apply_line_splice(text, diff["fromLine"], diff["toLine"], diff["replacement"]))
                    return {"yaml_diff": diff}
                assert args["save"] is False and isinstance(args["yaml"], str)
                return {"yaml_diff": _render(args["yaml"], args, deleting)}
            return handler

        def create(args):
            path = root / f"{args['name']}.yaml"
            if path.exists():
                raise BuilderCommandError("already_exists", "exists")
            _write(path, GENERATED.format(name=args["name"]))
            return {"configuration": f"{args['name']}.yaml", "warning": None}

        def list_versions(args):
            return [{"sha": sha, "short_sha": sha[:7], "author": "ESPHome Device Builder", "timestamp": 1,
                     "message": f"Edit {args['configuration']}"} for sha in self.versions.get(args["configuration"], {})]

        def get_version(args):
            content = self.versions.get(args["configuration"], {}).get(args["sha"])
            if content is None:
                raise BuilderCommandError("not_found", "absent")
            return {"configuration": args["configuration"], "sha": args["sha"], "content": content}

        def restore(args):
            content = self.versions[args["configuration"]][args["sha"]]
            _write(root / args["configuration"], content)
            return {"configuration": args["configuration"], "restored_from": args["sha"], "content": content}

        def never(args):
            raise AssertionError("version_history/get_diff returns raw lines and is never sent")

        super().__init__(**{
            "firmware/get_jobs": [], "devices/list": BuilderResult(result=[], server_version=BUILDER_VERSION),
            "devices/update_config": update, "devices/add_component": add_component,
            "automations/parse": parse, "automations/upsert": automation(False), "automations/delete": automation(True),
            "devices/create": create, "version_history/list_versions": list_versions,
            "version_history/get_version": get_version, "version_history/restore": restore,
            "version_history/get_diff": never, **by_command,
        })

    def all_args(self, command: str) -> list[dict]:
        return [args for name, args in self.calls if name == command]


async def _run(tool: str, args: dict, key, hass, data, builder, *, dash=True):
    with patch(_DASHBOARD, return_value=firmware_dash() if dash else None), patch(_COMMAND, builder):
        return await _call_tool(tool, args, key, hass, data)


async def _approve(tool: str, approval, key, hass, data, builder):
    args = approval["args"] if isinstance(approval, dict) else approval.args
    with patch(_DASHBOARD, return_value=firmware_dash()), patch(_COMMAND, builder):
        return await async_execute_approved_tool(tool, args, key, hass, data)


def _device(hass, esphome_entries):
    return esphome_entry(hass, esphome_entries, runtime=esphome_runtime(), data={"device_name": "rf-blaster1"})


_COMPONENT = {"file": FILE, "component_id": "sensor.dht", "fields": {"pin": "GPIO4"}}
_SET = {"file": FILE, "location": {"kind": "script", "id": "blink"},
        "automation": {"actions": [{"action_id": "logger.log", "params": {"message": "hello"}}]}}
_DELETE = {"file": FILE, "location": {"kind": "script", "id": "blink"}}
_CREATE = {"name": "garage-sensor"}
_RESTORE = {"file": FILE, "sha": SHA_OLD}
_ARGS = {"add_esphome_component": _COMPONENT, "set_esphome_automation": _SET, "delete_esphome_automation": _DELETE,
         "create_esphome_device": _CREATE, "restore_esphome_version": _RESTORE}


# ---------------------------------------------------------------------------
# Capabilities, listing and the allowlist
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
async def test_denied_by_default_and_never_opened_by_pass_through(hass, esphome_dir, tool):
    for key in (_key("deny"), _key("deny", pass_through=True)):
        builder = Builder(esphome_dir)
        result = await _run(tool, _ARGS[tool], key, hass, _data(), builder)
        assert result[1] == "denied" and "Forbidden" in _text(result)
        assert builder.calls == []
    assert _read(esphome_dir / FILE) == DEVICE_YAML


@pytest.mark.parametrize("tool", TOOLS)
async def test_each_tool_needs_the_authoring_capability_too(hass, esphome_dir, tool):
    builder = Builder(esphome_dir)
    result = await _run(tool, _ARGS[tool], _key(cap_esphome_yaml="deny"), hass, _data(), builder)
    assert result[1] == "denied" and builder.calls == []


async def test_the_tools_are_listed_only_for_a_key_holding_the_capability(hass, esphome_dir):
    data = _data()
    data.hass = hass
    with patch(_DASHBOARD, return_value=firmware_dash()):
        assert not set(TOOLS) & {tool["name"] for tool in build_mcp_tool_list(_key("deny"), data)}
        assert set(TOOLS) <= {tool["name"] for tool in build_mcp_tool_list(_key("allow"), data)}


def test_the_write_commands_are_allowed_and_the_raw_ones_are_not():
    for command in ("devices/add_component", "automations/upsert", "automations/delete", "devices/create",
                    "version_history/restore"):
        assert command in EDITION.builder_commands and command in _ALLOWED_COMMANDS
    for command in ("version_history/get_diff", "config/set_wifi_credentials", "devices/delete", "devices/get_config"):
        assert command not in _ALLOWED_COMMANDS


@pytest.mark.parametrize("command,args", [
    ("devices/add_component", {"configuration": FILE, "component_id": "x"}),
    ("automations/upsert", {"configuration": FILE, "yaml": "a: 1\n", "save": True}),
    ("automations/upsert", {"configuration": FILE, "yaml": "a: 1\n"}),
    ("automations/delete", {"configuration": FILE, "save": False}),
    ("devices/update_config", {"configuration": FILE, "yaml": "a: 1\n", "save": False}),
])
async def test_a_dry_run_can_never_take_a_shape_that_saves(hass, command, args):
    builder = FakeBuilder()
    with patch(_COMMAND, builder), pytest.raises(ValueError):
        await esphome_builder_dry_run(hass, "http://builder", command, args)
    assert builder.calls == []


@pytest.mark.parametrize("version", ["1.24.9", "", "not-a-version"])
async def test_a_builder_too_old_to_preview_is_never_sent_a_dry_run(hass, version):
    """Before 1.25.0 add_component ignores the draft and saves, so the preview would be a write."""
    builder = FakeBuilder(**{"devices/list": BuilderResult(result=[], server_version=version)})
    with patch(_COMMAND, builder), pytest.raises(BuilderCommandError) as raised:
        await esphome_builder_dry_run(hass, "http://builder", "devices/add_component",
                                      {"configuration": FILE, "component_id": "x", "yaml": "a: 1\n"})
    assert raised.value.error_code == "builder_too_old"
    assert builder.commands == ["devices/list"]


# ---------------------------------------------------------------------------
# add_esphome_component
# ---------------------------------------------------------------------------


async def test_a_component_is_previewed_by_a_dry_run_and_the_approval_saves_exactly_it(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _run("add_esphome_component", _COMPONENT, key, hass, data, builder)
    assert result[1] == "pending_approval" and "devices/update_config" not in builder.commands
    assert builder.args_for("devices/add_component") == {
        "configuration": FILE, "component_id": "sensor.dht", "fields": {"pin": "GPIO4"}, "yaml": DEVICE_YAML}
    (approval,) = data.store.pending
    diff = approval["diff"]
    assert diff["summary_key"] == "diff.esphome_component.add.device"
    assert diff["summary_params"] == {"file": FILE, "component": "sensor.dht", "device": "rf-blaster1", "count": 1}
    # Review shows the file as written; the agent's reply stays clean.
    assert "REALAPIKEY" in diff["before"] and "platform: dht" in diff["after"]
    assert diff["preview"]["flashes_device"] is False
    _clean(result[0])
    result = await _approve("add_esphome_component", approval, key, hass, data, builder)
    assert result[1] == "allowed" and _body(result)["verified"] is True
    _clean(_body(result))
    assert _read(esphome_dir / FILE) == DEVICE_YAML + DHT_BLOCK
    assert builder.args_for("devices/update_config") == {
        "configuration": FILE, "content": DEVICE_YAML + DHT_BLOCK, "expected": DEVICE_YAML}
    assert all(isinstance(args.get("yaml"), str) for args in builder.all_args("devices/add_component"))
    (version,) = data.versions.list_for("esphome_yaml", FILE)
    assert version.action == "edit" and version.after["content"] == DEVICE_YAML + DHT_BLOCK


async def test_a_component_file_changed_while_pending_is_refused(hass, esphome_dir):
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    await _run("add_esphome_component", _COMPONENT, key, hass, data, builder)
    _write(esphome_dir / FILE, DEVICE_YAML + "logger:\n")
    result = await _approve("add_esphome_component", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and "devices/update_config" not in builder.commands
    assert _read(esphome_dir / FILE) == DEVICE_YAML + "logger:\n"


async def test_a_merge_that_differs_when_approved_is_refused(hass, esphome_dir):
    data, key = _data(), _key("confirm")
    await _run("add_esphome_component", _COMPONENT, key, hass, data, Builder(esphome_dir))
    other = Builder(esphome_dir, block="\nsensor:\n  - platform: dht\n    pin: GPIO5\n")
    result = await _approve("add_esphome_component", data.store.pending[0], key, hass, data, other)
    assert result[1] == "invalid_request" and "devices/update_config" not in other.commands


async def test_the_compare_and_swap_refusal_is_a_conflict_and_never_relays_the_file(hass, esphome_dir):
    def racing(args):
        raise BuilderCommandError("precondition_failed", f"differs\n+{DEVICE_YAML}")

    builder = Builder(esphome_dir, **{"devices/update_config": racing})
    result = await _run("add_esphome_component", _COMPONENT, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "nothing was written" in _text(result)
    _clean(_text(result))
    assert _read(esphome_dir / FILE) == DEVICE_YAML


@pytest.mark.parametrize("block,fragment", [
    ('\nwifi_extra:\n  ap:\n    password: "Gen3r4tedHotspot"\n', "credential inline"),
    ("\nhttp_request:\n  url: https://admin:letmein123@example.com\n", "credential inline"),
    ("\nmqtt:\n  password: !secret not_defined_here\n", "does not define"),
    ("\nlogger:\n  level: <redacted>\n", "masked value"),
])
async def test_a_merge_adding_a_credential_is_refused_before_any_approval(hass, esphome_dir, block, fragment):
    data, builder = _data(), Builder(esphome_dir, block=block)
    result = await _run("add_esphome_component", _COMPONENT, _key("confirm"), hass, data, builder)
    assert result[1] == "invalid_request" and fragment in _text(result), _text(result)
    assert data.store.pending == [] and "devices/update_config" not in builder.commands
    assert "letmein123" not in _text(result) and "Gen3r4ted" not in _text(result)


async def test_a_defined_secret_reference_is_accepted(hass, esphome_dir):
    builder = Builder(esphome_dir, block="\nmqtt:\n  password: !secret wifi_password\n")
    result = await _run("add_esphome_component", _COMPONENT, _key(), hass, _data(), builder)
    assert result[1] == "allowed" and _read(esphome_dir / FILE).endswith("password: !secret wifi_password\n")


@pytest.mark.parametrize("args", [
    {**_COMPONENT, "fields": {"password": "<redacted>"}},
    {**_COMPONENT, "fields": {"key": "__PHOENIX_REDACTED__api.encryption.key__"}},
    {**_COMPONENT, "component_id": "bad id!"},
    {**_COMPONENT, "fields": ["not", "an", "object"]},
])
async def test_bad_component_arguments_are_refused_before_the_builder(hass, esphome_dir, args):
    builder = Builder(esphome_dir)
    result = await _run("add_esphome_component", args, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and builder.calls == []


async def test_a_component_already_there_adds_nothing(hass, esphome_dir):
    builder = Builder(esphome_dir, block="")
    result = await _run("add_esphome_component", _COMPONENT, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "added nothing" in _text(result)


async def test_an_unanswered_save_is_uncertain_and_never_retried(hass, esphome_dir):
    builder = Builder(esphome_dir, **{"devices/update_config": BuilderUnavailable("gone")})
    result = await _run("add_esphome_component", _COMPONENT, _key(), hass, _data(), builder)
    body = json.loads(_text(result))
    assert result[1] == "invalid_request" and body["status"] == "unknown" and body["retry_safe"] is False
    assert builder.commands.count("devices/update_config") == 1 and body["file_matches_write"] is False


async def test_a_component_outside_the_scope_looks_like_a_missing_file(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    replies = []
    for file in (FILE, "absent.yaml"):
        builder = Builder(esphome_dir)
        result = await _run("add_esphome_component", {**_COMPONENT, "file": file}, _outside(), hass, _data(), builder)
        replies.append(_text(result))
        assert result[1] in ("denied", "not_found") and builder.calls == []
    assert len(set(replies)) == 1


async def test_a_merge_pointing_the_file_at_another_device_needs_that_device_in_scope(hass, esphome_dir, esphome_entries):
    """The ownership rule reads the file as the change leaves it, not only as it is."""
    esphome_entry(hass, esphome_entries, entity_ids=("light.porch_lamp",), runtime=esphome_runtime(),
                  data={"device_name": "porch-lamp"})
    _write(esphome_dir / "spare.yaml", "esphome:\n  name: spare\n")
    builder = Builder(esphome_dir, block="\nwifi:\n  use_address: porch-lamp.local\n")
    key = _key(tree=PermissionTree(domains={"sensor": PermissionNode(state="GREEN")}))
    result = await _run("add_esphome_component", {**_COMPONENT, "file": "spare.yaml"}, key, hass, _data(), builder)
    assert result[1] == "denied" and "devices/update_config" not in builder.commands


TEMPLATE = ("substitutions:\n  name: new-proxy\npackages:\n  proxy: github://esphome/bluetooth-proxies/esp32-generic/"
            "esp32-generic.yaml@main\nesphome:\n  name: ${name}\n")


def _validated(address: str = "new-proxy.local") -> BuilderResult:
    """devices/validate output as the Builder prints it: the merged configuration, then the verdict."""
    return BuilderResult(success=True, exit_code=0, output=(
        "INFO Reading configuration /config/esphome/new-proxy.yaml...\nesphome:\n  name: new-proxy\n"
        f"wifi:\n  use_address: {address}\nINFO Configuration is valid!\n"))


@pytest.mark.parametrize("tool, args", [
    ("add_esphome_component", {"file": "new-proxy.yaml", "component_id": "sensor.dht", "fields": {"pin": "GPIO4"}}),
    ("set_esphome_automation", {"file": "new-proxy.yaml", "location": {"kind": "script", "id": "blink"},
                                "automation": {"actions": [{"action_id": "logger.log", "params": {"message": "hello"}}]}}),
])
async def test_a_template_built_file_is_writable_once_the_builder_names_its_device(
        hass, esphome_dir, esphome_entries, tool, args):
    """A file whose device only its packages could name follows the Builder's merged configuration."""
    _device(hass, esphome_entries)
    _write(esphome_dir / "new-proxy.yaml", TEMPLATE + ("\nscript:\n  - id: blink\n    then:\n      - logger.log: blink\n"
                                                       if tool == "set_esphome_automation" else ""))
    builder = Builder(esphome_dir, **{"devices/validate": _validated()})
    data = _data()
    result = await _run(tool, args, _outside(), hass, data, builder)
    assert result[1] == "allowed", _text(result)
    assert "devices/validate" in builder.commands


async def test_without_the_builder_answer_a_template_built_file_stays_out_of_reach(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    _write(esphome_dir / "new-proxy.yaml", TEMPLATE)
    builder = Builder(esphome_dir, **{"devices/validate": BuilderResult(success=False, exit_code=2, output="ERROR x\n")})
    result = await _run("add_esphome_component", {**_COMPONENT, "file": "new-proxy.yaml"}, _outside(), hass, _data(), builder)
    assert result[1] == "denied" and "devices/update_config" not in builder.commands


async def test_a_template_built_file_whose_package_points_at_an_adopted_device_needs_it(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    _write(esphome_dir / "new-proxy.yaml", TEMPLATE)
    builder = Builder(esphome_dir, **{"devices/validate": _validated("rf-blaster1.local")})
    result = await _run("add_esphome_component", {**_COMPONENT, "file": "new-proxy.yaml"}, _outside(), hass, _data(), builder)
    assert result[1] == "denied" and "devices/update_config" not in builder.commands


async def test_a_change_to_the_packages_of_a_template_built_file_keeps_the_strict_rule(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    _write(esphome_dir / "new-proxy.yaml", TEMPLATE)
    builder = Builder(esphome_dir, block="\npackages:\n  extra: !include extra.yaml\n",
                      **{"devices/validate": _validated()})
    result = await _run("add_esphome_component", {**_COMPONENT, "file": "new-proxy.yaml"}, _outside(), hass, _data(), builder)
    assert result[1] == "denied" and "devices/update_config" not in builder.commands


_REMOTE = "\nexternal_components:\n  - source: https://example.com/x\n"
_HIDDEN = "\ntext_sensor:\n  - platform: homeassistant\n    id: relay\n    entity_id: lock.hidden\n"


@pytest.mark.parametrize("tool", ["add_esphome_component", "restore_esphome_version", "set_esphome_automation"])
@pytest.mark.parametrize("added,outcome", [
    (_REMOTE, "pending_approval"), (_HIDDEN, "denied"), ("\nsensor: !include ../secrets.yaml\n", "invalid_request"),
    ("\nlogger:\n", "allowed"),
])
async def test_each_previewed_change_is_judged_by_the_file_it_leaves(hass, esphome_dir, tool, added, outcome, monkeypatch):
    """The Builder writes the new text, so what it adds is judged on the result, whichever tool asked."""
    hass.states.async_set("lock.hidden", "locked")
    before = AUTO_YAML if tool == "set_esphome_automation" else DEVICE_YAML
    _write(esphome_dir / FILE, before)
    builder = Builder(esphome_dir, block=added, versions={FILE: {SHA_OLD: DEVICE_YAML + added, SHA_NEW: DEVICE_YAML}})
    if tool == "set_esphome_automation":
        # The Builder's splice also writes the added text, as a trigger's own options would.
        render = _render
        monkeypatch.setitem(globals(), "_render", lambda text, args, deleting: {
            **(diff := render(text, args, deleting)), "replacement": diff["replacement"] + added.lstrip("\n")})
    data, key = _data(), _key("allow")
    result = await _run(tool, _ARGS[tool], key, hass, data, builder)
    assert result[1] == outcome, _text(result[0])
    assert (_read(esphome_dir / FILE) == before) is (outcome != "allowed")
    if outcome == "pending_approval":
        assert data.store.pending[0]["diff"]["reviewed_actions_key"] == [{"key": "reviewText.reviewed.outsideCode"}]
        result = await _approve(tool, data.store.pending[0], key, hass, data, builder)
        assert result[1] == "allowed" and "external_components" in _read(esphome_dir / FILE)


@pytest.mark.parametrize("location,label", [
    ({"kind": "script", "id": "blink"}, "script.blink"), ({"kind": "interval", "index": 2}, "interval[2]"),
    ({"kind": "component_on", "component_id": "button_1", "trigger": "on_press"}, "button_1.on_press"),
    ({"kind": "component_on", "component_id": "button_1", "trigger": "on_press", "index": 1}, "button_1.on_press[1]"),
    ({"kind": "component_action", "component_id": "valve", "field": "open_action"}, "valve.open_action"),
    ({"kind": "device_on", "trigger": "on_boot", "index": None}, "esphome.on_boot"),
    ({"kind": "light_effect", "component_id": "desk", "index": 0}, "desk.effects[0]"),
    ({"kind": "api_action", "action_name": "open_door"}, "api.actions.open_door"),
])
def test_an_automation_is_named_by_its_place_and_not_in_english(location, label):
    """The name goes into a translated title, so it holds only the file's own option names."""
    from custom_components.phoenix_mcp.pro.esphome_automation import esphome_location_label

    assert esphome_location_label(location) == label


# ---------------------------------------------------------------------------
# set_esphome_automation and delete_esphome_automation
# ---------------------------------------------------------------------------


async def test_a_replaced_automation_saves_with_save_true_and_the_parsed_expected(hass, esphome_dir):
    _write(esphome_dir / FILE, AUTO_YAML)
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _run("set_esphome_automation", _SET, key, hass, data, builder)
    assert result[1] == "pending_approval"
    (dry,) = builder.all_args("automations/upsert")
    raw = _rows(AUTO_YAML)[0]["raw_yaml"]
    assert dry["save"] is False and dry["yaml"] == AUTO_YAML and dry["expected"] == raw
    assert builder.args_for("automations/parse") == {"configuration": FILE, "yaml": AUTO_YAML}
    (approval,) = data.store.pending
    diff = approval["diff"]
    assert diff["summary_key"] == "diff.esphome_automation.set"
    assert diff["summary_params"] == {"file": FILE, "automation": "script.blink"}
    assert "logger.log: hello" in diff["after"] and diff["preview"]["replaces"] is True
    assert "REALAPIKEY" in diff["before"]
    _clean(result[0])
    result = await _approve("set_esphome_automation", approval, key, hass, data, builder)
    assert result[1] == "allowed" and _body(result)["verified"] is True
    saves = [args for args in builder.all_args("automations/upsert") if args["save"]]
    assert saves == [{"configuration": FILE, "location": {"kind": "script", "id": "blink"}, "save": True,
                      "automation": _SET["automation"], "expected": raw}]
    assert _read(esphome_dir / FILE).endswith("    then:\n      - logger.log: hello\n")
    _clean(_body(result))


async def test_a_new_automation_is_inserted_without_expected(hass, esphome_dir):
    _write(esphome_dir / FILE, AUTO_YAML)
    builder = Builder(esphome_dir)
    args = {**_SET, "location": {"kind": "script", "id": "fade"}}
    result = await _run("set_esphome_automation", args, _key(), hass, _data(), builder)
    assert result[1] == "allowed", _text(result)
    (save,) = [a for a in builder.all_args("automations/upsert") if a["save"]]
    assert "expected" not in save and "yaml" not in save
    assert _read(esphome_dir / FILE) == AUTO_YAML + "  - id: fade\n    then:\n      - logger.log: hello\n"


AUTO_TWO = AUTO_YAML + "  - id: other\n    then:\n      - logger.log: other\n"


async def test_a_deleted_automation_goes_through_a_dry_run_then_a_guarded_save(hass, esphome_dir):
    _write(esphome_dir / FILE, AUTO_TWO)
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _run("delete_esphome_automation", _DELETE, key, hass, data, builder)
    assert result[1] == "pending_approval"
    assert data.store.pending[0]["diff"]["summary_key"] == "diff.esphome_automation.delete"
    result = await _approve("delete_esphome_automation", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "allowed" and _body(result)["deleted"] is True
    calls = builder.all_args("automations/delete")
    assert [c["save"] for c in calls] == [False, False, True]
    assert calls[-1]["expected"] == _rows(AUTO_TWO)[0]["raw_yaml"] and "yaml" not in calls[-1]
    text = _read(esphome_dir / FILE)
    assert "id: blink" not in text and "id: other" in text and "devices/update_config" not in builder.commands


async def test_deleting_the_last_automation_also_drops_the_section_it_empties(hass, esphome_dir):
    """The Builder's delete would leave `script:` with nothing under it, which ESPHome rejects."""
    _write(esphome_dir / FILE, AUTO_YAML)
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _run("delete_esphome_automation", _DELETE, key, hass, data, builder)
    assert result[1] == "pending_approval"
    diff = data.store.pending[0]["diff"]
    assert "script:" in diff["before"] and "script:" not in diff["after"], "the review shows the section going too"
    result = await _approve("delete_esphome_automation", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "allowed" and _body(result)["verified"] is True
    assert _read(esphome_dir / FILE) == DEVICE_YAML
    assert [c["save"] for c in builder.all_args("automations/delete")] == [False, False]
    (write,) = builder.all_args("devices/update_config")
    assert write["expected"] == AUTO_YAML and write["content"] == DEVICE_YAML


@pytest.mark.parametrize("before, after, kept", [
    ("a: 1\ninterval:\n  - interval: 1s\n", "a: 1\ninterval:\n", "a: 1\n"),
    ("a: 1\n\ninterval:\n  - interval: 1s\n", "a: 1\n\ninterval:\n", "a: 1\n"),
    ("esphome:\n  name: x\n  on_boot:\n    - logger.log: a\n", "esphome:\n  name: x\n  on_boot:\n",
     "esphome:\n  name: x\n"),
    ("a: 1\nlogger:\n", "a: 1\nlogger:\n", "a: 1\nlogger:\n"),
    ("a: 1\nscript:\n  - id: x\n", "a: 1\nscript:\n  - id: y\n", "a: 1\nscript:\n  - id: y\n"),
], ids=["top_level", "blank_line_before", "nested", "already_empty", "still_holds_one"])
def test_only_a_section_the_delete_emptied_is_dropped(before, after, kept):
    from custom_components.phoenix_mcp.pro.esphome_automation import esphome_drop_emptied
    assert esphome_drop_emptied(before, after) == kept


async def test_deleting_an_absent_automation_is_refused(hass, esphome_dir):
    builder = Builder(esphome_dir)
    result = await _run("delete_esphome_automation", _DELETE, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "no automation at that location" in _text(result)
    assert "automations/delete" not in builder.commands


async def test_an_automation_file_changed_while_pending_is_refused(hass, esphome_dir):
    _write(esphome_dir / FILE, AUTO_YAML)
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    await _run("set_esphome_automation", _SET, key, hass, data, builder)
    _write(esphome_dir / FILE, AUTO_YAML + "# a person's edit\n")
    result = await _approve("set_esphome_automation", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and not [a for a in builder.all_args("automations/upsert") if a["save"]]
    assert _read(esphome_dir / FILE) == AUTO_YAML + "# a person's edit\n"


async def test_the_file_is_compared_once_more_just_before_the_save(hass, esphome_dir):
    """The save has no whole-file guard, so a change after the executor's preview stops it."""
    _write(esphome_dir / FILE, AUTO_YAML)
    seen = []
    plain = Builder(esphome_dir)

    def dry_then_edit(args):
        seen.append(args)
        reply = plain.by_command["automations/upsert"](args)
        if len(seen) == 2:
            _write(esphome_dir / FILE, AUTO_YAML + "logger:\n")
        return reply

    builder = Builder(esphome_dir, **{"automations/upsert": dry_then_edit})
    result = await _run("set_esphome_automation", _SET, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "nothing was written" in _text(result)
    assert [a["save"] for a in seen] == [False, False]


async def test_a_guarded_save_the_builder_refuses_is_a_conflict(hass, esphome_dir):
    _write(esphome_dir / FILE, AUTO_YAML)
    plain = Builder(esphome_dir)

    def refuse_save(args):
        if args["save"]:
            raise BuilderCommandError("precondition_failed", f"differs\n{DEVICE_YAML}")
        return plain.by_command["automations/upsert"](args)

    builder = Builder(esphome_dir, **{"automations/upsert": refuse_save})
    result = await _run("set_esphome_automation", _SET, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "nothing was written" in _text(result)
    _clean(_text(result))


@pytest.mark.parametrize("code", ["precondition_failed", "invalid_args"])
async def test_a_refused_dry_run_never_relays_the_file(hass, esphome_dir, code):
    _write(esphome_dir / FILE, AUTO_YAML)
    builder = Builder(esphome_dir, **{"automations/upsert": BuilderCommandError(
        code, f"differs\n- password: realotapassword\n+ key: REALAPIKEY123456=\n{DEVICE_YAML}")})
    result = await _run("set_esphome_automation", _SET, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and code in _text(result)
    _clean(_text(result))


async def test_an_unanswered_automation_save_is_uncertain_and_never_retried(hass, esphome_dir):
    _write(esphome_dir / FILE, AUTO_YAML)
    plain = Builder(esphome_dir)

    def gone(args):
        if args["save"]:
            raise BuilderUnavailable("gone")
        return plain.by_command["automations/upsert"](args)

    builder = Builder(esphome_dir, **{"automations/upsert": gone})
    result = await _run("set_esphome_automation", _SET, _key(), hass, _data(), builder)
    body = json.loads(_text(result))
    assert body["status"] == "unknown" and body["retry_safe"] is False
    assert len([a for a in builder.all_args("automations/upsert") if a["save"]]) == 1


async def test_an_automation_writing_a_credential_is_refused(hass, esphome_dir):
    _write(esphome_dir / FILE, AUTO_YAML)
    builder = Builder(esphome_dir)
    args = {**_SET, "automation": {"actions": [
        {"action_id": "http_request.get", "params": {"url": "https://admin:letmein123@example.com"}}]}}
    result = await _run("set_esphome_automation", args, _key("confirm"), hass, _data(), builder)
    assert result[1] == "invalid_request" and "credential inline" in _text(result)
    assert "letmein123" not in _text(result)


@pytest.mark.parametrize("location", [
    {"kind": "nope"}, {"kind": "script"}, {"kind": "script", "id": "a b"}, {"kind": "interval", "index": -1},
    {"kind": "interval", "index": True}, {"kind": "script", "id": "x", "index": 1}, "script",
])
async def test_a_bad_location_is_refused_before_the_builder(hass, esphome_dir, location):
    builder = Builder(esphome_dir)
    result = await _run("delete_esphome_automation", {"file": FILE, "location": location}, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and builder.calls == []


async def test_a_masked_value_in_the_automation_is_refused(hass, esphome_dir):
    builder = Builder(esphome_dir)
    args = {**_SET, "automation": {"actions": [{"action_id": "logger.log", "params": {"message": "<redacted>"}}]}}
    result = await _run("set_esphome_automation", args, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and builder.calls == []


# ---------------------------------------------------------------------------
# create_esphome_device
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("args,payload", [
    ({"name": "garage-sensor"}, {"name": "garage-sensor"}),
    ({"name": "garage-sensor", "friendly_name": "Garage", "board_id": "esp32-c3-devkitm-1"},
     {"name": "garage-sensor", "friendly_name": "Garage", "board_id": "esp32-c3-devkitm-1"}),
])
async def test_create_sends_only_the_name_friendly_name_and_board(hass, esphome_dir, args, payload):
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _run("create_esphome_device", args, key, hass, data, builder)
    assert result[1] == "pending_approval" and builder.calls == []
    (approval,) = data.store.pending
    assert approval["diff"]["summary_key"] == "diff.esphome_device.create"
    assert approval["diff"]["summary_params"] == {"file": "garage-sensor.yaml", "name": "garage-sensor"}
    result = await _approve("create_esphome_device", approval, key, hass, data, builder)
    assert result[1] == "allowed" and _body(result)["verified"] is True
    sent = builder.args_for("devices/create")
    assert sent == payload and not {"ssid", "psk", "file_content", "overwrite"} & set(sent)
    assert "GENERATEDKEY" not in _text(result) and _read(esphome_dir / "garage-sensor.yaml").startswith("esphome:")
    (version,) = data.versions.list_for("esphome_yaml", "garage-sensor.yaml")
    assert version.action == "create" and version.before is None


@pytest.mark.parametrize("extra", [{"ssid": "x"}, {"psk": "x"}, {"file_content": "a: 1\n"}, {"overwrite": True}])
async def test_create_takes_no_credentials_content_or_overwrite(hass, esphome_dir, extra):
    builder = Builder(esphome_dir)
    result = await _run("create_esphome_device", {"name": "garage-sensor", **extra}, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and builder.calls == []


async def test_create_refuses_an_existing_file(hass, esphome_dir):
    builder = Builder(esphome_dir)
    result = await _run("create_esphome_device", {"name": "rf-blaster1"}, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "already exists" in _text(result) and builder.calls == []
    assert _read(esphome_dir / FILE) == DEVICE_YAML


@pytest.mark.parametrize("name", ["Has-Capitals", "under_scores", "-leading", "trailing-", "", "a" * 40, 7,
                                  "dots.in.name", "secrets", "../escape"])
async def test_create_refuses_a_bad_name(hass, esphome_dir, name):
    builder = Builder(esphome_dir)
    result = await _run("create_esphome_device", {"name": name}, _key(), hass, _data(), builder)
    assert result[1] in ("invalid_request", "denied") and builder.calls == []


@pytest.mark.parametrize("args", [{"name": "ok", "friendly_name": "line\nbreak"}, {"name": "ok", "board_id": "a b"},
                                  {"name": "ok", "friendly_name": "<redacted>"}])
async def test_create_refuses_bad_optional_fields(hass, esphome_dir, args):
    builder = Builder(esphome_dir)
    result = await _run("create_esphome_device", args, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and builder.calls == []


async def test_create_follows_cores_rule_for_a_file_no_device_owns(hass, esphome_dir, esphome_entries):
    """A new file states only its name: with no adopted device by that name the capability decides,
    and an adopted device going by that name (its file missing) must be in write scope."""
    _device(hass, esphome_entries)  # rf-blaster1, reached only through sensor entities
    esphome_entry(hass, esphome_entries, entity_ids=("light.porch_lamp",), runtime=esphome_runtime(),
                  data={"device_name": "porch-lamp"})
    builder = Builder(esphome_dir)
    result = await _run("create_esphome_device", _CREATE, _outside(), hass, _data(), builder)
    assert result[1] == "allowed" and builder.commands == ["devices/create"]
    builder = Builder(esphome_dir)
    result = await _run("create_esphome_device", {"name": "porch-lamp"}, _key(), hass, _data(), builder)
    assert result[1] == "denied" and "already goes by this name" in _text(result) and builder.calls == []
    result = await _run("create_esphome_device", {"name": "porch-lamp"}, _outside(), hass, _data(), builder)
    assert result[1] == "allowed" and builder.commands == ["devices/create"]


async def test_create_approved_after_the_scope_shrank_is_refused(hass, esphome_dir, esphome_entries):
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    await _run("create_esphome_device", _CREATE, key, hass, data, builder)
    # Meanwhile a device going by the requested name is adopted, outside the approving key's scope.
    esphome_entry(hass, esphome_entries, entity_ids=("sensor.garage_sensor_rssi",), runtime=esphome_runtime(),
                  data={"device_name": "garage-sensor"})
    result = await _approve("create_esphome_device", data.store.pending[0], _outside(), hass, data, builder)
    assert result[1] == "denied" and builder.calls == []


async def test_create_refused_by_the_builder_writes_nothing_and_an_unanswered_one_is_uncertain(hass, esphome_dir):
    taken = Builder(esphome_dir, **{"devices/create": BuilderCommandError("already_exists", "exists")})
    result = await _run("create_esphome_device", _CREATE, _key(), hass, _data(), taken)
    assert result[1] == "invalid_request" and "already exists" in _text(result)
    gone = Builder(esphome_dir, **{"devices/create": BuilderUnavailable("gone")})
    result = await _run("create_esphome_device", _CREATE, _key(), hass, _data(), gone)
    body = json.loads(_text(result))
    assert body["status"] == "unknown" and body["retry_safe"] is False and body["file_present"] is False
    assert gone.commands.count("devices/create") == 1


# ---------------------------------------------------------------------------
# restore_esphome_version
# ---------------------------------------------------------------------------


async def test_restore_reviews_texts_from_get_version_and_restores_by_sha(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    result = await _run("restore_esphome_version", {"file": FILE, "sha": SHA_OLD[:10]}, key, hass, data, builder)
    assert result[1] == "pending_approval" and "version_history/restore" not in builder.commands
    assert builder.args_for("version_history/get_version") == {"configuration": FILE, "sha": SHA_OLD}
    (approval,) = data.store.pending
    diff = approval["diff"]
    assert diff["summary_key"] == "diff.esphome_version.restore.device"
    assert diff["summary_params"] == {"file": FILE, "version": SHA_OLD[:7], "device": "rf-blaster1", "count": 1}
    assert "baud_rate: 4800" in diff["after"] and "baud_rate: 9600" in diff["before"]
    assert "REALAPIKEY" in diff["before"]
    _clean(result[0])
    result = await _approve("restore_esphome_version", approval, key, hass, data, builder)
    assert result[1] == "allowed" and _body(result)["verified"] is True and _body(result)["restored_from"] == SHA_OLD
    _clean(_body(result))
    assert builder.args_for("version_history/restore") == {"configuration": FILE, "sha": SHA_OLD}
    assert "version_history/get_diff" not in builder.commands
    assert _read(esphome_dir / FILE) == OLD_VERSION
    (version,) = data.versions.list_for("esphome_yaml", FILE)
    assert version.action == "edit" and version.before["content"] == DEVICE_YAML


@pytest.mark.parametrize("sha", ["c0ffee1234", "a1b2c3", "zzzzzzz", 12345])
async def test_restore_takes_only_a_version_the_history_lists(hass, esphome_dir, sha):
    builder = Builder(esphome_dir)
    result = await _run("restore_esphome_version", {"file": FILE, "sha": sha}, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "version_history/restore" not in builder.commands


async def test_restore_of_the_version_the_file_holds_is_refused(hass, esphome_dir):
    builder = Builder(esphome_dir)
    result = await _run("restore_esphome_version", {"file": FILE, "sha": SHA_NEW}, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "already holds" in _text(result)


async def test_restore_changed_while_pending_is_refused(hass, esphome_dir):
    data, key, builder = _data(), _key("confirm"), Builder(esphome_dir)
    await _run("restore_esphome_version", _RESTORE, key, hass, data, builder)
    _write(esphome_dir / FILE, DEVICE_YAML + "logger:\n")
    result = await _approve("restore_esphome_version", data.store.pending[0], key, hass, data, builder)
    assert result[1] == "invalid_request" and "version_history/restore" not in builder.commands


async def test_restore_compares_the_file_just_before_it_is_sent(hass, esphome_dir):
    """The restore command has no expected text, so a change after the executor's preview stops it."""
    from custom_components.phoenix_mcp.pro import esphome_version_restore

    real = esphome_version_restore.esphome_read_now
    reads = []

    def read_then_edit(path):
        reads.append(path)
        if len(reads) == 3:
            # The tool's preview and the executor's have read the file; a person saves it now.
            _write(esphome_dir / FILE, DEVICE_YAML + "logger:\n")
        return real(path)

    builder = Builder(esphome_dir)
    with patch.object(esphome_version_restore, "esphome_read_now", read_then_edit):
        result = await _run("restore_esphome_version", _RESTORE, _key(), hass, _data(), builder)
    assert len(reads) == 3
    assert result[1] == "invalid_request" and "nothing was restored" in _text(result)
    assert "version_history/restore" not in builder.commands
    assert _read(esphome_dir / FILE) == DEVICE_YAML + "logger:\n"


async def test_restoring_a_deleted_file_follows_cores_rule_for_an_unread_file(hass, esphome_dir, esphome_entries):
    _device(hass, esphome_entries)
    versions = {FILE: {}, "gone.yaml": {SHA_OLD: "esphome:\n  name: gone\n"}}
    replies = []
    for file in ("gone.yaml", "absent.yaml"):
        builder = Builder(esphome_dir, versions=versions)
        result = await _run("restore_esphome_version", {"file": file, "sha": SHA_OLD}, _outside(), hass, _data(), builder)
        replies.append(_text(result))
        assert result[1] in ("denied", "not_found") and "version_history/restore" not in builder.commands
    assert len(set(replies)) == 1
    data, builder = _data(), Builder(esphome_dir, versions=versions)
    result = await _run("restore_esphome_version", {"file": "gone.yaml", "sha": SHA_OLD}, _key(), hass, data, builder)
    assert result[1] == "allowed" and _body(result)["recreated"] is True
    assert _read(esphome_dir / "gone.yaml") == "esphome:\n  name: gone\n"
    (version,) = data.versions.list_for("esphome_yaml", "gone.yaml")
    assert version.action == "create" and version.before is None


async def test_restoring_a_version_naming_another_device_needs_that_device_in_scope(hass, esphome_dir, esphome_entries):
    esphome_entry(hass, esphome_entries, entity_ids=("light.porch_lamp",), runtime=esphome_runtime(),
                  data={"device_name": "porch-lamp"})
    _write(esphome_dir / "spare.yaml", "esphome:\n  name: spare\n")
    versions = {"spare.yaml": {SHA_OLD: "esphome:\n  name: porch-lamp\n"}}
    builder = Builder(esphome_dir, versions=versions)
    result = await _run("restore_esphome_version", {"file": "spare.yaml", "sha": SHA_OLD}, _key(), hass, _data(), builder)
    assert result[1] == "denied" and "version_history/restore" not in builder.commands


async def test_a_version_that_does_not_parse_is_not_restored(hass, esphome_dir):
    builder = Builder(esphome_dir, versions={FILE: {SHA_OLD: "api: [unclosed REALAPIKEY\n"}})
    result = await _run("restore_esphome_version", _RESTORE, _key(), hass, _data(), builder)
    assert result[1] == "invalid_request" and "does not parse" in _text(result)
    _clean(_text(result))


async def test_an_unanswered_restore_is_uncertain_and_never_retried(hass, esphome_dir):
    builder = Builder(esphome_dir, **{"version_history/restore": BuilderUnavailable("gone")})
    result = await _run("restore_esphome_version", _RESTORE, _key(), hass, _data(), builder)
    body = json.loads(_text(result))
    assert result[1] == "invalid_request" and body["status"] == "unknown" and body["retry_safe"] is False
    assert builder.commands.count("version_history/restore") == 1 and body["file_matches_write"] is False


@pytest.mark.parametrize("tool", TOOLS)
async def test_without_the_builder_nothing_is_written(hass, esphome_dir, tool):
    builder = Builder(esphome_dir)
    result = await _run(tool, _ARGS[tool], _key(), hass, _data(), builder, dash=False)
    assert result[1] == "invalid_request" and "Device Builder" in _text(result) and builder.calls == []


@pytest.mark.parametrize("tool", TOOLS)
async def test_an_approval_needs_the_capability_when_it_runs(hass, esphome_dir, tool):
    _write(esphome_dir / FILE, AUTO_YAML if "automation" in tool else DEVICE_YAML)
    data, builder = _data(), Builder(esphome_dir)
    if tool == "restore_esphome_version":
        builder.versions[FILE][SHA_NEW] = AUTO_YAML
    result = await _run(tool, _ARGS[tool], _key("confirm"), hass, data, builder)
    assert result[1] == "pending_approval", _text(result)
    before = list(builder.commands)
    result = await _approve(tool, data.store.pending[0], _key("deny"), hass, data, builder)
    assert result[1] == "denied" and builder.commands == before
