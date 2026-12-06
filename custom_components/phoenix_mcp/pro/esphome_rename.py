"""rename_esphome_device: rename an ESPHome device, its file and its firmware through the Device Builder.

devices/rename writes the renamed file, then queues a compile of it and a dependent job that
flashes the old device address over the air and swaps the files; a failed chain removes the new
file. It flashes the whole device, so the tool needs the flash capability as well as Pro's
ESPHome write capability, gates on the stricter of the two, and judges MESA over every registry
entity of the device in the tool and again in the executor. The chain is followed with
wait_for_esphome_job, which picks up the flash job behind the compile.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from ..access_key_store import AccessKeyRecord
from ..capability import effective_cap, strictest_capability
from ..catalog_text import diff_summary_fields as _summary
from ..const import CAP_DENY, REDACTION_PLACEHOLDER_RE
from ..data import PhoenixData
from ..esphome_builder import BuilderCommandError, BuilderError, BuilderUnavailable, version_mismatch_note
from ..esphome_constants import ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS
from ..esphome_yaml import declared_device
from ..mesa import (
    UNRESOLVED_CONTEXT_WARNING, async_apply_mesa_to_call, entity_control_mode, fire_mesa_blocked_event,
    unresolved_context_refused,
)
from ..mesa_audit import note_mesa_advisory
from ..request_authority import _approved_exec_ctx, check_request_authority, write_boundary
from ..tool_common import (
    MESA_DENIED_MESSAGE, _CAP_FORBIDDEN_MESSAGE, _bind_reviewed, _gate, _pending_or_inline, _read_text_capped,
    _reviewed_conflict, _tool_error, _tool_refused_before_write, _tool_success, _tool_uncertain, _with_mesa_advisory,
)
from ..tool_contracts import handler_arguments
from ..tools import esphome as esphome_tools
from ..tools.esphome import _ESPHOME_BUILDER_ABSENT, _ESPHOME_FOLLOW_NOTE, _ESPHOME_NAME_RE, _ESPHOME_NOT_FOUND
from ..yaml_includes import YamlParseError
from .tool_defs import CAP_ESPHOME_WRITE, RENAME_ESPHOME_DEVICE

_TOOL = RENAME_ESPHOME_DEVICE
# ESPHome keeps friendly_name to this many bytes (FRIENDLY_NAME_MAX_LEN).
_ESPHOME_FRIENDLY_NAME_MAX_BYTES = 120
_ESPHOME_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_ESPHOME_RENAME_NOTE = (
    "Renaming now: a build of the renamed file followed by an over-the-air flash is queued. "
    f"{_ESPHOME_FOLLOW_NOTE} Until it finishes both the old and the new configuration are "
    "listed, because the Device Builder writes the new file first and drops one only at the end: that is "
    "normal, and neither copy is yours to clean up. The device answers to the new name only once the flash "
    "has finished. If the flash fails, the Device Builder removes the new file by itself: the rename did "
    "not happen, NOTHING is left half-applied, and a listing back to just the old name is that cleanup. Do "
    "NOT try to finish it by installing firmware from either file: that cannot complete a rename. The only "
    "recovery is to make the device reachable and call rename_esphome_device again. After a successful "
    "rename, the device's user-defined action services stay unregistered until its ESPHome config entry "
    "reconnects: tell the operator to reload that entry (or restart Home Assistant) before expecting "
    "esphome.<name>_<action> to work. Entities, areas and history need nothing."
)
_ESPHOME_CONFIG_ONLY_NOTE = (
    "The configuration was rewritten, but nothing was compiled or flashed: the device is still running its "
    "old firmware and still answers to its OLD name. This happens when the new name maps to the same "
    "configuration file, since building over the air needs a distinct file name. Report it as a "
    "configuration change and NOT as a completed device rename. To finish it, install the firmware from "
    "this file once the device is reachable."
)

Result = tuple[dict, str, str]


def esphome_rename_denied(access_key: AccessKeyRecord) -> bool:
    """Whether the key lacks a capability rename needs: writing the file, building from it or flashing it."""
    return any(effective_cap(access_key, cap) == CAP_DENY
               for cap in (CAP_ESPHOME_WRITE, "cap_esphome_flash", "cap_esphome_yaml"))


def esphome_rename_job_id(value: Any) -> str | None:
    """A job id from a bare id or a whole job record, which is what devices/rename returns."""
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        inner = value.get("job_id")
        return inner if isinstance(inner, str) and inner else None
    return None


def esphome_rename_current(path: str, rel: str) -> tuple[str, str | None]:
    """(the name the file gives its device, its text): the stem when it states none. Executor only."""
    stem = os.path.splitext(os.path.basename(rel))[0]
    try:
        text = _read_text_capped(path)
    except (OSError, ValueError):
        return stem, None
    try:
        declared = declared_device(text)
    except YamlParseError:
        # An unparsed file falls back to its stem, as the Device Builder does.
        declared = None
    name = getattr(declared, "name", None)
    return (name if isinstance(name, str) and name else stem), text


def _esphome_friendly_refusal(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return "new_friendly_name must be a non-empty string."
    if _ESPHOME_CONTROL_RE.search(value) or REDACTION_PLACEHOLDER_RE.search(value):
        return "new_friendly_name may not hold control characters or a redaction placeholder."
    if len(value.encode("utf-8")) > _ESPHOME_FRIENDLY_NAME_MAX_BYTES:
        return f"new_friendly_name may be at most {_ESPHOME_FRIENDLY_NAME_MAX_BYTES} bytes."
    return None


async def esphome_rename_precheck(
    hass: HomeAssistant, access_key: AccessKeyRecord, url: str, args: dict,
) -> tuple[Result | None, str, str, str | None]:
    """(refusal, rel, new_name, file text): everything rename checks before anything is enqueued.

    Shared by the tool and the executor, so a change during an approval is caught when it runs.
    """
    refusal, path, rel = await esphome_tools._esphome_file_precheck(hass, access_key, args, _TOOL, write=True)
    if refusal is not None:
        return refusal, rel, "", None
    resource = f"esphome:{rel}"
    new_name = args.get("new_name")
    if not isinstance(new_name, str) or not _ESPHOME_NAME_RE.match(new_name):
        return (_tool_error(
            "new_name must be a valid ESPHome device name: lowercase letters, digits and hyphens, not starting "
            "or ending with a hyphen, 31 characters or fewer."), "invalid_request", resource), rel, "", None
    if "new_friendly_name" in args and (message := _esphome_friendly_refusal(args["new_friendly_name"])):
        return (_tool_error(message), "invalid_request", resource), rel, "", None
    configured, text = await hass.async_add_executor_job(esphome_rename_current, path, rel)
    if new_name == configured:
        return (_tool_error("The device already has that name."), "invalid_request", resource), rel, "", None
    target = f"{new_name}.yaml"
    # An in-place rename lands on the device's own file and only changes esphome.name.
    if target != rel:
        located = await hass.async_add_executor_job(esphome_tools._locate_esphome_file, hass, target)
        if located is not None and located[2]:
            # The Device Builder writes the renamed file up front; landing on another file would replace it.
            return (_tool_error(f"A configuration named {target} already exists."), "invalid_request", resource), \
                rel, "", None
    if inflight := await esphome_tools._esphome_inflight_refusal(hass, url, rel, resource):
        return inflight, rel, "", None
    check_request_authority()
    refusal, _path, rel = await esphome_tools._esphome_file_precheck(hass, access_key, args, _TOOL, write=True)
    if refusal is not None:
        return refusal, rel, "", None
    return None, rel, new_name, text


def _esphome_action_services(hass: HomeAssistant, entry: Any) -> list[dict]:
    """The device's user-defined actions with the Home Assistant service each one occupies now."""
    runtime = getattr(entry, "runtime_data", None) if entry is not None else None
    device_info = getattr(runtime, "device_info", None)
    if runtime is None or device_info is None:
        return []
    return esphome_tools._esphome_declared_actions(hass, device_info, runtime)


