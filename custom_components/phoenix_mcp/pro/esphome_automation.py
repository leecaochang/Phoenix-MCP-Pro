"""set_esphome_automation and delete_esphome_automation: change one automation in a device file.

The Device Builder renders the change over the text Phoenix read without saving it
(automations/upsert or automations/delete with save false) and answers with a line splice,
which Phoenix applies locally and shows masked on both sides. The approved write is the same
command with save true and, for an automation already there, `expected` set to the raw YAML
automations/parse reported for it, which the Builder compares before writing. A delete that
empties its section (ESPHome rejects `interval:` alone) drops that key too and is saved whole with
devices/update_config, guarded by the text Phoenix read. Phoenix compares
that YAML with its own read as data and never relays it. A write is kept in Changes as esphome_yaml.
"""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..approvals import DiffSource
from ..catalog_text import diff_summary_fields as _summary
from ..data import PhoenixData
from ..esphome_builder import BuilderAuthRequired, BuilderCommandError, BuilderError
from ..esphome_constants import ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS
import yaml

from ..esphome_yaml import YamlParseError, _compose, _keys, apply_line_splice
from ..request_authority import check_request_authority, write_boundary
from ..tool_common import (
    _CAP_FORBIDDEN_MESSAGE, _bind_reviewed, _gate, _record_version, _reviewed_conflict, _tool_error,
    _tool_refused_before_write, _tool_success, _truncate, _version_content_payload,
)
from ..tool_contracts import handler_arguments
from ..tools import esphome as esphome_tools
from ..tools.esphome import _ESPHOME_NOT_FOUND
from .esphome_draft import (
    ESPHOME_BUILDER_TOO_OLD, esphome_too_old_refusal,
    ESPHOME_AUTOMATION_MAX_CHARS, ESPHOME_IDENTIFIER_RE, EsphomeDraftChecked, EsphomeDraftRead,
    esphome_after_in_scope, esphome_builder_dry_run, esphome_builder_refused, esphome_draft_check,
    esphome_draft_read, esphome_effect_uncertain, esphome_json_refusal, esphome_reach_refusal, esphome_read_now,
    esphome_same_text,
)
from .esphome_write import (
    _ESPHOME_NO_BUILDER, _ESPHOME_REFUSED_CODES, _ESPHOME_WRITE_NOTE, RESOURCE_TYPE, _esphome_owner_preview,
    _esphome_refused, esphome_read_back, esphome_write_denied,
)
from .review_reasons import noting_reasons
from .tool_defs import CAP_ESPHOME_WRITE, DELETE_ESPHOME_AUTOMATION, SET_ESPHOME_AUTOMATION

Result = tuple[dict, str, str]

# Each location kind with its fields, as the Builder's AutomationLocation types declare them
# (device-builder models/automations.py); True marks a field that may be left out.
_ESPHOME_LOCATION_FIELDS: dict[str, dict[str, tuple[type, bool]]] = {
    "script": {"id": (str, False)},
    "interval": {"index": (int, False)},
    "component_on": {"component_id": (str, False), "trigger": (str, False), "index": (int, True)},
    "component_action": {"component_id": (str, False), "field": (str, False)},
    "device_on": {"trigger": (str, False), "index": (int, True)},
    "light_effect": {"component_id": (str, False), "index": (int, False)},
    "api_action": {"action_name": (str, False)},
}
_ESPHOME_LOCATION_MAX_INDEX = 10_000
_ESPHOME_TREE_KEYS = frozenset({"trigger_id", "trigger_params", "actions"})


def _esphome_location_refusal(location: Any) -> str | None:
    kinds = ", ".join(sorted(_ESPHOME_LOCATION_FIELDS))
    if not isinstance(location, dict) or location.get("kind") not in _ESPHOME_LOCATION_FIELDS:
        return f"location must be an object whose kind is one of {kinds}, as get_esphome_automations lists it."
    fields = _ESPHOME_LOCATION_FIELDS[location["kind"]]
    if extra := sorted(set(location) - set(fields) - {"kind"}):
        return f"A {location['kind']} location does not take {', '.join(map(str, extra))}."
    for name, (kind, optional) in fields.items():
        value = location.get(name)
        if value is None and optional:
            continue
        if kind is int:
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= _ESPHOME_LOCATION_MAX_INDEX:
                return f"location.{name} must be a whole number from 0."
        elif not isinstance(value, str) or not ESPHOME_IDENTIFIER_RE.fullmatch(value):
            return f"location.{name} must be an id as get_esphome_automations lists it."
    return None


