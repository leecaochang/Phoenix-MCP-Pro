"""set_yaml_config and patch_yaml_config: write configuration.yaml or a YAML file it includes.

A write target passes get_yaml_config's read jail and, unless it is configuration.yaml, the mount
scan (yaml_mounts). The protected-subtree diff, the removal declarations, expected_hash and the
binding to the reviewed content, the files it loads included, run before any approval and again in
the executor. authoring_checks judges the configuration Home Assistant would load after the write:
what it adds meets the checks of the core's own authoring and helper tools, whatever key or form
holds it, and what cannot be read is refused or sent to a person. Every write is a configuration recovery transaction
(files.apply_file) and is kept in Changes as yaml_config.
"""

from __future__ import annotations

import dataclasses
import hmac
import json
import logging
import os
from collections.abc import Mapping
from typing import Any

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.file import write_utf8_file_atomic

from ..access_key_store import AccessKeyRecord
from ..authoring_validation import async_template_refusal
from ..automation_refs import build_expand_target
from ..capability import effective_cap, reviewed_actions, strictest_capability
from ..catalog_text import diff_summary_fields as _summary
from ..catalog_text import version_summary_fields
from ..config_recovery import ConfigurationRecoveryError
from ..const import CAP_DENY, MAX_FILE_BYTES, REDACTION_PLACEHOLDER_RE, REDACTION_SENTINEL
from ..data import PhoenixData
from ..esphome_yaml import mask_yaml_text
from ..policy_engine import Permission, group_member_denied, resolve
from ..redaction import entity_domains, entity_exists
from ..access_key_store import is_health
from ..request_authority import AuthorityChangedError, check_request_authority, write_boundary
from ..rules_gate import (
    authored_guardrails, evaluate_service_call, fire_rule_blocked_event, item_guardrail, report_refused_entities,
)
from ..stored_steps import stored_item_entity
from ..tool_common import (
    _CAP_FORBIDDEN_MESSAGE, _bind_reviewed, _gate, _record_version, _restore_ctx, _reviewed_conflict, _tool_error,
    _tool_refused_before_write, _tool_success, _truncate, _version_content_payload, redaction_sentinel_path,
)
from ..tool_contracts import handler_arguments
from ..tool_input import nested_argument_error, str_list_arg
from ..tools.authoring import _scene_gate_capability, _unowned_scene_members, _unwritable_scene_members
from ..tools.config_files import _file_change_hash, _resolve_yaml_read_path, absolute_path_refusal
from ..yaml_includes import CONFIGURATION_YAML, YAML_READ_ERRORS, YamlParseError, with_line_ending
from . import yaml_patch
from .files import _read, apply_file, file_snapshot, keeping_permissions
from .tool_defs import CAP_YAML_WRITE, PATCH_YAML_CONFIG, SET_YAML_CONFIG
from .review_reasons import core_settings_reason, noting_reasons, sharing_reason
from .yaml_judge import (
    changed_core_settings, changed_parts, named_in, runs_actions, scene_configs, shares_home, trusted_customizations,
)
from .yaml_mounts import (
    ACTION_CAP, AUTHORED_KEYS, REVIEWED_KEYS, WriteReach, declared_entry_removals, mount_refusal, patch_declared_removals,
    protected_refusal, removal_refusal, removed_list_entries, removed_top_level_keys, write_reach,
)

SNAPSHOT_TYPE = "yaml_file"
RESOURCE_TYPE = "yaml_config"
NOTE = "Run check_ha_config before restarting or reloading."
_OUTSIDE = (
    "Only configuration.yaml and the .yaml or .yml files it loads can be written; files named like "
    "secrets, the esphome directory and hidden directories are excluded."
)
_NOT_OVERRIDABLE = " Approval cannot override this check; nothing was dispatched."
_SENTINEL_REFUSED = (
    f"content contains the placeholder {REDACTION_SENTINEL}, which get_yaml_config shows in place of a "
    "credential. Writing it back would replace the real value. Change the file with patch_yaml_config, "
    "which leaves every value you do not address as it is."
)

Refusal = tuple[dict, str, str]


def _write_text(target: str, content: str) -> None:
    """Replace one YAML configuration file atomically; its folder must already exist."""
    with keeping_permissions(target) as private:
        write_utf8_file_atomic(target, content, private=private)


