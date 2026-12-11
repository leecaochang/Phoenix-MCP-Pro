"""add_esphome_component: add one component block to a device file, previewed by the Device Builder.

The Builder merges the block into the text Phoenix read without saving it (devices/add_component
with that text as its draft). Phoenix holds the result to the credential rules, shows both sides
masked, and saves exactly the reviewed text with devices/update_config and the read text as
`expected`, so the Builder writes only while the file is unchanged and keeps the previous
version in its history. A write is kept in Changes as esphome_yaml.
"""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..catalog_text import diff_summary_fields as _summary
from ..data import PhoenixData
from ..esphome_builder import BuilderAuthRequired, BuilderCommandError, BuilderError
from ..esphome_constants import ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS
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
    ESPHOME_FIELDS_MAX_CHARS, ESPHOME_IDENTIFIER_RE, EsphomeDraftChecked, EsphomeDraftRead, esphome_after_in_scope,
    esphome_builder_dry_run, esphome_builder_refused, esphome_draft_check, esphome_draft_read,
    esphome_effect_uncertain, esphome_json_refusal, esphome_reach_refusal, esphome_same_text,
)
from .esphome_write import (
    _ESPHOME_NO_BUILDER, _ESPHOME_REFUSED_CODES, _ESPHOME_WRITE_NOTE, RESOURCE_TYPE, _esphome_owner_preview,
    _esphome_refused, esphome_read_back, esphome_write_denied,
)
from .review_reasons import noting_reasons
from .tool_defs import ADD_ESPHOME_COMPONENT, CAP_ESPHOME_WRITE

_TOOL = ADD_ESPHOME_COMPONENT

Result = tuple[dict, str, str]


def _esphome_component_args_refusal(args: dict) -> str | None:
    component_id = args.get("component_id")
    if not isinstance(component_id, str) or not ESPHOME_IDENTIFIER_RE.fullmatch(component_id):
        return "component_id must be a component id from get_esphome_component, e.g. sensor.dht or i2c."
    fields = args.get("fields", {})
    if not isinstance(fields, dict):
        return "fields must be an object of the component's options."
    return esphome_json_refusal(fields, "fields", ESPHOME_FIELDS_MAX_CHARS)


async def esphome_component_preview(
    hass: HomeAssistant, access_key: AccessKeyRecord, url: str, args: dict,
) -> tuple[Result | None, str, str, EsphomeDraftRead | None, EsphomeDraftChecked | None]:
    """(refusal, path, rel, read, checked): the jail, write scope, the Builder's dry-run merge and its checks.

    Shared by the tool and the executor, so a change during an approval is caught when it runs.
    """
    refusal, path, rel = await esphome_tools._esphome_file_precheck(hass, access_key, args, _TOOL, write=True)
    if refusal is not None:
        return refusal, path, rel, None, None
    read = await hass.async_add_executor_job(esphome_draft_read, hass, path, rel)
    if isinstance(read, str):
        outcome = "not_found" if read == _ESPHOME_NOT_FOUND else "invalid_request"
        return (_tool_refused_before_write(read), outcome, f"esphome:{rel}"), path, rel, None, None
    try:
        res = await esphome_builder_dry_run(hass, url, "devices/add_component", {
            "configuration": rel, "component_id": args["component_id"], "fields": args.get("fields", {}),
            "yaml": read.before,
        })
    except BuilderCommandError as err:
        return await _esphome_component_refusal(hass, access_key, path, rel, err), path, rel, None, None
    except BuilderError as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}"), path, rel, None, None
    merged = res.result.get("yaml") if isinstance(res.result, dict) else None
    if not isinstance(merged, str):
        return _esphome_refused("The ESPHome Device Builder answered the merge in a shape this version of "
                                "Phoenix MCP cannot read; nothing was written.", rel), path, rel, None, None
    if esphome_same_text(merged, read.before):
        return _esphome_refused("The file already has this component (or a block with the same id), so the "
                                "Device Builder added nothing.", rel), path, rel, None, None
    checked = await hass.async_add_executor_job(esphome_draft_check, hass, rel, read.before, merged)
    if isinstance(checked, str):
        return _esphome_refused(checked, rel), path, rel, None, None
    if not await esphome_after_in_scope(hass, access_key, rel, read.before, merged, checked.declared):
        return (_tool_error(_ESPHOME_NOT_FOUND), "denied", f"esphome:{rel}"), path, rel, None, None
    refusal, _reasons = esphome_reach_refusal(hass, access_key, rel, checked.judged)
    return refusal, path, rel, read, checked