def esphome_location_wire(location: dict) -> dict:
    """The location as the Builder reads it: an index left out or null is the single-handler form."""
    return {key: value for key, value in location.items() if value is not None}


def esphome_location_label(location: dict) -> str:
    """The automation's place in the device file, in its own option names, for the approval summary.

    A path such as button_1.on_press or interval[2], never words, since the summary around it is translated.
    """
    kind, index = location["kind"], location.get("index")
    suffix = f"[{index}]" if isinstance(index, int) else ""
    return {
        "script": lambda: f"script.{location['id']}",
        "interval": lambda: f"interval{suffix}",
        "component_on": lambda: f"{location['component_id']}.{location['trigger']}{suffix}",
        "component_action": lambda: f"{location['component_id']}.{location['field']}",
        "device_on": lambda: f"esphome.{location['trigger']}{suffix}",
        "light_effect": lambda: f"{location['component_id']}.effects{suffix}",
        "api_action": lambda: f"api.actions.{location['action_name']}",
    }[kind]()


def _esphome_automation_args_refusal(args: dict, deleting: bool) -> str | None:
    if message := _esphome_location_refusal(args.get("location")):
        return message
    if deleting:
        return None
    tree = args.get("automation")
    if not isinstance(tree, dict) or set(tree) - _ESPHOME_TREE_KEYS:
        return ("automation must be an object with trigger_id, trigger_params and actions, built from the "
                "building blocks get_esphome_automations describes.")
    return esphome_json_refusal(tree, "automation", ESPHOME_AUTOMATION_MAX_CHARS)


def esphome_automation_row(parsed: Any, location: dict) -> dict | None:
    """The automations/parse row at a location, compared as data; None when there is none."""
    wanted = esphome_location_wire(location)
    for row in parsed if isinstance(parsed, list) else []:
        if isinstance(row, dict) and isinstance(row.get("location"), dict) \
                and esphome_location_wire(row["location"]) == wanted:
            return row
    return None


def esphome_row_expected(before: str, row: dict) -> str | None:
    """The row's raw YAML when it holds the same data as Phoenix's own read of those lines, else None."""
    first, last, reported = row.get("from_line"), row.get("to_line"), row.get("raw_yaml")
    if not (isinstance(first, int) and isinstance(last, int) and not isinstance(first, bool)
            and not isinstance(last, bool) and isinstance(reported, str)):
        return None
    lines = before.splitlines(keepends=True)
    if not 1 <= first <= last <= len(lines):
        return None
    return reported if esphome_tools._esphome_same_slice("".join(lines[first - 1:last]), reported) else None


def esphome_apply_splice(before: str, result: Any) -> str | None:
    """The text a yaml_diff reply leaves, applied locally; None for a reply this version cannot read."""
    diff = result.get("yaml_diff") if isinstance(result, dict) else None
    if not isinstance(diff, dict):
        return None
    first, last, replacement = diff.get("fromLine"), diff.get("toLine"), diff.get("replacement")
    if not (isinstance(first, int) and isinstance(last, int) and not isinstance(first, bool)
            and not isinstance(last, bool) and isinstance(replacement, str)):
        return None
    try:
        return apply_line_splice(before, first, last, replacement)
    except ValueError:
        return None


def _esphome_emptied(node: Any) -> bool:
    """Whether a value node is the empty value a delete leaves where a list or mapping stood."""
    return isinstance(node, yaml.ScalarNode) and node.value == "" and not str(node.tag).startswith("!")


