"""Pro writes automations, scripts and scenes in hand-written split files, for keys holding cap_yaml_write.

The core writes only Home Assistant's editor files and asks the edition's authoring hook before
refusing anything else. These cases run the real authoring tools, the Confirm gate and the approved
executor against temporary configuration trees, and yaml_includes directly for the file shapes.

The authoring tools run their file jobs in a copy of the request's context, where the hook finds its
caller. A job without that context, as Health's check runs, is refused, which one case pins.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import textwrap
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.dt import utcnow
from pytest_homeassistant.common import MockConfigEntry

from custom_components.phoenix_mcp import yaml_includes as yi
from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, PermissionNode, PermissionTree
from custom_components.phoenix_mcp.const import DOMAIN
from custom_components.phoenix_mcp.data import PhoenixData
from custom_components.phoenix_mcp.edition import EDITION
from custom_components.phoenix_mcp.helpers import content_hash
from custom_components.phoenix_mcp.pro import split_authoring
from custom_components.phoenix_mcp.request_authority import RequestAuthority, request_authority
from custom_components.phoenix_mcp.tool_common import _restore_ctx
from custom_components.phoenix_mcp.tool_dispatch import _call_tool, async_execute_approved_tool
from custom_components.phoenix_mcp.tools.authoring import (
    _execute_delete_scene,
    _execute_delete_script,
    _execute_edit_automation,
    _execute_edit_script,
    _tool_delete_scene,
    _tool_delete_script,
)
from custom_components.phoenix_mcp.version_store import VersionStore

pytestmark = pytest.mark.usefixtures("immediate_authoring_observation")

EDITOR = {"automation": "automations.yaml", "script": "scripts.yaml", "scene": "scenes.yaml"}
AUTOMATION_CFG = {
    "alias": "Test",
    "trigger": [{"platform": "state", "entity_id": "input_boolean.x"}],
    "action": [{"service": "homeassistant.toggle", "entity_id": "input_boolean.x"}],
}
SCENE_TREE = PermissionTree(domains={"light": PermissionNode(state="GREEN"), "scene": PermissionNode(state="GREEN")})


def _key(yaml_mode: str = "allow", tree: PermissionTree | None = None, **caps) -> AccessKeyRecord:
    return AccessKeyRecord(
        id=str(uuid.uuid4()), name="t", access_key_hash=uuid.uuid4().hex, created_at=utcnow(), created_by="u",
        permissions=tree or PermissionTree(domains={}), edition_caps={"cap_yaml_write": yaml_mode}, **caps,
    )


def _data(key: AccessKeyRecord) -> tuple[PhoenixData, list]:
    """A runtime whose store knows the key and keeps the Confirm gate's pending approvals."""
    pending: list = []
    store = MagicMock()
    store.get_access_key_by_hash.side_effect = lambda key_hash, **_: key if key_hash == key.access_key_hash else None
    store.get_settings.return_value.kill_switch = False
    store.get_settings.return_value.notify_on_approval = False
    store.get_pending_approvals.side_effect = lambda: pending
    store.set_pending_approvals.side_effect = lambda approvals: pending.__setitem__(slice(None), approvals)
    store.async_lock = asyncio.Lock()
    store.async_save = AsyncMock()
    data = PhoenixData(store=store, rate_limiter=MagicMock(), audit=MagicMock(), versions=VersionStore())
    return data, pending


def _admit(hass: HomeAssistant, key: AccessKeyRecord) -> tuple[PhoenixData, list]:
    """Admit this test's task as the key, the way the dispatcher does; returns its runtime."""
    data, pending = _data(key)
    hass.data[DOMAIN] = data
    request_authority.set(RequestAuthority(hass, data, key.id, key.access_key_hash))
    return data, pending


@pytest.fixture
def env(hass: HomeAssistant, tmp_path):
    """Isolated config dir and no-op reload services for all three domains."""
    hass.config.config_dir = str(tmp_path)
    for domain in ("automation", "script", "scene"):
        hass.services.async_register(domain, "reload", lambda call: None)
    return tmp_path


@pytest.fixture
def kitchen(hass: HomeAssistant, env):
    entry = MockConfigEntry(domain="test_integration", entry_id="e1")
    entry.add_to_hass(hass)
    light = er.async_get(hass).async_get_or_create(
        "light", "test_integration", "uid_k", config_entry=entry, suggested_object_id="kitchen")
    hass.states.async_set(light.entity_id, "on", {})
    return env