def yaml_snapshot(rel: str, content: str | None) -> dict:
    """The recovery snapshot of one YAML file; refuses credential-shaped text, naming its line."""
    return file_snapshot(rel, content, SNAPSHOT_TYPE)


def _refused(message: str, tool: str) -> Refusal:
    return _tool_refused_before_write(message), "invalid_request", tool


async def resolve_target(hass: HomeAssistant, file_arg: Any) -> tuple[str, str] | None:
    """(realpath, config-relative path) of a YAML write target, or None outside the read jail."""
    resolved = await hass.async_add_executor_job(_resolve_yaml_read_path, hass, file_arg)
    if resolved is None:
        return None
    return resolved[0], resolved[1].replace(os.sep, "/")


async def placement_refusal(hass: HomeAssistant, target: str, rel: str, tool: str) -> Refusal | None:
    """Refuse an included file loaded under a protected key, unplaceable, or loaded by nothing."""
    if rel == CONFIGURATION_YAML:
        return None
    message = await hass.async_add_executor_job(mount_refusal, hass.config.config_dir, target, rel)
    return None if message is None else _refused(message, tool)


async def _locate_yaml_target(hass: HomeAssistant, file_arg: Any, tool: str) -> tuple[Refusal | None, str, str, str | None]:
    """(refusal, target, rel, current text) for a write: jail, placement, then a whole read."""
    resolved = await resolve_target(hass, file_arg)
    if resolved is None:
        answer = absolute_path_refusal(hass, file_arg) or _OUTSIDE
        return (_tool_refused_before_write(answer), "denied", tool), "", "", None
    target, rel = resolved
    if refusal := await placement_refusal(hass, target, rel, tool):
        return refusal, target, rel, None
    current, unreadable = await _read(hass, target, tool)
    return unreadable, target, rel, current


def _expected_conflict(args: dict, current: str | None, tool: str, *, create: bool) -> Refusal | None:
    """Hold the write to get_yaml_config's content_hash; an empty one creates (set only).

    Only an administrator's restore may omit expected_hash.
    """
    if "expected_hash" not in args:
        if _restore_ctx.get() is not None:
            return None
        return _refused("expected_hash is required: pass the content_hash from get_yaml_config.", tool)
    expected = args["expected_hash"]
    if not isinstance(expected, str):
        return _tool_error("expected_hash must be a string."), "invalid_request", tool
    if expected == "":
        if not create:
            return _refused("patch_yaml_config changes an existing file: pass the content_hash from get_yaml_config "
                            "as expected_hash.", tool)
        if current is None:
            return None
        return _refused("The file already exists. Read it with get_yaml_config and pass its content_hash as "
                        "expected_hash.", tool)
    if current is None:
        return _refused("The file does not exist. To create it, use set_yaml_config with an empty expected_hash.", tool)
    if hmac.compare_digest(_file_change_hash(current), expected):
        return None
    return _refused("The file changed since you last read it (expected_hash no longer matches). Re-read it with "
                    "get_yaml_config and reapply your change.", tool)


def _snapshot_refusal(rel: str, texts: tuple[str | None, ...], tool: str) -> Refusal | None:
    """Refuse before approval when a recovery snapshot of either side could not be kept."""
    try:
        for text in texts:
            yaml_snapshot(rel, text)
    except ConfigurationRecoveryError as exc:
        return _refused(f"{exc}{_NOT_OVERRIDABLE}", tool)
    return None


def _as_written(text: str | None) -> str | None:
    """A diff side as written, for an approval only the administrator reviews."""
    return None if text is None else _truncate(text)


def _with_loads(text: str | None, reach: WriteReach) -> str | None:
    """The new side of a diff, followed by each file the write makes Home Assistant load that it did not before."""
    loads = [f"# !include {rel}\n{reach.loads[rel] or ''}" for rel in reach.added]
    return _as_written("\n".join([text or "", *loads])) if loads else _as_written(text)


def _masked(text: str | None) -> str | None:
    """A diff side with credentials masked, for a reply the agent reads; one that cannot be masked is hidden whole."""
    if text is None:
        return None
    try:
        return _truncate(mask_yaml_text(text))
    except (YamlParseError, *YAML_READ_ERRORS):
        return REDACTION_SENTINEL