def esphome_drop_emptied(before: str, after: str) -> str:
    """``after`` without the keys a delete left empty, which ESPHome rejects (`interval:` alone).

    A key is dropped when it held a non-empty list or mapping in ``before`` and holds nothing in
    ``after``, at any depth reached through mappings. A blank line left doubled by the drop goes too.
    """
    try:
        old, new = _compose(before), _compose(after)
    except YamlParseError:
        return after
    drop: list[int] = []

    def walk(was: Any, now: Any) -> None:
        if not isinstance(was, yaml.MappingNode) or not isinstance(now, yaml.MappingNode):
            return
        earlier = _keys(was)
        for key, value in now.value:
            prior = earlier.get(key.value) if isinstance(key, yaml.ScalarNode) else None
            if prior is None:
                continue
            if _esphome_emptied(value) and isinstance(prior, (yaml.SequenceNode, yaml.MappingNode)) and prior.value:
                drop.append(key.start_mark.line)
            else:
                walk(prior, value)
    walk(old, new)
    if not drop:
        return after
    lines = after.splitlines(keepends=True)
    for index in sorted(drop, reverse=True):
        del lines[index]
        if index > 0 and not lines[index - 1].strip() and (index >= len(lines) or not lines[index].strip()):
            del lines[index - 1]
    return "".join(lines)


class EsphomeAutomationPlan:
    """What a reviewed automation change will send and leave: the read, the checked result, `expected`.

    ``reasons`` say why a person reviews the change whatever the capability allows. ``whole_file`` marks a delete that also drops the section it emptied: the Builder's own delete
    would leave that section empty, so the file is saved whole, guarded by the text Phoenix read.
    """

    def __init__(self, path: str, rel: str, read: EsphomeDraftRead, checked: EsphomeDraftChecked,
                 expected: str | None, reasons: list[str], whole_file: bool = False) -> None:
        self.path, self.rel, self.read, self.checked, self.expected = path, rel, read, checked, expected
        self.reasons = reasons
        self.whole_file = whole_file


async def esphome_automation_preview(
    hass: HomeAssistant, access_key: AccessKeyRecord, url: str, args: dict, tool: str, *, deleting: bool,
) -> Result | EsphomeAutomationPlan:
    """The jail, write scope, the parse, the Builder's dry run applied locally, and the checks.

    Shared by the tool and the executor, so a change during an approval is caught when it runs.
    """
    refusal, path, rel = await esphome_tools._esphome_file_precheck(hass, access_key, args, tool, write=True)
    if refusal is not None:
        return refusal
    read = await hass.async_add_executor_job(esphome_draft_read, hass, path, rel)
    if isinstance(read, str):
        outcome = "not_found" if read == _ESPHOME_NOT_FOUND else "invalid_request"
        return _tool_refused_before_write(read), outcome, f"esphome:{rel}"
    location = esphome_location_wire(args["location"])
    try:
        # The persisted text Phoenix read, so the row and the dry run describe exactly that file.
        parsed = await esphome_tools.async_builder_command(
            hass, url, "automations/parse", {"configuration": rel, "yaml": read.before},
            timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
        row = esphome_automation_row(parsed.result, location)
        expected = esphome_row_expected(read.before, row) if row is not None else None
        if row is not None and expected is None:
            return _esphome_refused("The Device Builder read the automation differently from the file Phoenix "
                                    "read; nothing was written. Ask again.", rel)
        if deleting and row is None:
            return _esphome_refused("There is no automation at that location. List them with "
                                    "get_esphome_automations and existing true.", rel)
        request: dict[str, Any] = {"configuration": rel, "location": location, "yaml": read.before, "save": False}
        if not deleting:
            request["automation"] = args["automation"]
        if expected is not None:
            request["expected"] = expected
        command = "automations/delete" if deleting else "automations/upsert"
        res = await esphome_builder_dry_run(hass, url, command, request)
    except BuilderCommandError as err:
        return await _esphome_automation_refusal(hass, access_key, path, rel, err)
    except BuilderError as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}")
    after = esphome_apply_splice(read.before, res.result)
    if after is None:
        return _esphome_refused("The ESPHome Device Builder answered in a shape this version of Phoenix MCP "
                                "cannot read; nothing was written.", rel)
    spliced = after
    if deleting:
        after = await hass.async_add_executor_job(esphome_drop_emptied, read.before, spliced)
    checked = await hass.async_add_executor_job(esphome_draft_check, hass, rel, read.before, after)
    if isinstance(checked, str):
        return _esphome_refused(checked, rel)
    if not await esphome_after_in_scope(hass, access_key, rel, read.before, after, checked.declared):
        return _tool_error(_ESPHOME_NOT_FOUND), "denied", f"esphome:{rel}"
    refusal, reasons = esphome_reach_refusal(hass, access_key, rel, checked.judged)
    if refusal is not None:
        return refusal
    return EsphomeAutomationPlan(path, rel, read, checked, expected, reasons, whole_file=after != spliced)


