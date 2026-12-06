"""create_esphome_device: create a new device file in the Device Builder from its wizard.

Only the name, an optional friendly name and an optional board go to devices/create: never Wi-Fi
credentials, file content or overwrite, so the Builder generates the file, takes Wi-Fi from
secrets.yaml and refuses a name already in use. The new file states only its name, so by core's file
rule the capability decides, unless an adopted device already goes by that name: then the key must be
able to write to it. Nothing is flashed. A creation is kept in Changes as
esphome_yaml.
"""

from __future__ import annotations

import json
import os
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
    _tool_refused_before_write, _tool_success, _version_content_payload,
)
from ..tool_contracts import handler_arguments
from ..tools import esphome as esphome_tools
from ..tools.esphome import _ESPHOME_NAME_RE, _ESPHOME_PATH_REFUSED
from .esphome_draft import (
    ESPHOME_IDENTIFIER_RE, ESPHOME_NAME_OUT_OF_SCOPE, esphome_builder_refused, esphome_effect_uncertain,
    esphome_new_file_in_scope,
)
from .esphome_rename import _esphome_friendly_refusal
from .esphome_write import _ESPHOME_NO_BUILDER, RESOURCE_TYPE, esphome_read_back, esphome_write_denied
from .tool_defs import CAP_ESPHOME_WRITE, CREATE_ESPHOME_DEVICE

_TOOL = CREATE_ESPHOME_DEVICE
_ESPHOME_CREATE_NOTE = (
    "Created by the Device Builder's wizard, which keeps it in its history. The file holds a freshly "
    "generated API encryption key and takes Wi-Fi from the ESPHome secrets.yaml; you are never shown the key. "
    "No device runs this file yet: check it with validate_esphome_yaml and compile_esphome_firmware. Phoenix "
    "MCP installs only over the air, so the first install onto new hardware is done from the Device Builder "
    "over USB."
)

Result = tuple[dict, str, str]


def _esphome_create_args_refusal(args: dict) -> str | None:
    name = args.get("name")
    if not isinstance(name, str) or not _ESPHOME_NAME_RE.match(name):
        return ("name must be a valid ESPHome device name: lowercase letters, digits and hyphens, not starting "
                "or ending with a hyphen, 31 characters or fewer.")
    if "friendly_name" in args and (message := _esphome_friendly_refusal(args["friendly_name"])):
        return message.replace("new_friendly_name", "friendly_name")
    board = args.get("board_id")
    if "board_id" in args and (not isinstance(board, str) or not ESPHOME_IDENTIFIER_RE.fullmatch(board)):
        return "board_id must be a board id from get_esphome_board."
    return None


def esphome_create_payload(args: dict) -> dict[str, Any]:
    """Exactly what devices/create receives: the name and, when given, the friendly name and board.

    ssid, psk, file_content and overwrite are never sent: Wi-Fi comes from secrets.yaml, the content
    is the wizard's, and a name in use is refused rather than replaced.
    """
    payload: dict[str, Any] = {"name": args["name"]}
    for key in ("friendly_name", "board_id"):
        if isinstance(args.get(key), str):
            payload[key] = args[key]
    return payload


async def esphome_create_precheck(
    hass: HomeAssistant, access_key: AccessKeyRecord, args: dict,
) -> tuple[Result | None, str, str]:
    """(refusal, path, rel): the jail, the name's adopted owner (if any) in scope, and nothing at that path yet."""
    located = await hass.async_add_executor_job(esphome_tools._locate_esphome_file, hass, f"{args['name']}.yaml")
    if located is None:
        return (_tool_error(_ESPHOME_PATH_REFUSED), "invalid_request", _TOOL), "", ""
    path, rel, is_file = located
    if not esphome_new_file_in_scope(hass, access_key, rel, args["name"]):
        return (_tool_error(ESPHOME_NAME_OUT_OF_SCOPE), "denied", f"esphome:{rel}"), path, rel
    if is_file or await hass.async_add_executor_job(os.path.lexists, path):
        return (_tool_refused_before_write(
            f"A configuration named {rel} already exists. Choose another name, or change that file with "
            "set_esphome_yaml."), "invalid_request", f"esphome:{rel}"), path, rel
    return None, path, rel