def _esphome_rename_diff(
    hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord, args: dict, rel: str,
) -> dict:
    """The approval card of a rename. Best-effort: it never raises, and an unknown device gives a thinner card."""
    new_name = str(args.get("new_name", ""))
    entry = esphome_tools._esphome_device_for_file(hass, rel)
    runtime = getattr(entry, "runtime_data", None)
    device = getattr(getattr(runtime, "device_info", None), "name", None)
    # runtime.available, not the entry state: a powered-off device keeps a loaded entry.
    online = bool(getattr(runtime, "available", False))
    preview: dict[str, Any] = {
        "file": rel, "device": device, "new_name": new_name, "new_file": f"{new_name}.yaml",
        "compiles_and_flashes": True, "device_online": online,
    }
    if isinstance(args.get("new_friendly_name"), str):
        preview["new_friendly_name"] = args["new_friendly_name"]
    if entry is not None:
        rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        preview["entities"] = sorted(row.entity_id for row in rows)
        modes = {row.entity_id: mode for row in rows
                 if (mode := entity_control_mode(data.mesa, access_key, row.entity_id)) is not None}
        if modes:
            preview["mesa_control_modes"] = modes
    actions = _esphome_action_services(hass, entry)
    prefix = new_name.replace("-", "_")
    if actions:
        # A user-defined action's service is named after the device, so every caller of one breaks.
        preview["action_services_renamed"] = [
            f"{action['ha_service']} becomes esphome.{prefix}_{action['name']}" for action in actions]
        preview["action_services_warning"] = (
            "Any automation, script or scene calling one of these actions stops working until it is updated to "
            "the new service name. The new service is registered only once this device's ESPHome config entry "
            "reconnects, so reload that entry (or restart Home Assistant) after the flash."
        )
    preview["retained"] = (
        "Entities, entity IDs, areas, history and MESA profiles are keyed on the device MAC, not its name, so "
        "they survive the rename."
    )
    if not online:
        # The Device Builder probes the device itself, so an unavailable one may still be flashed.
        preview["offline_note"] = (
            "Home Assistant cannot reach this device, so the flash will probably fail. The Device Builder "
            "judges reachability separately and may still compile and attempt an over-the-air flash. A rename "
            "whose flash fails is reverted in full, so nothing is left half-applied."
        )
    preview["warning"] = (
        "Replaces the firmware the device is running. A bad image can leave it unreachable until it is "
        "reflashed over a cable."
    )
    label = device or rel
    summary = (_summary("esphome.rename.services", device=label, new_name=new_name, count=len(actions))
               if actions else _summary("esphome.rename", device=label, new_name=new_name))
    return {
        "kind": "system_action", **summary,
        "target": {"type": "device", "id": label, "label": label},
        "preview": preview,
    }