async def _esphome_automation_refusal(
    hass: HomeAssistant, access_key: AccessKeyRecord, path: str, rel: str, err: BuilderCommandError,
) -> Result:
    """The Builder's refusal of a dry run, its text scrubbed like build output: it can quote the file."""
    if err.error_code == ESPHOME_BUILDER_TOO_OLD:
        return esphome_too_old_refusal(rel, err)
    message = (f"The ESPHome Device Builder refused the automation change ({err.error_code}); nothing was "
               "written.")
    # Only an argument refusal is relayed: a precondition refusal carries a diff of the file.
    if err.details and err.error_code == "invalid_args":
        values = await hass.async_add_executor_job(esphome_tools._esphome_scrub_values, hass, path)
        view = esphome_tools._esphome_entity_view(access_key, hass)
        details = await hass.async_add_executor_job(esphome_tools._esphome_builder_text, err.details, values, view, hass)
        message += f" Details: {details[:512]}"
    return _tool_refused_before_write(message), "invalid_request", f"esphome:{rel}"


def _esphome_automation_diff(hass: HomeAssistant, plan: EsphomeAutomationPlan, location: dict, key: str) -> dict:
    """The approval diff of an automation change, as written: only the administrator reviews it."""
    rel = plan.rel
    device, entities = _esphome_owner_preview(hass, rel, plan.checked.declared)
    label = esphome_location_label(location)
    summary = (_summary(f"{key}.device", file=rel, automation=label, device=device, count=len(entities))
               if device else _summary(key, file=rel, automation=label))
    return {
        "kind": "yaml_diff", **summary,
        "target": {"type": "file", "id": f"esphome/{rel}", "label": rel},
        "before": _truncate(plan.read.before),
        "after": _truncate(plan.checked.after),
        "preview": {
            "file": rel, "automation": label, "location": location, "replaces": plan.expected is not None,
            "device": device, "entities": entities,
            # The write lands in the file only; the device runs its old firmware until an install.
            "flashes_device": False,
        },
    }


class EsphomeAutomationRequest:
    """A previewed automation change ready for the gate: the bound arguments, its approval diff and whether
    a person reviews it whatever the capability allows."""

    def __init__(self, args: dict, diff: DiffSource, review: bool) -> None:
        self.args, self.diff, self.review = args, diff, review


async def esphome_automation_request(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, *, tool: str, deleting: bool,
) -> Result | EsphomeAutomationRequest:
    """Check the arguments and preview the change; the arguments come back bound to the reviewed texts."""
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    args, error = handler_arguments(tool, args)
    if error:
        return _tool_error(error), "invalid_request", tool
    if message := _esphome_automation_args_refusal(args, deleting):
        return _tool_error(message), "invalid_request", tool
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", tool
    plan = await esphome_automation_preview(hass, access_key, url, args, tool, deleting=deleting)
    if not isinstance(plan, EsphomeAutomationPlan):
        return plan
    location = esphome_location_wire(args["location"])
    key = "esphome_automation.delete" if deleting else "esphome_automation.set"
    return EsphomeAutomationRequest(_bind_reviewed(args, [plan.read.before, plan.checked.after]),
                                    noting_reasons(lambda: _esphome_automation_diff(hass, plan, location, key),
                                                   plan.reasons), bool(plan.reasons))


