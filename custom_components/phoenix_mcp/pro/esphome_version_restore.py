"""restore_esphome_version: put a device file back to a version from the Device Builder's history.

The version is one get_esphome_history lists for the file. The review shows the current file
against that version, both masked whole by Phoenix (the version is read with get_version, never
as the Builder's raw diff). version_history/restore takes no expected text, so the file is
compared once more just before it is sent, and read back after. Restoring a file that no longer
exists creates it, so it follows the creation rule: the key must reach every ESPHome device. A
restore is kept in Changes as esphome_yaml.
"""

from __future__ import annotations

import json
import os
from typing import Any, NamedTuple

from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..catalog_text import diff_summary_fields as _summary
from ..const import MAX_FILE_BYTES
from ..data import PhoenixData
from ..esphome_builder import BuilderAuthRequired, BuilderCommandError, BuilderError
from ..esphome_constants import ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS
from ..esphome_yaml import DeclaredDevice, declared_device, redact_esphome_text
from ..request_authority import check_request_authority, write_boundary
from ..tool_common import (
    _CAP_FORBIDDEN_MESSAGE, _bind_reviewed, _gate, _record_version, _reviewed_conflict, _tool_error,
    _tool_refused_before_write, _tool_success, _truncate, _version_content_payload,
)
from ..tool_contracts import handler_arguments
from ..tools import esphome as esphome_tools
from ..tools.esphome import _ESPHOME_BUILDER_UNREACHABLE, _ESPHOME_NOT_FOUND, _ESPHOME_PATH_REFUSED, _ESPHOME_SHA_RE
from ..yaml_includes import YamlParseError
from .esphome_draft import (
    esphome_after_in_scope, esphome_builder_refused, esphome_effect_uncertain, esphome_judged, esphome_reach_refusal,
    esphome_read_now, esphome_same_text, esphome_secret_state,
)
from .esphome_judge import EsphomeJudged
from .esphome_write import (
    _ESPHOME_NO_BUILDER, _ESPHOME_REFUSED_CODES, _ESPHOME_WITHHELD, _ESPHOME_WRITE_NOTE, RESOURCE_TYPE,
    _esphome_owner_preview, _esphome_refused, esphome_read_back, esphome_write_denied,
)
from .review_reasons import noting_reasons
from .tool_defs import CAP_ESPHOME_WRITE, RESTORE_ESPHOME_VERSION

_TOOL = RESTORE_ESPHOME_VERSION

Result = tuple[dict, str, str]


class EsphomeRestorePlan(NamedTuple):
    """A reviewed restore: the file, the full commit id, the text now (None if absent), the version's,
    the device the version names (``declared``), which its approval card shows, and why a person reviews
    the restore whatever the capability allows (``reasons``)."""

    path: str
    rel: str
    sha: str
    current: str | None
    target: str
    masked_current: str | None
    masked_target: str
    declared: DeclaredDevice | None = None
    reasons: tuple[str, ...] = ()


def esphome_restore_masks(
    hass: HomeAssistant, rel: str, current: str | None, target: str,
) -> tuple[str | None, str, DeclaredDevice | None, EsphomeJudged] | str:
    """(masked current, masked version, the device it declares, what it newly reaches), or a refusal. Executor only.

    The version is masked whole: it can hold a credential since rotated out of every current file.
    A current file that does not parse is withheld rather than shown.
    """
    if len(target.encode("utf-8")) > MAX_FILE_BYTES:
        return f"That version exceeds the maximum file size of {MAX_FILE_BYTES} bytes."
    secret_values, _keys = esphome_secret_state(hass)
    packages = esphome_tools._esphome_packages(hass, rel)
    try:
        masked_target = redact_esphome_text(target, secret_values, packages)[0]
        declared = declared_device(target)
        judged = esphome_judged(hass, rel, current, target)
    except (YamlParseError, RecursionError):
        return "That version does not parse, so its credentials cannot be masked; it is not restored."
    if current is None:
        return None, masked_target, declared, judged
    try:
        masked_current = redact_esphome_text(current, secret_values, packages)[0]
    except (YamlParseError, RecursionError):
        masked_current = _ESPHOME_WITHHELD
    return masked_current, masked_target, declared, judged