def _result(body: dict, rel: str) -> tuple[dict, str, str]:
    return _tool_success(json.dumps({**body, "note": NOTE})), "allowed", f"file:{rel}"


# ---------------------------------------------------------------------------
# Authoring checks: what create_automation, create_script and create_scene would require
# ---------------------------------------------------------------------------

_UNREADABLE_REACH = (
    "Refused: this change loads configuration from a file Phoenix MCP cannot read (outside the configuration "
    "directory, a secrets file, unreadable, or included too deeply), so the checks the automation, script and "
    "scene tools apply cannot judge it." + _NOT_OVERRIDABLE
)
_HIDDEN_VALUES = (
    "Refused: this change adds {values}, which Home Assistant decides only when it loads the file, so Phoenix MCP "
    "cannot check what it configures. Write the key or value itself; !secret may hold a value." + _NOT_OVERRIDABLE
)
_CUSTOMIZED = (
    "Refused: this change customizes an attribute that says which entities a group or stored item holds (entity_id, "
    "group_entities, id, restored or supported_features), or uses a customize section Phoenix MCP cannot read. Other "
    "attributes, such as friendly_name and icon, can be customized." + _NOT_OVERRIDABLE
)
_NAMES_OUT_OF_SCOPE = (
    "This change names entities that do not exist or are outside this access key's write scope: {names}. What YAML "
    "configuration makes can publish and drive the entities it names, so it may name only ones this access key could "
    "already control. An entity this same change defines can be named once it exists."
)
_NAMES_SHOWN = 20
# Entity domains besides the platform ones, so a name in them is judged whether or not the home has such an entity.
_ENTITY_DOMAINS = frozenset(Platform) | {
    "alert", "automation", "counter", "group", "input_boolean", "input_button", "input_datetime", "input_number",
    "input_select", "input_text", "person", "plant", "proximity", "schedule", "scene", "script", "sun", "timer", "zone",
}
# An automation, script or intent script answers to the checks on its steps, as the core's authoring tools apply them.
_JUDGED_BY_STEPS = frozenset({"automation", "script", "intent_script"})
_SCENE_OUT_OF_SCOPE = "This change replaces or removes a scene that controls entities outside your write scope."


def _read_reach(config_dir: str, target: str, rel: str, before: str | None, after: str) -> WriteReach:
    try:
        return write_reach(config_dir, target, rel, before, after)
    except RecursionError:  # includes nested past what can be walked
        return WriteReach(unreadable=True)


async def _reach(hass: HomeAssistant, target: str, rel: str, before: str | None, after: str) -> WriteReach:
    return await hass.async_add_executor_job(_read_reach, hass.config.config_dir, target, rel, before, after)


def _reviewed(text: str | None, reach: WriteReach) -> list[Any]:
    """What an approval of a YAML write is bound to: the file as reviewed, the keys it lands under and what it loads."""
    return [text, *reach.reviewed]


def _reach_refusal(
    reach: WriteReach, access_key: AccessKeyRecord, hass: HomeAssistant, tool: str,
) -> tuple[Refusal | None, list[str]]:
    """(refusal, capabilities the write needs) as the authoring tools judge the keys it changes.

    A scene the write adds or changes needs every member writable and, for a physical member,
    cap_physical_control; a scene it replaces or removes must not control an entity outside the
    key's write scope.
    """
    caps = [AUTHORED_KEYS[key] for key in sorted(reach.keys & AUTHORED_KEYS.keys())]
    if any(runs_actions(key, part) for key in reach.keys - AUTHORED_KEYS.keys()
           for side in changed_parts(reach.before.get(key, []), reach.after.get(key, [])) for part in side):
        caps.append(ACTION_CAP)
    if "scene" in reach.keys:
        before, after = scene_configs(reach.before.get("scene", [])), scene_configs(reach.after.get("scene", []))
        for scene in (scene for scene in after if scene not in before):
            if bad := _unwritable_scene_members(scene, access_key, hass):
                report_refused_entities(hass, access_key, bad)
                message = "Scene references entities this access key cannot write: " + ", ".join(bad)
                return (_tool_error(message), "denied", tool), []
            caps.append(_scene_gate_capability(scene, access_key, hass))
        if unowned := [member for scene in before if scene not in after
                       for member in _unowned_scene_members(scene, access_key, hass)]:
            report_refused_entities(hass, access_key, unowned)
            return (_tool_error(_SCENE_OUT_OF_SCOPE), "denied", tool), []
    if any(effective_cap(access_key, cap) == CAP_DENY for cap in caps):
        return (_tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool), []
    return None, caps