def write(base: Path, rel: str, content: str = "") -> Path:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content), encoding="utf-8")
    return path


def read(base: Path, rel: str) -> str:
    return (base / rel).read_text(encoding="utf-8")


def snapshot(base: Path) -> dict[str, bytes]:
    return {str(p.relative_to(base)): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def _text(content: dict) -> str:
    return content["content"][0]["text"]


def hand_written(domain: str, name: str) -> str:
    return yi.MSG_HAND_WRITTEN.format(domain=domain, name=name, editor=EDITOR[domain])


def no_route(domain: str) -> str:
    return yi.MSG_CREATE_NO_ROUTE.format(domain=domain, editor=EDITOR[domain])


def test_the_pro_edition_carries_the_bound_hook():
    assert EDITION.authoring is not None
    assert EDITION.authoring.admit_hand_written is split_authoring.admit_hand_written


# ---------------------------------------------------------------------------
# File shapes, through yaml_includes as a key holding cap_yaml_write
# ---------------------------------------------------------------------------


class TestCreateIntoFolders:
    @pytest.mark.parametrize(("domain", "flavor", "entry_id", "name", "document"), [
        ("automation", "!include_dir_list", "phoenix_mcp_x", "phoenix_mcp_x.yaml", {"id": "phoenix_mcp_x", "alias": "X"}),
        ("automation", "!include_dir_merge_list", "phoenix_mcp_x", "phoenix_mcp_x.yaml",
         [{"id": "phoenix_mcp_x", "alias": "X"}]),
        ("script", "!include_dir_named", "hello", "hello.yaml", {"alias": "X"}),
        ("script", "!include_dir_merge_named", "hello", "hello.yaml", {"hello": {"alias": "X"}}),
    ])
    async def test_create_writes_a_new_file_shaped_for_the_flavor(
        self, hass, env, domain, flavor, entry_id, name, document,
    ):
        _admit(hass, _key())
        write(env, "configuration.yaml", f"{domain}: {flavor} entries\n")
        (env / "entries").mkdir()
        config = {"id": entry_id, "alias": "X"} if domain == "automation" else {"alias": "X"}
        assert yi.write_target_refusal(str(env), domain, entry_id, create=True) is None
        res = yi.perform_create(str(env), domain, entry_id, config)
        assert res.ok and res.file.endswith(name)
        assert yaml.safe_load(read(env, f"entries/{name}")) == document

    async def test_the_file_name_is_made_safe(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "automation: !include_dir_list automations\n")
        (env / "automations").mkdir()
        res = yi.perform_create(str(env), "automation", "Weird ID!", {"id": "Weird ID!"})
        assert res.ok and res.file.endswith("phoenix_mcp_weird_id.yaml")

    async def test_an_existing_file_name_is_refused(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        write(env, "automations/phoenix_mcp_x.yaml", "- id: other\n")
        res = yi.perform_create(str(env), "automation", "phoenix_mcp_x", {"id": "phoenix_mcp_x"})
        assert not res.ok and res.error_kind == "io_error" and "phoenix_mcp_x.yaml" in res.message
        assert read(env, "automations/phoenix_mcp_x.yaml") == "- id: other\n"

    async def test_a_script_id_that_cannot_name_a_file_is_refused(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        (env / "scripts").mkdir()
        res = yi.perform_create(str(env), "script", "secrets", {"sequence": []})
        assert not res.ok and res.error_kind == "refused"
        assert list((env / "scripts").iterdir()) == []

    async def test_a_missing_folder_is_refused_before_and_at_the_write(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        refused = yi.write_target_refusal(str(env), "automation", "", create=True)
        assert refused is not None and refused.error_kind == "io_error"
        res = yi.perform_create(str(env), "automation", "phoenix_mcp_x", {"id": "phoenix_mcp_x"})
        assert not res.ok and res.error_kind == "io_error"
        assert not (env / "automations").exists()

    async def test_a_single_plain_include_is_preferred_among_several(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", """\
            automation: !include mine.yaml
            automation manual: !include_dir_merge_list automations
        """)
        write(env, "mine.yaml", "- id: aaa\n  alias: A\n")
        (env / "automations").mkdir()
        res = yi.perform_create(str(env), "automation", "phoenix_mcp_x", {"id": "phoenix_mcp_x", "alias": "X"})
        assert res.ok and res.file.endswith("mine.yaml")
        assert read(env, "mine.yaml") == "- id: aaa\n  alias: A\n- id: phoenix_mcp_x\n  alias: X\n"
        assert list((env / "automations").iterdir()) == []

    async def test_several_folders_are_ambiguous(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", """\
            automation a: !include_dir_merge_list one
            automation b: !include_dir_merge_list two
        """)
        res = yi.perform_create(str(env), "automation", "phoenix_mcp_x", {"id": "phoenix_mcp_x"})
        assert not res.ok and res.message == split_authoring.MSG_SPLIT_AMBIGUOUS.format(domain="automation")

    async def test_no_route_keeps_the_core_refusal(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "sensor: !include sensors.yaml\n")
        res = yi.perform_create(str(env), "automation", "phoenix_mcp_x", {"id": "phoenix_mcp_x"})
        assert not res.ok and res.message == no_route("automation")


class TestEditAndDeleteFiles:
    async def test_edit_preserves_untouched_bytes_in_a_split_file(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        write(env, "automations/pack.yaml", """\
            # top of file
            - id: aaa
              alias: First
            # bbb section
            - id: bbb
              alias: Second
              password: !secret db_pass

            # trailing notes
        """)
        res = yi.perform_edit(str(env), "automation", "aaa", {"id": "aaa", "alias": "First v2"})
        assert res.ok
        assert read(env, "automations/pack.yaml") == textwrap.dedent("""\
            # top of file
            - id: aaa
              alias: First v2
            # bbb section
            - id: bbb
              alias: Second
              password: !secret db_pass

            # trailing notes
        """)

    async def test_edit_of_a_body_file_keeps_the_reference(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "automation: !include mine.yaml\n")
        write(env, "mine.yaml", "- !include extra.yaml\n")
        write(env, "extra.yaml", "id: aaa\nalias: A\n")
        res = yi.perform_edit(str(env), "automation", "aaa", {"id": "aaa", "alias": "A2"})
        assert res.ok and res.file.endswith("extra.yaml")
        assert read(env, "mine.yaml") == "- !include extra.yaml\n"
        assert yaml.safe_load(read(env, "extra.yaml")) == {"id": "aaa", "alias": "A2"}

    async def test_edit_of_a_whole_file_entry_rewrites_it(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        res = yi.perform_edit(str(env), "script", "hello", {"alias": "Hello 2", "sequence": []})
        assert res.ok and res.before == {"alias": "Hello", "sequence": []}
        assert yaml.safe_load(read(env, "scripts/hello.yaml")) == {"alias": "Hello 2", "sequence": []}

    async def test_a_leaf_linked_from_elsewhere_in_the_config_is_refused(self, hass, env):
        """The file belongs to another folder, so a change made through the link would surprise its owner."""
        _admit(hass, _key())
        write(env, "configuration.yaml", "automation: !include_dir_list automations\n")
        write(env, "shared/one.yaml", "id: aaa\nalias: Shared\n")
        (env / "automations").mkdir()
        os.symlink(env / "shared" / "one.yaml", env / "automations" / "one.yaml")
        res = yi.perform_edit(str(env), "automation", "aaa", {"id": "aaa", "alias": "Shared 2"})
        assert not res.ok and res.message == split_authoring.MSG_SPLIT_SHARED.format(
            domain="automation", name="one.yaml")
        assert read(env, "shared/one.yaml") == "id: aaa\nalias: Shared\n"

    async def test_delete_of_a_body_reference_leaves_the_body_file(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "automation: !include mine.yaml\n")
        write(env, "mine.yaml", "- id: aaa\n  alias: A\n- !include extra.yaml\n")
        write(env, "extra.yaml", "id: bbb\nalias: B\n")
        res = yi.perform_delete(str(env), "automation", "bbb")
        assert res.ok
        assert read(env, "mine.yaml") == "- id: aaa\n  alias: A\n"
        assert (env / "extra.yaml").exists()

    async def test_delete_of_a_named_folder_entry_removes_its_file(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        res = yi.perform_delete(str(env), "script", "hello")
        assert res.ok and res.before == {"alias": "Hello", "sequence": []}
        assert not (env / "scripts/hello.yaml").exists()

    @pytest.mark.parametrize("flavor", ["!include_dir_merge_list", "!include_dir_list"])
    async def test_a_symlinked_leaf_outside_the_config_stays_refused(self, hass, tmp_path, flavor):
        _admit(hass, _key())
        outside = tmp_path / "outside"
        text = "- id: aaa\n  alias: Leaked\n" if flavor.endswith("merge_list") else "id: aaa\nalias: Leaked\n"
        write(outside, "leak.yaml", text)
        config = tmp_path / "config"
        write(config, "automations/.keep.yaml", "")
        os.symlink(outside / "leak.yaml", config / "automations" / "leak.yaml")
        write(config, "configuration.yaml", f"automation: {flavor} automations\n")
        res = yi.perform_edit(str(config), "automation", "aaa", {"id": "aaa", "alias": "X"})
        assert not res.ok and res.error_kind == "refused"
        assert res.message == yi.MSG_OUTSIDE_CONFIG.format(domain="automation")
        assert read(outside, "leak.yaml") == text


class TestStillRefused:
    async def test_a_file_also_loaded_as_a_package_is_refused(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", """\
            homeassistant:
              packages: !include_dir_named automations
            automation: !include_dir_merge_list automations
        """)
        write(env, "automations/pack.yaml", "- id: aaa\n  alias: A\n")
        before = snapshot(env)
        res = yi.perform_edit(str(env), "automation", "aaa", {"id": "aaa", "alias": "A2"})
        assert not res.ok and res.message == split_authoring.MSG_SPLIT_SHARED.format(
            domain="automation", name="pack.yaml")
        res = yi.perform_create(str(env), "automation", "phoenix_mcp_x", {"id": "phoenix_mcp_x"})
        assert not res.ok
        assert snapshot(env) == before

    async def test_a_package_entry_is_never_located(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", """\
            homeassistant:
              packages: !include_dir_named packages
            automation: !include_dir_merge_list automations
        """)
        write(env, "packages/lights.yaml", "automation:\n  - id: aaa\n    alias: A\n")
        (env / "automations").mkdir()
        before = snapshot(env)
        res = yi.perform_edit(str(env), "automation", "aaa", {"id": "aaa", "alias": "A2"})
        assert not res.ok and res.error_kind == "ambiguous"
        assert not yi.perform_delete(str(env), "automation", "aaa").ok
        assert snapshot(env) == before

    async def test_an_inline_entry_is_never_located(self, hass, env):
        _admit(hass, _key())
        write(env, "configuration.yaml", "automation:\n  - id: aaa\n    alias: A\n")
        before = snapshot(env)
        assert yi.perform_edit(str(env), "automation", "aaa", {"id": "aaa", "alias": "A2"}).error_kind == "ambiguous"
        res = yi.perform_create(str(env), "automation", "phoenix_mcp_x", {"id": "phoenix_mcp_x"}, generated_id=True)
        assert not res.ok and res.message == no_route("automation")
        assert snapshot(env) == before

    async def test_without_a_caller_the_core_refusal_stands(self, hass, env):
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        res = yi.perform_delete(str(env), "script", "hello")
        assert not res.ok and res.message == hand_written("script", "hello.yaml")
        assert (env / "scripts/hello.yaml").exists()

    async def test_a_key_revoked_meanwhile_is_refused(self, hass, env):
        data, _ = _admit(hass, _key())
        data.store.get_access_key_by_hash.side_effect = lambda key_hash, **_: None
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        res = yi.perform_delete(str(env), "script", "hello")
        assert not res.ok and res.message == hand_written("script", "hello.yaml")
        assert (env / "scripts/hello.yaml").exists()

    async def test_an_executor_job_without_the_callers_context_is_refused(self, hass, env):
        """The shape of Health's check: an executor job without the request's context has no caller."""
        _admit(hass, _key())
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        refused = await hass.async_add_executor_job(
            lambda: yi.write_target_refusal(str(env), "script", "hello", create=False))
        assert refused is not None and refused.message == hand_written("script", "hello.yaml")

    async def test_an_admin_restore_needs_no_key(self, hass, env):
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        _restore_ctx.set({"user_id": "admin"})
        res = yi.perform_edit(str(env), "script", "hello", {"alias": "Restored", "sequence": []})
        assert res.ok


# ---------------------------------------------------------------------------
# Through the authoring tools
# ---------------------------------------------------------------------------


class TestAutomationSplitLayout:
    async def test_edit_touches_only_the_leaf(self, hass, env):
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        write(env, "automations/one.yaml", "# keep me\n- id: aaa\n  alias: A\n")
        write(env, "automations/two.yaml", "- id: bbb\n  alias: B  # inline note\n")
        other_before = read(env, "automations/two.yaml")
        key = _key(cap_automation_write="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool("edit_automation", {
            "automation_id": "aaa", "config": dict(AUTOMATION_CFG, alias="A2"),
            "expected_hash": content_hash(yi.read_entry(str(env), "automation", "aaa")),
        }, key, hass, data)
        assert outcome == "allowed", _text(content)
        assert read(env, "automations/two.yaml") == other_before
        text = read(env, "automations/one.yaml")
        assert text.startswith("# keep me\n") and "alias: A2" in text

    async def test_create_routes_to_a_folder(self, hass, env):
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        (env / "automations").mkdir()
        key = _key(cap_automation_write="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool("create_automation", {"config": AUTOMATION_CFG}, key, hass, data)
        assert outcome == "allowed", _text(content)
        aid = json.loads(_text(content))["automation_id"]
        assert yaml.safe_load(read(env, f"automations/{aid}.yaml")) == [{**AUTOMATION_CFG, "id": aid}]

    async def test_create_refuses_when_unrouted(self, hass, env):
        write(env, "configuration.yaml", "default_config:\nfrontend:\n")
        key = _key(cap_automation_write="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool("create_automation", {"config": AUTOMATION_CFG}, key, hass, data)
        assert outcome == "denied" and _text(content) == no_route("automation")
        assert not (env / "automations.yaml").exists()

    async def test_duplicate_id_refusal_message(self, hass, env):
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        write(env, "automations/a.yaml", "- id: dup\n  alias: A\n")
        write(env, "automations/b.yaml", "- id: dup\n  alias: B\n")
        key = _key(cap_automation_write="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool(
            "edit_automation", {"automation_id": "dup", "config": AUTOMATION_CFG, "expected_hash": "0" * 64},
            key, hass, data)
        assert outcome == "denied" and "more than one included file" in _text(content), _text(content)

    async def test_multi_branch_create_ambiguity(self, hass, env):
        write(env, "configuration.yaml", """\
            automation a: !include_dir_merge_list one
            automation b: !include_dir_merge_list two
        """)
        key = _key(cap_automation_write="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool("create_automation", {"config": AUTOMATION_CFG}, key, hass, data)
        assert outcome == "denied"
        assert _text(content) == split_authoring.MSG_SPLIT_AMBIGUOUS.format(domain="automation")


class TestScriptSplitLayout:
    async def test_create_edit_delete_in_a_named_folder(self, hass, env):
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        (env / "scripts").mkdir()
        key = _key(cap_script_write="allow")
        data, _ = _admit(hass, key)
        cfg = {"alias": "S", "sequence": []}
        content, outcome, _ = await _call_tool("create_script", {"script_id": "hello", "config": cfg}, key, hass, data)
        assert outcome == "allowed", _text(content)
        assert yaml.safe_load(read(env, "scripts/hello.yaml")) == cfg

        content, outcome, _ = await _call_tool("edit_script", {
            "script_id": "hello", "config": dict(cfg, alias="S2"),
            "expected_hash": content_hash(yi.read_entry(str(env), "script", "hello")),
        }, key, hass, data)
        assert outcome == "allowed", _text(content)
        assert "alias: S2" in read(env, "scripts/hello.yaml")

        content, outcome, _ = await _call_tool("delete_script", {"script_id": "hello"}, key, hass, data)
        assert outcome == "allowed", _text(content)
        assert not (env / "scripts/hello.yaml").exists()

    async def test_duplicate_create_graph_wide(self, hass, env):
        write(env, "configuration.yaml", "script: !include_dir_merge_named scripts\n")
        write(env, "scripts/pack.yaml", "hello:\n  sequence: []\n")
        key = _key(cap_script_write="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool(
            "create_script", {"script_id": "hello", "config": {"sequence": []}}, key, hass, data)
        assert outcome == "invalid_request" and "already exists" in _text(content)


class TestSceneSplitLayout:
    async def test_edit_and_delete_in_a_merge_list_folder(self, hass, kitchen):
        env = kitchen
        write(env, "configuration.yaml", "scene: !include_dir_merge_list scenes\n")
        write(env, "scenes/pack.yaml", """\
            - id: movie
              name: Movie
              entities:
                light.kitchen: off
            - id: other
              name: Other
              entities:
                light.kitchen: on
        """)
        key = _key(tree=SCENE_TREE, cap_scene_write="allow", cap_registry_read="allow")
        data, _ = _admit(hass, key)
        cfg = {"name": "Movie v2", "entities": {"light.kitchen": "on"}}
        content, outcome, _ = await _call_tool("edit_scene", {
            "scene_id": "movie", "config": cfg,
            "expected_hash": content_hash(yi.read_entry(str(env), "scene", "movie")),
        }, key, hass, data)
        assert outcome == "allowed", _text(content)
        text = read(env, "scenes/pack.yaml")
        assert "Movie v2" in text and "name: Other" in text

        content, outcome, _ = await _call_tool("delete_scene", {"scene_id": "movie"}, key, hass, data)
        assert outcome == "allowed", _text(content)
        remaining = read(env, "scenes/pack.yaml")
        assert "movie" not in remaining and "name: Other" in remaining

    async def test_oracle_error_for_a_missing_scene(self, hass, kitchen):
        env = kitchen
        write(env, "configuration.yaml", "scene: !include_dir_merge_list scenes\n")
        (env / "scenes").mkdir()
        key = _key(tree=SCENE_TREE, cap_scene_write="allow", cap_registry_read="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool("delete_scene", {"scene_id": "ghost"}, key, hass, data)
        assert outcome == "denied"
        assert _text(content) == "No scene found with id 'ghost', or it controls entities outside your write scope."

    async def test_delete_cleans_the_registry(self, hass, kitchen):
        env = kitchen
        write(env, "configuration.yaml", "scene: !include_dir_merge_list scenes\n")
        write(env, "scenes/pack.yaml", "- id: movie\n  name: Movie\n  entities:\n    light.kitchen: off\n")
        registry = er.async_get(hass)
        scene_entity = registry.async_get_or_create("scene", "homeassistant", "movie")
        key = _key(tree=SCENE_TREE, cap_scene_write="allow", cap_registry_read="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool("delete_scene", {"scene_id": "movie"}, key, hass, data)
        assert outcome == "allowed", _text(content)
        assert registry.async_get(scene_entity.entity_id) is None


class TestAbandonedWrite:
    """A write given up at its time limit may still run in its thread, and must then leave every file alone."""

    @pytest.mark.parametrize("given_up", [True, False])
    @pytest.mark.parametrize("operation", ["rewrite", "unlink", "create"])
    async def test_a_write_the_request_gave_up_changes_nothing(self, hass, env, operation, given_up):
        _admit(hass, _key())
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        before = snapshot(env)
        config = {"alias": "X", "sequence": []}
        flag = threading.Event()
        if given_up:
            flag.set()

        def run() -> yi.OpResult:
            if operation == "create":
                target = yi.DomainTarget(flavor="!include_dir_named", path=str(env / "scripts"), config_key="script")
                return split_authoring.create_hand_written_file(target, "script", "new_one", config, str(env))
            located = yi.LocatedEntry(ref_file=str(env / "scripts/hello.yaml"), ref_kind="whole_file", ref_text="",
                                      start_line=-1, end_line=-1, key="hello", config={"alias": "Hello", "sequence": []})
            if operation == "rewrite":
                return split_authoring.rewrite_hand_written_file(located, "script", config, str(env))
            return split_authoring.unlink_hand_written_file(located, "script", str(env))

        with yi._abandonable(flag):
            if given_up:
                with pytest.raises(yi.WriteAbandonedError):
                    run()
            else:
                assert run().ok
        assert (snapshot(env) == before) is given_up


class TestWithoutTheYamlCapability:
    """A key with the domain capability but cap_yaml_write Deny changes nothing and is told which one it needs."""

    @pytest.mark.parametrize(("tool", "args"), [
        ("edit_script", {"script_id": "hello", "config": {"alias": "X", "sequence": []},
                         "expected_hash": content_hash({"alias": "Hello", "sequence": []})}),
        ("delete_script", {"script_id": "hello"}),
    ])
    async def test_edit_and_delete_are_refused(self, hass, env, tool, args):
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        key = _key("deny", cap_script_write="allow")
        data, pending = _admit(hass, key)
        before = snapshot(env)
        content, outcome, _ = await _call_tool(tool, args, key, hass, data)
        assert outcome == "denied" and _text(content) == split_authoring.MSG_SPLIT_NO_CAPABILITY.format(domain="script")
        assert snapshot(env) == before and pending == []

    async def test_create_is_refused(self, hass, env):
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        (env / "automations").mkdir()
        key = _key("deny", cap_automation_write="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _call_tool("create_automation", {"config": AUTOMATION_CFG}, key, hass, data)
        assert outcome == "denied" and _text(content) == split_authoring.MSG_SPLIT_NO_CAPABILITY.format(domain="automation")
        assert list((env / "automations").iterdir()) == []


class TestConfirm:
    @pytest.mark.parametrize("operation", ["create", "edit", "delete"])
    async def test_with_the_script_capability_at_allow_the_change_still_waits(self, hass, env, operation):
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        (env / "scripts").mkdir()
        if operation != "create":
            write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        args: dict = {"script_id": "hello"}
        if operation != "delete":
            args["config"] = {"alias": "Approved", "sequence": []}
        if operation == "edit":
            args["expected_hash"] = content_hash({"alias": "Hello", "sequence": []})
        key = _key("confirm", cap_script_write="allow")
        data, pending = _admit(hass, key)
        before = snapshot(env)
        _, outcome, _ = await _call_tool(f"{operation}_script", args, key, hass, data)
        assert outcome == "pending_approval" and len(pending) == 1
        assert snapshot(env) == before
        content, outcome, _ = await async_execute_approved_tool(
            f"{operation}_script", pending[0]["args"], key, hass, data)
        assert outcome == "allowed", _text(content)
        if operation == "delete":
            assert not (env / "scripts/hello.yaml").exists()
        else:
            assert yaml.safe_load(read(env, "scripts/hello.yaml")) == {"alias": "Approved", "sequence": []}

    async def test_an_automation_in_a_split_file_waits_too(self, hass, env):
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        write(env, "automations/one.yaml", "- id: aaa\n  alias: A\n")
        key = _key("confirm", cap_automation_write="allow")
        data, pending = _admit(hass, key)
        _, outcome, _ = await _call_tool("edit_automation", {
            "automation_id": "aaa", "config": dict(AUTOMATION_CFG, alias="Approved"),
            "expected_hash": content_hash(yi.read_entry(str(env), "automation", "aaa")),
        }, key, hass, data)
        assert outcome == "pending_approval" and len(pending) == 1
        assert "alias: A\n" in read(env, "automations/one.yaml")
        content, outcome, _ = await async_execute_approved_tool("edit_automation", pending[0]["args"], key, hass, data)
        assert outcome == "allowed", _text(content)
        assert "alias: Approved" in read(env, "automations/one.yaml")

    async def test_the_editor_file_still_writes_at_once(self, hass, env):
        write(env, "configuration.yaml", "script: !include scripts.yaml\n")
        write(env, "scripts.yaml", "{}\n")
        key = _key("confirm", cap_script_write="allow")
        data, pending = _admit(hass, key)
        _, outcome, _ = await _call_tool("create_script", {
            "script_id": "hello", "config": {"alias": "Now", "sequence": []}}, key, hass, data)
        assert outcome == "allowed" and pending == []

    async def test_outside_a_tool_the_write_is_refused_without_an_approval(self, hass, env):
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        key = _key("confirm", cap_script_write="allow")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _execute_edit_script({
            "script_id": "hello", "config": {"alias": "X", "sequence": []},
            "expected_hash": content_hash({"alias": "Hello", "sequence": []})}, key, hass, data)
        assert outcome != "allowed"
        assert _text(content) == split_authoring.MSG_SPLIT_CONFIRM.format(domain="script")
        assert "Hello" in read(env, "scripts/hello.yaml")

    @pytest.mark.parametrize("operation", ["create", "edit", "delete"])
    async def test_confirm_waits_for_approval_then_writes(self, hass, env, operation):
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        (env / "scripts").mkdir()
        if operation != "create":
            write(env, "scripts/hello.yaml", "alias: Hello\nsequence: []\n")
        args: dict = {"script_id": "hello"}
        if operation != "delete":
            args["config"] = {"alias": "Approved", "sequence": []}
        if operation == "edit":
            args["expected_hash"] = content_hash({"alias": "Hello", "sequence": []})
        key = _key("confirm", cap_script_write="confirm")
        data, pending = _admit(hass, key)
        before = snapshot(env)
        _, outcome, _ = await _call_tool(f"{operation}_script", args, key, hass, data)
        assert outcome == "pending_approval"
        assert snapshot(env) == before
        content, outcome, _ = await async_execute_approved_tool(
            f"{operation}_script", pending[0]["args"], key, hass, data)
        assert outcome == "allowed", _text(content)
        if operation == "delete":
            assert not (env / "scripts/hello.yaml").exists()
        else:
            assert yaml.safe_load(read(env, "scripts/hello.yaml")) == {"alias": "Approved", "sequence": []}


class TestApprovalReplay:
    async def test_execute_edit_automation_standalone(self, hass, env):
        write(env, "configuration.yaml", "automation: !include_dir_merge_list automations\n")
        write(env, "automations/one.yaml", "- id: aaa\n  alias: A\n")
        key = _key(cap_automation_write="confirm")
        data, _ = _admit(hass, key)
        content, outcome, _ = await _execute_edit_automation({
            "automation_id": "aaa", "config": dict(AUTOMATION_CFG, alias="Approved"),
            "expected_hash": content_hash(yi.read_entry(str(env), "automation", "aaa")),
        }, key, hass, data)
        assert outcome == "allowed", _text(content)
        assert "alias: Approved" in read(env, "automations/one.yaml")

    async def test_stale_split_script_delete_replay_is_refused(self, hass, env):
        write(env, "configuration.yaml", "script: !include_dir_named scripts\n")
        write(env, "scripts/hello.yaml", "alias: Reviewed\nsequence: []\n")
        key = _key(cap_script_write="confirm")
        data, _ = _admit(hass, key)
        captured: dict = {}

        async def capture_gate(*args, **kwargs):
            captured.update(kwargs["args"])
            return {"content": []}, "pending_approval", "approval:test"

        with patch("custom_components.phoenix_mcp.tools.authoring._gate", new=AsyncMock(side_effect=capture_gate)):
            _, outcome, _ = await _tool_delete_script({"script_id": "hello"}, key, hass, data)
        assert outcome == "pending_approval"

        write(env, "scripts/hello.yaml", "alias: Replacement\nsequence: []\n")
        content, outcome, _ = await _execute_delete_script(captured, key, hass, data)
        assert outcome == "invalid_request" and "expected_hash no longer matches" in _text(content)
        assert "Replacement" in read(env, "scripts/hello.yaml")

    async def test_stale_split_scene_delete_replay_is_refused(self, hass, kitchen):
        env = kitchen
        write(env, "configuration.yaml", "scene: !include_dir_merge_list scenes\n")
        write(env, "scenes/pack.yaml", "- id: movie\n  name: Reviewed\n  entities:\n    light.kitchen: off\n")
        key = _key(tree=SCENE_TREE, cap_scene_write="confirm", cap_registry_read="allow")
        data, _ = _admit(hass, key)
        captured: dict = {}

        async def capture_gate(*args, **kwargs):
            captured.update(kwargs["args"])
            return {"content": []}, "pending_approval", "approval:test"

        with patch("custom_components.phoenix_mcp.tools.authoring._gate", new=AsyncMock(side_effect=capture_gate)):
            _, outcome, _ = await _tool_delete_scene({"scene_id": "movie"}, key, hass, data)
        assert outcome == "pending_approval"

        write(env, "scenes/pack.yaml", "- id: movie\n  name: Replacement\n  entities:\n    light.kitchen: on\n")
        content, outcome, _ = await _execute_delete_scene(captured, key, hass, data)
        assert outcome == "invalid_request" and "expected_hash no longer matches" in _text(content)
        assert "Replacement" in read(env, "scenes/pack.yaml")