async def esphome_restore_preview(
    hass: HomeAssistant, access_key: AccessKeyRecord, url: str, args: dict,
) -> Result | EsphomeRestorePlan:
    """The jail, every owner's write scope (every device for an absent file), the listed version and its masks.

    Shared by the tool and the executor, so a change during an approval is caught when it runs.
    """
    located = await hass.async_add_executor_job(esphome_tools._locate_esphome_file, hass, args.get("file"))
    if located is None:
        return _tool_error(_ESPHOME_PATH_REFUSED), "invalid_request", _TOOL
    path, rel, exists = located
    resource = f"esphome:{rel}"
    # Out of scope and absent read the same, so the refusal says nothing about the file.
    if exists:
        refusal, path, rel = await esphome_tools._esphome_file_precheck(hass, access_key, args, _TOOL, write=True)
        if refusal is not None:
            return refusal
    # A deleted file's content is not read yet, so core's rule for an unread file applies.
    elif not esphome_tools._esphome_file_in_scope(hass, access_key, rel, write=True):
        esphome_tools._report_refused_file(hass, access_key, rel, None)
        return _tool_error(_ESPHOME_NOT_FOUND), "denied", resource
    versions = await esphome_tools._esphome_versions(hass, url, rel)
    if versions is None:
        return _tool_error(_ESPHOME_BUILDER_UNREACHABLE), "invalid_request", resource
    if not versions and not exists:
        return _tool_error(_ESPHOME_NOT_FOUND), "not_found", resource
    wanted = args["sha"].lower()
    listed = sorted({commit["sha"] for commit in versions if isinstance(commit.get("sha"), str)
                     and _ESPHOME_SHA_RE.fullmatch(commit["sha"]) and commit["sha"].startswith(wanted)})
    if len(listed) != 1:
        return _tool_refused_before_write(
            "sha must name one version get_esphome_history lists for this file." if not listed else
            "That sha matches more than one version; pass more of it."), "invalid_request", resource
    sha = listed[0]
    try:
        target = await esphome_tools._esphome_version_text(hass, url, rel, sha)
    except BuilderError as err:
        return esphome_tools._builder_refusal(err, resource)
    if target is None:
        return _tool_refused_before_write("The file does not exist at that version, which may be the one that "
                                          "deleted it; restore the version before it."), "invalid_request", resource
    current = await hass.async_add_executor_job(esphome_read_now, path) if exists else None
    if exists and current is None:
        return _tool_refused_before_write("The file cannot be read completely (too large, not UTF-8 text, or "
                                          "unreadable)."), "invalid_request", resource
    masks = await hass.async_add_executor_job(esphome_restore_masks, hass, rel, current, target)
    if isinstance(masks, str):
        return _esphome_refused(masks, rel)
    masked_current, masked_target, declared, judged = masks
    if current is not None and esphome_same_text(current, target):
        return _esphome_refused("The file already holds that version; nothing to restore.", rel)
    # The version may name another device than the file does now: every owner it names needs scope too.
    if not await esphome_after_in_scope(hass, access_key, rel, current, target, declared):
        return _tool_error(_ESPHOME_NOT_FOUND), "denied", resource
    refusal, reasons = esphome_reach_refusal(hass, access_key, rel, judged)
    if refusal is not None:
        return refusal
    return EsphomeRestorePlan(path, rel, sha, current, target, masked_current, masked_target, declared, tuple(reasons))


def _esphome_restore_diff(hass: HomeAssistant, plan: EsphomeRestorePlan) -> dict:
    """The approval diff of a restore: the current file against the version, as written for the administrator."""
    rel, version = plan.rel, plan.sha[:7]
    device, entities = _esphome_owner_preview(hass, rel, plan.declared)
    summary = (_summary("esphome_version.restore.device", file=rel, version=version, device=device,
                        count=len(entities))
               if device else _summary("esphome_version.restore", file=rel, version=version))
    return {
        "kind": "yaml_diff", **summary,
        "target": {"type": "file", "id": f"esphome/{rel}", "label": rel},
        "before": _truncate(plan.current) if plan.current is not None else None,
        "after": _truncate(plan.target),
        "preview": {
            "file": rel, "version": plan.sha, "recreates_file": plan.current is None,
            "device": device, "entities": entities,
            # The write lands in the file only; the device runs its old firmware until an install.
            "flashes_device": False,
        },
    }