def _content_refusals(reach: WriteReach, tool: str) -> Refusal | None:
    """Refuse a write that cannot be read whole, hides a value, or customizes what the checks trust."""
    if reach.unreadable:
        return _refused(_UNREADABLE_REACH, tool)
    if reach.hidden:
        shown = ", ".join(_truncate(value, 80) for value in reach.hidden[:_NAMES_SHOWN])
        return _refused(_HIDDEN_VALUES.format(values=shown), tool)
    if trusted_customizations(reach.after.get("homeassistant", [])) - trusted_customizations(
            reach.before.get("homeassistant", [])):
        return _refused(_CUSTOMIZED, tool)
    return None


def _is_entity(hass: HomeAssistant, name: str, domains: frozenset[str]) -> bool:
    """Whether a dotted word or registry ID names an entity: one the home has, or could have and is no action."""
    if entity_exists(hass, name) or er.async_get(hass).async_get(name) is not None:
        return True
    domain, _, rest = name.partition(".")
    return domain in domains and bool(rest) and not hass.services.has_service(domain, rest)


def _named_entities(
    reach: WriteReach, access_key: AccessKeyRecord, hass: HomeAssistant, tool: str,
) -> tuple[Refusal | None, list[str]]:
    """(refusal, what sends the write to a person) for the entities the write newly names.

    As create_helper judges a helper's settings: each must be writable, templates included, since the
    configuration can publish or drive it. One a guardrail holds sends the write to a person, and so does
    a template, pattern, query or secret that does not say which entities it means.
    """
    domains = _ENTITY_DOMAINS | entity_domains(hass)
    expand = build_expand_target(hass, strict=True)
    denied: set[str] = set()
    unseen: set[str] = set()  # what a refused selector reaches, for the owner's event alone
    driven: set[str] = set()
    held: set[str] = set()
    for key in reach.keys - _JUDGED_BY_STEPS:
        old_parts, new_parts = changed_parts(reach.before.get(key, []), reach.after.get(key, []))
        old, new = named_in(key, old_parts), named_in(key, new_parts)
        held |= {reason for reason, _content in new.unknown - old.unknown}
        used = {name for _field, name in new.used - old.used if _is_entity(hass, name, domains)}
        read = {name for _field, name in new.read - old.read}
        denied |= {name for name in used | read if resolve(name, access_key, hass) != Permission.WRITE}
        driven |= used
        for kind, ref in new.selected - old.selected:
            members = expand(kind, ref)
            if any(resolve(member, access_key, hass) != Permission.WRITE for member in members):
                denied.add(f"{kind} {ref}")  # its entities may be ones the key cannot see
                unseen.update(members)
            else:
                driven.update(members)
    denied |= {name for name in driven - denied if group_member_denied(name, access_key, hass)}
    if denied:
        report_refused_entities(hass, access_key, sorted(denied | unseen))
        names = sorted(denied)
        more = f" and {len(names) - _NAMES_SHOWN} more" if len(names) > _NAMES_SHOWN else ""
        return (_tool_error(_NAMES_OUT_OF_SCOPE.format(names=", ".join(names[:_NAMES_SHOWN]) + more)), "denied", tool), []
    verdict = evaluate_service_call(hass, access_key, sorted(driven))
    if verdict.blocked:
        fire_rule_blocked_event(hass, access_key, verdict.blocked)
        reasons = " ".join(dict.fromkeys(reason for _entity, _rule, reason in verdict.blocked))
        return (_tool_error(f"This change uses entities the owner's guardrails do not allow. {reasons}"), "denied", tool), []
    return None, sorted(held) + verdict.confirm


def _items(values: list[Any], key: str) -> list[tuple[str, Any]]:
    """(ID, configuration) of each automation, script or scene a key holds; one without an ID has an empty one."""
    if key == "script":
        return [(str(name), config) for value in values if isinstance(value, dict) for name, config in value.items()]
    if key == "scene":
        return [(str(scene.get("id") or ""), scene) for scene in scene_configs(values)]
    return [(str(item.get("id") or ""), item) for value in values
            for item in (value if isinstance(value, list) else [value]) if isinstance(item, dict)]