async def _esphome_component_refusal(
    hass: HomeAssistant, access_key: AccessKeyRecord, path: str, rel: str, err: BuilderCommandError,
) -> Result:
    """The Builder's refusal of the merge, its text scrubbed like build output: it can quote the file."""
    if err.error_code == ESPHOME_BUILDER_TOO_OLD:
        return esphome_too_old_refusal(rel, err)
    message = (f"The ESPHome Device Builder refused to add the component ({err.error_code}); nothing was "
               "written. Check component_id and fields with get_esphome_component.")
    # Only an argument refusal is relayed: a precondition refusal carries a diff of the file.
    if err.details and err.error_code == "invalid_args":
        values = await hass.async_add_executor_job(esphome_tools._esphome_scrub_values, hass, path)
        view = esphome_tools._esphome_entity_view(access_key, hass)
        details = await hass.async_add_executor_job(esphome_tools._esphome_builder_text, err.details, values, view, hass)
        message += f" Details: {details[:512]}"
    return _tool_refused_before_write(message), "invalid_request", f"esphome:{rel}"


def _esphome_component_diff(hass: HomeAssistant, rel: str, component: str, read: EsphomeDraftRead,
                            checked: EsphomeDraftChecked) -> dict:
    """The approval diff of a component add, as written: only the administrator reviews it."""
    device, entities = _esphome_owner_preview(hass, rel, checked.declared)
    summary = (_summary("esphome_component.add.device", file=rel, component=component, device=device,
                        count=len(entities))
               if device else _summary("esphome_component.add", file=rel, component=component))
    return {
        "kind": "yaml_diff", **summary,
        "target": {"type": "file", "id": f"esphome/{rel}", "label": rel},
        "before": _truncate(read.before),
        "after": _truncate(checked.after),
        "preview": {
            "file": rel, "component": component, "device": device, "entities": entities,
            # The write lands in the file only; the device runs its old firmware until an install.
            "flashes_device": False,
        },
    }


async def _tool_add_esphome_component(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: add one component block to a device file, approval-gated by cap_esphome_write."""
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    args, error = handler_arguments(_TOOL, args)
    if error:
        return _tool_error(error), "invalid_request", _TOOL
    if message := _esphome_component_args_refusal(args):
        return _tool_error(message), "invalid_request", _TOOL
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", _TOOL
    refusal, _path, rel, read, checked = await esphome_component_preview(hass, access_key, url, args)
    if refusal is not None:
        return refusal
    assert read is not None and checked is not None
    args = _bind_reviewed(args, [read.before, checked.after])
    component = args["component_id"]
    _refusal, reasons = esphome_reach_refusal(hass, access_key, rel, checked.judged)
    blocked = await _gate(
        CAP_ESPHOME_WRITE, access_key, hass, data, tool_name=_TOOL, args=args, request_id=request_id,
        client_ip=client_ip, review=bool(reasons),
        diff=noting_reasons(lambda: _esphome_component_diff(hass, rel, component, read, checked), reasons),
    )
    if blocked is not None:
        return blocked
    return await _execute_add_esphome_component(args, access_key, hass, data)


@write_boundary
async def _execute_add_esphome_component(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Merge again, require the reviewed file and result, save exactly that text, read back, keep the version.

    devices/update_config carries the read text as `expected`, so the Builder saves only while the file
    still holds it: there is no window between the check and the write.
    """
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    if message := _esphome_component_args_refusal(args):
        return _tool_error(message), "invalid_request", _TOOL
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", _TOOL
    refusal, path, rel, read, checked = await esphome_component_preview(hass, access_key, url, args)
    if refusal is not None:
        return refusal
    assert read is not None and checked is not None
    if stale := _reviewed_conflict(args, [read.before, checked.after], _TOOL):
        return stale
    check_request_authority()
    try:
        await esphome_tools.async_builder_command(
            hass, url, "devices/update_config",
            {"configuration": rel, "content": checked.after, "expected": read.before},
            timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS,
        )
    except BuilderCommandError as err:
        # The message of a refused save quotes the file as it is now, so it is never relayed.
        if err.error_code == "precondition_failed":
            return _esphome_refused("The file changed while this component was prepared; nothing was written. "
                                    "Try again.", rel)
        if err.error_code == "not_found":
            return _tool_refused_before_write(_ESPHOME_NOT_FOUND), "not_found", f"esphome:{rel}"
        if err.error_code in _ESPHOME_REFUSED_CODES:
            return esphome_builder_refused(rel, err.error_code, "the file")
        return await esphome_effect_uncertain(hass, path, rel, checked.after, err.error_code, "saving")
    except BuilderAuthRequired as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}")
    except BuilderError:
        return await esphome_effect_uncertain(hass, path, rel, checked.after, None, "saving")
    view = esphome_tools._esphome_entity_view(access_key, hass)
    observed, new_hash = await hass.async_add_executor_job(esphome_read_back, hass, path, rel, view)
    await _record_version(
        data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel, action="edit",
        before=_version_content_payload(read.before, path=rel),
        after=_version_content_payload(checked.after, path=rel), alias=rel,
    )
    body: dict[str, Any] = {
        "file": rel, "component_id": args["component_id"], "verified": esphome_same_text(observed, checked.after),
        "content_hash": new_hash, "note": _ESPHOME_WRITE_NOTE,
    }
    return _tool_success(json.dumps(body)), "allowed", f"esphome:{rel}"