async def esphome_rename_mesa_gate(
    hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord, args: dict, rel: str, diff: Any,
    request_id: str, client_ip: str | None,
) -> Result | list[str]:
    """Apply MESA to a rename over every registry entity of every adopted owner of the file.

    Returns the refusal or pending approval, else advisory warnings. As for a firmware install, an
    orphan file has no device to judge, and an owner that cannot be established warns in Advisory
    and is refused where policy must hold.
    """
    declared = (await esphome_tools._esphome_scope_declared(
        hass, access_key, [rel], write=True, reaches_device=True)).get(rel)
    owners = esphome_tools._esphome_entries_for_file(hass, rel, declared)
    if not esphome_tools._esphome_file_in_scope(hass, access_key, rel, write=True, declared=declared):
        return _tool_error(_ESPHOME_NOT_FOUND), "denied", f"esphome:{rel}"
    registry = er.async_get(hass)
    entities = sorted({row.entity_id for entry in owners
                       for row in er.async_entries_for_config_entry(registry, entry.entry_id)})
    if not entities and data.mesa is not None:
        if not owners and esphome_tools._esphome_file_is_orphan(hass, rel, declared):
            return []
        devices = dr.async_get(hass)
        device_ids = [device.id for entry in owners for device in dr.async_entries_for_config_entry(devices, entry.entry_id)]
        if not any(unresolved_context_refused(data, device_id) for device_id in (None, *device_ids)):
            note_mesa_advisory([UNRESOLVED_CONTEXT_WARNING])
            return [UNRESOLVED_CONTEXT_WARNING]
    outcome = await async_apply_mesa_to_call(
        hass, data, access_key, domain="esphome", service="rename", service_data={}, entities=entities,
        request_id=request_id or _TOOL, client_ip=client_ip, session_id=request_id or _TOOL,
        confirm_approved=_approved_exec_ctx.get(), approval_tool_name=_TOOL, approval_args=args,
        approval_diff=diff, require_all=True,
    )
    if outcome.blocked:
        fire_mesa_blocked_event(hass, access_key, outcome.blocked)
    if outcome.decision == "pending":
        return await _pending_or_inline(hass, data, access_key, outcome.approval)
    if outcome.decision == "deny":
        return _tool_refused_before_write(MESA_DENIED_MESSAGE), "denied", f"esphome:{rel}"
    return outcome.warnings