async def _esphome_automation_execute(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData, *, tool: str, deleting: bool,
) -> Result:
    """Preview again, require the reviewed file and result, compare the file, save, read back, keep the version."""
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    if message := _esphome_automation_args_refusal(args, deleting):
        return _tool_error(message), "invalid_request", tool
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", tool
    plan = await esphome_automation_preview(hass, access_key, url, args, tool, deleting=deleting)
    if not isinstance(plan, EsphomeAutomationPlan):
        return plan
    rel, path, before, after = plan.rel, plan.path, plan.read.before, plan.checked.after
    if stale := _reviewed_conflict(args, [before, after], tool):
        return stale
    check_request_authority()
    # The save renders over the file the Builder reads under its own lock and takes no whole-file
    # `expected`: `expected` guards only the automation itself, and an insert only keeps every other
    # automation. So the file is compared once more here. A change elsewhere in the file landing
    # between this read and the Builder's is kept by its splice, and the read-back reports it.
    if await hass.async_add_executor_job(esphome_read_now, path) != before:
        return _esphome_refused("The file changed while this automation change was prepared; nothing was "
                                "written. Try again.", rel)
    request: dict[str, Any] = {"configuration": rel, "location": esphome_location_wire(args["location"]), "save": True}
    if not deleting:
        request["automation"] = args["automation"]
    if plan.expected is not None:
        request["expected"] = plan.expected
    try:
        if plan.whole_file:
            await esphome_tools.async_builder_command(
                hass, url, "devices/update_config", {"configuration": rel, "content": after, "expected": before},
                timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
        elif deleting:
            await esphome_tools.async_builder_command(
                hass, url, "automations/delete", request, timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
        else:
            await esphome_tools.async_builder_command(
                hass, url, "automations/upsert", request, timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
    except BuilderCommandError as err:
        # Every refusal is decided before the Builder writes; its text can quote the file.
        if err.error_code == "precondition_failed":
            return _esphome_refused("The automation or the file changed while this change was prepared; nothing "
                                    "was written. List the automations again and retry.", rel)
        if err.error_code == "not_found":
            return _tool_refused_before_write(_ESPHOME_NOT_FOUND), "not_found", f"esphome:{rel}"
        if err.error_code in _ESPHOME_REFUSED_CODES:
            return esphome_builder_refused(rel, err.error_code, "the automation change")
        return await esphome_effect_uncertain(hass, path, rel, after, err.error_code, "saving")
    except BuilderAuthRequired as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}")
    except BuilderError:
        return await esphome_effect_uncertain(hass, path, rel, after, None, "saving")
    view = esphome_tools._esphome_entity_view(access_key, hass)
    observed, new_hash = await hass.async_add_executor_job(esphome_read_back, hass, path, rel, view)
    await _record_version(
        data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel, action="edit",
        before=_version_content_payload(before, path=rel), after=_version_content_payload(after, path=rel),
        alias=rel,
    )
    body: dict[str, Any] = {
        "file": rel, "location": esphome_location_wire(args["location"]),
        "deleted" if deleting else "saved": True, "verified": esphome_same_text(observed, after),
        "content_hash": new_hash, "note": _ESPHOME_WRITE_NOTE,
    }
    return _tool_success(json.dumps(body)), "allowed", f"esphome:{rel}"


async def _tool_set_esphome_automation(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: add or replace one automation in a device file, approval-gated by cap_esphome_write."""
    tool = SET_ESPHOME_AUTOMATION
    request = await esphome_automation_request(args, access_key, hass, tool=tool, deleting=False)
    if not isinstance(request, EsphomeAutomationRequest):
        return request
    blocked = await _gate(CAP_ESPHOME_WRITE, access_key, hass, data, tool_name=tool, args=request.args,
                          request_id=request_id, client_ip=client_ip, diff=request.diff, review=request.review)
    if blocked is not None:
        return blocked
    return await _execute_set_esphome_automation(request.args, access_key, hass, data)


@write_boundary
async def _execute_set_esphome_automation(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck and save one automation with automations/upsert, save true and the parsed `expected`."""
    return await _esphome_automation_execute(args, access_key, hass, data, tool=SET_ESPHOME_AUTOMATION, deleting=False)


async def _tool_delete_esphome_automation(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: remove one automation from a device file, approval-gated by cap_esphome_write."""
    tool = DELETE_ESPHOME_AUTOMATION
    request = await esphome_automation_request(args, access_key, hass, tool=tool, deleting=True)
    if not isinstance(request, EsphomeAutomationRequest):
        return request
    blocked = await _gate(CAP_ESPHOME_WRITE, access_key, hass, data, tool_name=tool, args=request.args,
                          request_id=request_id, client_ip=client_ip, diff=request.diff, review=request.review)
    if blocked is not None:
        return blocked
    return await _execute_delete_esphome_automation(request.args, access_key, hass, data)


@write_boundary
async def _execute_delete_esphome_automation(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck and remove one automation with automations/delete, save true and the parsed `expected`."""
    return await _esphome_automation_execute(args, access_key, hass, data, tool=DELETE_ESPHOME_AUTOMATION,
                                             deleting=True)