def _authored_items(reach: Mapping[str, list[Any]]) -> list[tuple[str | None, Any]]:
    """Every configuration a side of the write holds, one automation or script at a time."""
    items: list[tuple[str | None, Any]] = []
    for key, values in reach.items():
        if key in ("automation", "script"):
            items += [(key, config) for _id, config in _items(values, key)]
            # A shape that is neither a list of automations nor scripts by name is read whole.
            items += [(None, value) for value in values if not isinstance(value, (list, dict))]
        else:
            items += [(None, value) for value in values]
    return items


def _changed_item_guardrails(
    reach: WriteReach, access_key: AccessKeyRecord, hass: HomeAssistant,
) -> tuple[str | None, list[str]]:
    """(refusal, items on Confirm) from the guardrail on each stored item the write changes or removes."""
    held: list[str] = []
    for key in ("automation", "script", "scene"):
        if key not in reach.keys:
            continue
        kept = _items(reach.after.get(key, []), key)
        for item_id, config in _items(reach.before.get(key, []), key):
            if (item_id, config) in kept:
                continue
            name = config.get("name" if key == "scene" else "alias") if isinstance(config, dict) else None
            entity_id = stored_item_entity(hass, key, item_id, name if isinstance(name, str) else None)
            refusal, confirm = item_guardrail(hass, access_key, entity_id)
            if refusal:
                return refusal, []
            held += confirm
    return None, held


async def authoring_checks(
    reach: WriteReach, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData, tool: str,
) -> tuple[Refusal | None, str, list[str]]:
    """(refusal, capability that gates the write, what sends it to a person) for a YAML write.

    The authoring tools' capability and scope checks, their template check for automations and
    scripts, the helper tools' check on every entity other configuration names, and a person's review
    for a reviewed action the write adds, a key that runs code, a core setting it changes, a key that
    shares the home with another system, or entities it does not name, whatever the capability's mode.
    The executor runs them again, so a guardrail set while the approval waited still refuses the write.
    """
    if refusal := _content_refusals(reach, tool):
        return refusal, CAP_YAML_WRITE, []
    refusal, caps = _reach_refusal(reach, access_key, hass, tool)
    if refusal is not None:
        return refusal, CAP_YAML_WRITE, []
    refusal, named = _named_entities(reach, access_key, hass, tool)
    if refusal is not None:
        return refusal, CAP_YAML_WRITE, []
    for key in ("automation", "script"):
        if key in reach.keys and (message := await async_template_refusal(
                reach.after.get(key), hass, data, reach.before.get(key))):
            return (_tool_error(message), "invalid_request", tool), CAP_YAML_WRITE, []
    # What any saved call acts on is judged when it is written, as the authoring tools judge it: an
    # automation, script, intent script or template action alike, and any other key that holds calls.
    message, held = await authored_guardrails(hass, access_key, _authored_items(reach.after), _authored_items(reach.before))
    if message:
        return (_tool_error(message), "denied", tool), CAP_YAML_WRITE, []
    message, own = _changed_item_guardrails(reach, access_key, hass)
    if message:
        return (_tool_error(message), "denied", tool), CAP_YAML_WRITE, []
    actions = sorted({*reviewed_actions(dict(reach.after)) - reviewed_actions(dict(reach.before)), *held, *own, *named})
    actions += sorted(key for key in reach.keys & REVIEWED_KEYS
                      if any(value not in (None, {}, []) for value in reach.after.get(key, [])))
    if settings := changed_core_settings(reach.before.get("homeassistant", []), reach.after.get("homeassistant", [])):
        actions.append(core_settings_reason(settings))
    if sharing := shares_home(reach.before, reach.after):
        actions.append(sharing_reason(sharing))
    return None, strictest_capability(access_key, CAP_YAML_WRITE, *caps) or CAP_YAML_WRITE, actions


# ---------------------------------------------------------------------------
# set_yaml_config
# ---------------------------------------------------------------------------


def _content_refusal(args: dict, tool: str, *, restoring: bool) -> Refusal | None:
    """Refuse content that is not a bounded string, or that carries a masked placeholder."""
    content = args.get("content")
    if not isinstance(content, str):
        return _tool_error("content must be a string."), "invalid_request", tool
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        return _tool_error(f"content exceeds the maximum file size of {MAX_FILE_BYTES} bytes."), "invalid_request", tool
    if not restoring and REDACTION_PLACEHOLDER_RE.search(content):
        return _refused(_SENTINEL_REFUSED, tool)
    return None