async def _tool_restore_esphome_version(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: restore a device file to a listed version, approval-gated by cap_esphome_write."""
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    args, error = handler_arguments(_TOOL, args)
    if error:
        return _tool_error(error), "invalid_request", _TOOL
    if not isinstance(args.get("sha"), str) or not _ESPHOME_SHA_RE.fullmatch(args["sha"].lower()):
        return _tool_error("sha must be a commit id from get_esphome_history."), "invalid_request", _TOOL
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", _TOOL
    plan = await esphome_restore_preview(hass, access_key, url, args)
    if not isinstance(plan, EsphomeRestorePlan):
        return plan
    args = _bind_reviewed(args, [plan.current, plan.target])
    blocked = await _gate(
        CAP_ESPHOME_WRITE, access_key, hass, data, tool_name=_TOOL, args=args, request_id=request_id,
        client_ip=client_ip, review=bool(plan.reasons),
        diff=noting_reasons(lambda: _esphome_restore_diff(hass, plan), list(plan.reasons)),
    )
    if blocked is not None:
        return blocked
    return await _execute_restore_esphome_version(args, access_key, hass, data)


@write_boundary
async def _execute_restore_esphome_version(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck scope, the listed version and the reviewed texts, compare the file, restore, read back, keep it."""
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    if not isinstance(args.get("sha"), str) or not _ESPHOME_SHA_RE.fullmatch(args["sha"].lower()):
        return _tool_error("sha must be a commit id from get_esphome_history."), "invalid_request", _TOOL
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", _TOOL
    plan = await esphome_restore_preview(hass, access_key, url, args)
    if not isinstance(plan, EsphomeRestorePlan):
        return plan
    path, rel = plan.path, plan.rel
    if stale := _reviewed_conflict(args, [plan.current, plan.target], _TOOL):
        return stale
    check_request_authority()
    # version_history/restore takes no expected text: the file is compared here, just before it is
    # sent. A write landing between this read and the Builder's own is overwritten; the Builder
    # commits pending outside edits before it restores, so that write stays in its history.
    now = await hass.async_add_executor_job(esphome_read_now, path)
    present = await hass.async_add_executor_job(os.path.lexists, path)
    if now != plan.current or (plan.current is None and present):
        return _esphome_refused("The file changed while this restore was prepared; nothing was restored.", rel)
    try:
        # The sha always goes along: without it the Builder restores its latest version instead.
        await esphome_tools.async_builder_command(
            hass, url, "version_history/restore", {"configuration": rel, "sha": plan.sha},
            timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
    except BuilderCommandError as err:
        # Its reply and refusals can quote the file, so neither is relayed.
        if err.error_code in _ESPHOME_REFUSED_CODES:
            return esphome_builder_refused(rel, err.error_code, "the restore")
        return await esphome_effect_uncertain(hass, path, rel, plan.target, err.error_code, "restoring")
    except BuilderAuthRequired as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}")
    except BuilderError:
        return await esphome_effect_uncertain(hass, path, rel, plan.target, None, "restoring")
    view = esphome_tools._esphome_entity_view(access_key, hass)
    observed, new_hash = await hass.async_add_executor_job(esphome_read_back, hass, path, rel, view)
    await _record_version(
        data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel,
        action="create" if plan.current is None else "edit",
        before=_version_content_payload(plan.current, path=rel),
        after=_version_content_payload(plan.target, path=rel), alias=rel,
    )
    body: dict[str, Any] = {
        "file": rel, "restored_from": plan.sha, "recreated": plan.current is None,
        "verified": esphome_same_text(observed, plan.target), "content_hash": new_hash, "note": _ESPHOME_WRITE_NOTE,
    }
    return _tool_success(json.dumps(body)), "allowed", f"esphome:{rel}"