async def _tool_rename_esphome_device(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: rename a device and flash it, gated on the stricter of cap_esphome_write and cap_esphome_flash."""
    if esphome_rename_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    args, error = handler_arguments(_TOOL, args)
    if error:
        return _tool_error(error), "invalid_request", _TOOL
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_error(_ESPHOME_BUILDER_ABSENT), "invalid_request", _TOOL
    refusal, rel, _new_name, text = await esphome_rename_precheck(hass, access_key, url, args)
    if refusal is not None:
        return refusal
    args = _bind_reviewed(args, text)

    def esphome_rename_card() -> dict:
        return _esphome_rename_diff(hass, data, access_key, args, rel)

    refused = await esphome_rename_mesa_gate(hass, data, access_key, args, rel, esphome_rename_card, request_id, client_ip)
    if isinstance(refused, tuple):
        return refused
    cap = strictest_capability(access_key, CAP_ESPHOME_WRITE, "cap_esphome_flash") or CAP_ESPHOME_WRITE
    blocked = await _gate(cap, access_key, hass, data, tool_name=_TOOL, args=args,
                          request_id=request_id, client_ip=client_ip, diff=esphome_rename_card)
    if blocked is not None:
        return blocked
    return await _execute_rename_esphome_device(args, access_key, hass, data, request_id=request_id, client_ip=client_ip)


@write_boundary
async def _execute_rename_esphome_device(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """Recheck the capabilities, the file, running jobs and MESA, then send devices/rename.

    A MESA approval carries no capability of its own, so every capability is read here again.
    Never versioned: the file change is part of the flash, and the Device Builder reverts a failed one.
    """
    if esphome_rename_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_error(_ESPHOME_BUILDER_ABSENT), "invalid_request", _TOOL
    refusal, rel, new_name, text = await esphome_rename_precheck(hass, access_key, url, args)
    if refusal is not None:
        return refusal
    if stale := _reviewed_conflict(args, text, _TOOL):
        return stale
    advisory = await esphome_rename_mesa_gate(
        hass, data, access_key, args, rel, lambda: _esphome_rename_diff(hass, data, access_key, args, rel),
        request_id, client_ip)
    if isinstance(advisory, tuple):
        return advisory
    payload: dict[str, Any] = {"configuration": rel, "new_name": new_name}
    if isinstance(args.get("new_friendly_name"), str):
        payload["new_friendly_name"] = args["new_friendly_name"]
    check_request_authority()
    try:
        res = await esphome_tools.async_builder_command(
            hass, url, "devices/rename", payload, timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
    except BuilderCommandError as err:
        return await _esphome_rename_refusal(hass, access_key, rel, err)
    except BuilderUnavailable:
        # The command may have been received, and a queued chain flashes the device: never retry blind.
        return _tool_uncertain({
            "status": "unknown", "retry_safe": False,
            "message": ("The ESPHome Device Builder stopped answering after the rename was sent, so whether a build "
                        "and flash were queued is unknown. Check with get_esphome_job for this file before anything "
                        "else; do not call rename_esphome_device again until you know."),
        }), "invalid_request", f"esphome:{rel}"
    except BuilderError as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}")
    return _with_mesa_advisory(_esphome_rename_result(hass, res, rel, new_name, args), advisory)


async def _esphome_rename_refusal(hass: HomeAssistant, access_key: AccessKeyRecord, rel: str, err: BuilderCommandError) -> Result:
    """The Device Builder's refusal, its text scrubbed like build output: it can quote the file."""
    message = f"The ESPHome Device Builder refused the rename: {err.error_code}"
    if err.details:
        path = os.path.join(hass.config.config_dir, "esphome", rel)
        values = await hass.async_add_executor_job(esphome_tools._esphome_scrub_values, hass, path)
        view = esphome_tools._esphome_entity_view(access_key, hass)
        details = await hass.async_add_executor_job(esphome_tools._esphome_builder_text, err.details, values, view, hass)
        message += f" ({details})"
    return _tool_error(message), "invalid_request", f"esphome:{rel}"


def _esphome_rename_result(hass: HomeAssistant, res: Any, rel: str, new_name: str, args: dict) -> Result:
    """Report the queued chain, or the configuration-only rename, never guessing at a reply it cannot read."""
    result = res.result if isinstance(res.result, dict) else {}
    raw_job = result.get("job")
    job_id = esphome_rename_job_id(raw_job)
    new_file = result.get("configuration")
    body: dict[str, Any] = {
        "file": rel, "new_name": new_name,
        "new_file": new_file if isinstance(new_file, str) and new_file else f"{new_name}.yaml",
    }
    if isinstance(args.get("new_friendly_name"), str):
        body["new_friendly_name"] = args["new_friendly_name"]
    if raw_job is not None and job_id is None:
        # A job present but unreadable is neither shape: whether the device is being flashed is unknown.
        note = version_mismatch_note("devices/rename", res.server_version, res.esphome_version)
        return _tool_uncertain({
            "status": "unknown", "retry_safe": False,
            "message": ("The ESPHome Device Builder replied with a rename job this version of Phoenix MCP cannot "
                        "read, so it is not possible to say whether the device is being reflashed. Check the "
                        "ESPHome dashboard directly before doing anything else." + (f" {note}" if note else "")),
        }), "invalid_request", f"esphome:{rel}"
    if job_id:
        # The upload runs under the old configuration, which the rename removes: both jobs are
        # judged by the renamed file, so they can be followed to the end.
        tail_id = esphome_rename_job_id(result.get("tail_job"))
        for started in (job_id, tail_id):
            esphome_tools._esphome_remember_job(hass, started, body["new_file"])
        body.update(job_id=job_id, tail_job_id=tail_id,
                    status=(raw_job or {}).get("status", "queued") if isinstance(raw_job, dict) else "queued",
                    note=_ESPHOME_RENAME_NOTE)
    else:
        body.update(flashed=False, config_only=True, note=_ESPHOME_CONFIG_ONLY_NOTE)
    return _tool_success(json.dumps(body, default=str)), "allowed", f"esphome:{rel}"