def _set_checks(current: str | None, args: dict, *, restoring: bool) -> str | None:
    """Protected-subtree and (unless restoring) removal refusals for a whole-file write."""
    content: str = args["content"]
    if message := protected_refusal(current, content, allow_aliases=False):
        return message
    if restoring:
        return None
    return removal_refusal(current, content, str_list_arg(args.get("remove_keys")),
                           declared_entry_removals(args.get("remove_entries")))


def _set_diff(rel: str, current: str | None, content: str, reach: WriteReach) -> dict:
    """The approval diff of a whole-file write; the summary names what it actually removes."""
    removing = removed_top_level_keys(current, content, [])
    dropped = removed_list_entries(current, content)
    if removing:
        summary = _summary("yaml.set.removing", file=rel, keys=", ".join(removing))
    elif dropped == 1:
        summary = _summary("yaml.set.removing_entry", file=rel)
    elif dropped:
        summary = _summary("yaml.set.removing_entries", file=rel, count=str(dropped))
    else:
        summary = _summary("yaml.set", file=rel)
    return {
        "kind": "yaml_diff", **summary,
        "target": {"type": "file", "id": rel, "label": rel},
        "before": _as_written(current), "after": _with_loads(content, reach),
        "preview": {"path": rel, "bytes": len(content.encode("utf-8")), "created": current is None},
    }