def _esphome_create_diff(hass: HomeAssistant, rel: str, args: dict) -> dict:
    """The approval card of a creation: what the wizard is asked for, and any device by that name."""
    payload = esphome_create_payload(args)
    owner = esphome_tools._esphome_device_for_file(hass, rel)
    preview: dict[str, Any] = {
        "file": rel, **payload,
        "generated_by": "the Device Builder's wizard",
        "credentials": "a new API encryption key is generated; Wi-Fi is taken from the ESPHome secrets.yaml",
        "flashes_device": False,
    }
    if owner is not None:
        # A file named after an adopted device is that device's file: its next install would flash it.
        preview["adopted_device"] = getattr(getattr(getattr(owner, "runtime_data", None), "device_info", None),
                                            "name", None) or owner.title
    return {
        "kind": "system_action", **_summary("esphome_device.create", file=rel, name=args["name"]),
        "target": {"type": "file", "id": f"esphome/{rel}", "label": rel},
        "preview": preview,
    }


async def _tool_create_esphome_device(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: create a device file with the Builder's wizard, approval-gated by cap_esphome_write."""
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    args, error = handler_arguments(_TOOL, args)
    if error:
        return _tool_error(error), "invalid_request", _TOOL
    if message := _esphome_create_args_refusal(args):
        return _tool_error(message), "invalid_request", _TOOL
    if esphome_tools._esphome_builder_url(hass) is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", _TOOL
    refusal, _path, rel = await esphome_create_precheck(hass, access_key, args)
    if refusal is not None:
        return refusal
    args = _bind_reviewed(args, None)
    blocked = await _gate(
        CAP_ESPHOME_WRITE, access_key, hass, data, tool_name=_TOOL, args=args, request_id=request_id,
        client_ip=client_ip, diff=lambda: _esphome_create_diff(hass, rel, args),
    )
    if blocked is not None:
        return blocked
    return await _execute_create_esphome_device(args, access_key, hass, data)


@write_boundary
async def _execute_create_esphome_device(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck every device's scope and the name's absence, create through the wizard, read back, keep the version.

    The Builder refuses a name in use itself (already_exists), so the check and the write leave no window.
    """
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    if message := _esphome_create_args_refusal(args):
        return _tool_error(message), "invalid_request", _TOOL
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", _TOOL
    refusal, path, rel = await esphome_create_precheck(hass, access_key, args)
    if refusal is not None:
        return refusal
    # Reviewed as absent, and still absent: this only refuses an approval made without the binding.
    if stale := _reviewed_conflict(args, None, _TOOL):
        return stale
    check_request_authority()
    try:
        res = await esphome_tools.async_builder_command(
            hass, url, "devices/create", esphome_create_payload(args),
            timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
    except BuilderCommandError as err:
        # already_exists and invalid_args are decided before the wizard writes; its text is not relayed.
        if err.error_code == "already_exists":
            return _tool_refused_before_write(f"A configuration named {rel} already exists; nothing was created."), \
                "invalid_request", f"esphome:{rel}"
        if err.error_code == "invalid_args":
            return esphome_builder_refused(rel, err.error_code, "to create the device; check name and board_id")
        return await esphome_effect_uncertain(hass, path, rel, None, err.error_code, "creating")
    except BuilderAuthRequired as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}")
    except BuilderError:
        return await esphome_effect_uncertain(hass, path, rel, None, None, "creating")
    reported = res.result.get("configuration") if isinstance(res.result, dict) else None
    view = esphome_tools._esphome_entity_view(access_key, hass)
    text, new_hash = await hass.async_add_executor_job(esphome_read_back, hass, path, rel, view)
    if text is not None:
        await _record_version(
            data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel, action="create",
            before=None, after=_version_content_payload(text, path=rel), alias=rel,
        )
    body: dict[str, Any] = {
        "file": rel, "created": True, "verified": text is not None and reported == rel,
        "content_hash": new_hash, "note": _ESPHOME_CREATE_NOTE,
    }
    if isinstance(res.result, dict) and res.result.get("warning"):
        # Its text can quote a remote package address; the check names what to do instead.
        body["warning"] = ("The Device Builder could not fully check the board's remote package. Run "
                           "validate_esphome_yaml before compiling.")
    return _tool_success(json.dumps(body)), "allowed", f"esphome:{rel}"