async def _tool_set_yaml_config(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> tuple[dict, str, str]:
    """MCP tool: replace configuration.yaml or a file it includes, approval-gated by cap_yaml_write."""
    tool = SET_YAML_CONFIG
    if effective_cap(access_key, CAP_YAML_WRITE) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    args, error = handler_arguments(tool, args)
    if error:
        return _tool_error(error), "invalid_request", tool
    if refusal := _content_refusal(args, tool, restoring=False):
        return refusal
    refusal, target, rel, current = await _locate_yaml_target(hass, args.get("file"), tool)
    if refusal is not None:
        return refusal
    if message := await hass.async_add_executor_job(lambda: _set_checks(current, args, restoring=False)):
        return _refused(message, tool)
    if stale := _expected_conflict(args, current, tool, create=True):
        return stale
    if refusal := _snapshot_refusal(rel, (current, args["content"]), tool):
        return refusal
    reach = await _reach(hass, target, rel, current, args["content"])
    refusal, gate_cap, actions = await authoring_checks(reach, access_key, hass, data, tool)
    if refusal is not None:
        return refusal
    args = _bind_reviewed(args, _reviewed(current, reach))
    content: str = args["content"]

    async def diff() -> dict:
        return await hass.async_add_executor_job(_set_diff, rel, current, content, reach)

    blocked = await _gate(gate_cap, access_key, hass, data, tool_name=tool, args=args,
                          request_id=request_id, client_ip=client_ip,
                          diff=noting_reasons(diff, actions), review=bool(actions))
    if blocked is not None:
        return blocked
    return await _execute_set_yaml_config(args, access_key, hass, data)


@write_boundary
async def _execute_set_yaml_config(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> tuple[dict, str, str]:
    """Recheck placement, content, authoring scope and what was reviewed, write in a recovery transaction, keep the version.

    Under an administrator's restore, expected_hash, the removal declarations, the authoring
    checks and the placeholder refusal do not apply; placement and protected keys still do.
    """
    tool = SET_YAML_CONFIG
    if effective_cap(access_key, CAP_YAML_WRITE) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    restoring = _restore_ctx.get() is not None
    if refusal := _content_refusal(args, tool, restoring=restoring):
        return refusal
    content: str = args["content"]
    refusal, target, rel, before = await _locate_yaml_target(hass, args.get("file"), tool)
    if refusal is not None:
        return refusal
    reach = WriteReach() if restoring else await _reach(hass, target, rel, before, content)
    if stale := _reviewed_conflict(args, _reviewed(before, reach), tool) or _expected_conflict(
            args, before, tool, create=True):
        return stale
    if message := await hass.async_add_executor_job(lambda: _set_checks(before, args, restoring=restoring)):
        return _refused(message, tool)
    if not restoring and (refusal := (await authoring_checks(reach, access_key, hass, data, tool))[0]):
        return refusal
    result = await apply_file(hass, data, access_key, target, rel, before, content, tool,
                              snapshot_type=SNAPSHOT_TYPE, writer=_write_text)
    if result[1] != "allowed":
        return result
    body = json.loads(result[0]["content"][0]["text"])
    await _record_version(
        data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel,
        action="edit" if before is not None else "create",
        before=_version_content_payload(before, path=rel), after=_version_content_payload(content, path=rel),
        alias=rel,
    )
    return _result({"path": rel, "bytes_written": body["bytes_written"], "recovery_id": body["recovery_id"]}, rel)


# ---------------------------------------------------------------------------
# patch_yaml_config
# ---------------------------------------------------------------------------


def _flatten(args: dict) -> tuple[dict, str | None]:
    """Read address and change into (key or path, op, content); returns (flat, error)."""
    address, change = args.get("address"), args.get("change")
    if not isinstance(address, dict) or not isinstance(change, dict):
        return {}, "address and change must be objects."
    flat: dict[str, Any] = {}
    kind, value = address.get("kind"), address.get("value")
    if kind == "key" and isinstance(value, str):
        flat["key"] = value
    elif kind == "path" and isinstance(value, list):
        flat["path"] = value
    else:
        return {}, "address must be kind key with a dotted string, or kind path with a list."
    op = change.get("kind")
    if op not in yaml_patch.PATCH_OPS:
        return {}, f"change.kind must be one of: {', '.join(yaml_patch.PATCH_OPS)}."
    flat["op"] = op
    if op != "remove":
        flat["content"] = change.get("content")
    elif "content" in change:
        return {}, "change kind remove takes no content."
    return flat, None


def _prepare_patch(current: str | None, flat: dict) -> yaml_patch.PatchResult | str:
    """The verified patched text, or why it is refused: engine, placeholder, protected and removal checks."""
    op = flat["op"]
    try:
        path = yaml_patch.normalize_path(flat.get("key"), flat.get("path"))
        value = yaml_patch.parse_value(flat.get("content")) if op != "remove" else None
    except yaml_patch.PatchError as err:
        return str(err)
    if (offender := redaction_sentinel_path(value)) is not None:
        where = yaml_patch.describe_path(offender) if offender else "the top level of content"
        return (f"content contains a redaction placeholder such as {REDACTION_SENTINEL} at {where}. A read shows "
                "it in place of a value it hides, so writing it back would replace real configuration. Send the "
                "intended value instead.")
    try:
        result = yaml_patch.apply_patch(current or "", flat.get("key"), op, flat.get("content"), value, flat.get("path"))
    except yaml_patch.PatchError as err:
        return str(err)
    if current and current.count("\n") == current.count("\r\n") > 0:
        # The engine writes LF; a file that ends every line in CRLF keeps doing so.
        result = dataclasses.replace(result, text=with_line_ending(result.text.replace("\r\n", "\n"), "\r\n"))
    if len(result.text.encode("utf-8")) > MAX_FILE_BYTES:
        return f"The patched file would exceed the maximum file size of {MAX_FILE_BYTES} bytes."
    if message := protected_refusal(current, result.text):
        return message
    keys, entries = patch_declared_removals(path, op)
    if message := removal_refusal(current, result.text, keys, entries):
        return message
    return result


def _patch_diff(rel: str, flat: dict, before: str | None, reach: WriteReach) -> dict:
    """The approval diff of a patch: the addressed value before and after, as written."""
    op = flat["op"]
    path = yaml_patch.normalize_path(flat.get("key"), flat.get("path"))
    addressed = yaml_patch.describe_path(path)
    after = flat.get("content") if op != "remove" else None
    # Only the administrator reviews it, so both sides show as written.
    shown_before, shown_after = _as_written(before), _with_loads(after, reach)
    return {
        "kind": "yaml_diff", **_summary(f"yaml.patch.{op}", path=addressed, file=rel),
        "target": {"type": "file", "id": rel, "label": rel},
        "before": shown_before, "after": shown_after,
        "preview": {"file": rel, "key": addressed, "op": op},
    }


async def _tool_patch_yaml_config(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> tuple[dict, str, str]:
    """MCP tool: change one key or list entry in configuration.yaml or a file it includes."""
    tool = PATCH_YAML_CONFIG
    if effective_cap(access_key, CAP_YAML_WRITE) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    args, error = handler_arguments(tool, args)
    error = error or nested_argument_error(tool, args)
    flat, flat_error = _flatten(args) if not error else ({}, None)
    if error or flat_error:
        return _tool_error(str(error or flat_error)), "invalid_request", tool
    refusal, target, rel, current = await _locate_yaml_target(hass, args.get("file"), tool)
    if refusal is not None:
        return refusal
    prepared = await hass.async_add_executor_job(_prepare_patch, current, flat)
    if isinstance(prepared, str):
        return _refused(prepared, tool)
    if stale := _expected_conflict(args, current, tool, create=False):
        return stale
    if refusal := _snapshot_refusal(rel, (current, prepared.text), tool):
        return refusal
    reach = await _reach(hass, target, rel, current, prepared.text)
    refusal, gate_cap, actions = await authoring_checks(reach, access_key, hass, data, tool)
    if refusal is not None:
        return refusal
    args = _bind_reviewed(args, _reviewed(current, reach))

    async def diff() -> dict:
        return await hass.async_add_executor_job(_patch_diff, rel, flat, prepared.before, reach)

    blocked = await _gate(gate_cap, access_key, hass, data, tool_name=tool, args=args,
                          request_id=request_id, client_ip=client_ip,
                          diff=noting_reasons(diff, actions), review=bool(actions))
    if blocked is not None:
        return blocked
    return await _execute_patch_yaml_config(args, access_key, hass, data)


@write_boundary
async def _reload_health_templates(hass: HomeAssistant) -> dict[str, Any]:
    """Reload YAML templates after a Health grant's approved patch, the only patch it can make (a template
    entry's spot, health/fixes.py edit_yaml_template); a failed reload is reported, not undone."""
    if not hass.services.has_service("template", "reload"):
        return {"reloaded": False}
    check_request_authority()
    try:
        await hass.services.async_call("template", "reload", blocking=True)
    except AuthorityChangedError:
        raise
    except Exception:  # noqa: BLE001 - the file is written; Home Assistant applies it at the next reload
        logging.getLogger(__name__).warning("Templates did not reload after a Health fix", exc_info=True)
        return {"reloaded": False, "reload_failed": True}
    return {"reloaded": True}


@write_boundary
async def _execute_patch_yaml_config(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> tuple[dict, str, str]:
    """Recheck the reviewed file and authoring scope, re-splice, write in a recovery transaction, keep the version."""
    tool = PATCH_YAML_CONFIG
    if effective_cap(access_key, CAP_YAML_WRITE) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    flat, error = _flatten(args)
    if error:
        return _tool_error(error), "invalid_request", tool
    refusal, target, rel, before = await _locate_yaml_target(hass, args.get("file"), tool)
    if refusal is not None:
        return refusal
    if stale := _expected_conflict(args, before, tool, create=False):
        return stale
    prepared = await hass.async_add_executor_job(_prepare_patch, before, flat)
    if isinstance(prepared, str):
        return _refused(prepared, tool)
    content = prepared.text
    reach = await _reach(hass, target, rel, before, content)
    if stale := _reviewed_conflict(args, _reviewed(before, reach), tool):
        return stale
    if refusal := (await authoring_checks(reach, access_key, hass, data, tool))[0]:
        return refusal
    result = await apply_file(hass, data, access_key, target, rel, before, content, tool,
                              snapshot_type=SNAPSHOT_TYPE, writer=_write_text)
    if result[1] != "allowed":
        return result
    body = json.loads(result[0]["content"][0]["text"])
    op = flat["op"]
    addressed = yaml_patch.describe_path(yaml_patch.normalize_path(flat.get("key"), flat.get("path")))
    await _record_version(
        data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel,
        action="edit" if before is not None else "create",
        before=_version_content_payload(before, path=rel), after=_version_content_payload(content, path=rel),
        alias=rel, summary=version_summary_fields(f"patch.{op}", subject=addressed),
    )
    reload = await _reload_health_templates(hass) if is_health(access_key) else {}
    return _result({
        "path": rel, "key": addressed, "op": op, "bytes_written": body["bytes_written"],
        "recovery_id": body["recovery_id"], "content_hash": _file_change_hash(content), **reload,
    }, rel)
