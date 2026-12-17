"""set_esphome_yaml and delete_esphome_yaml: change or archive an ESPHome device file.

Both go through the ESPHome Device Builder, which keeps every version in its own history: a
write is devices/update_config with the text Phoenix read as `expected`, so the Builder writes
only while the file still holds it, and a delete is devices/archive, which the operator can undo
with Unarchive. Without the Builder nothing is written. The file jail, every owner's write scope,
expected_hash over the masked view, the binding to the reviewed file, the credential splice and
the write scope of every device the new text names run before any approval and again in the
executor. A write is kept in Changes as esphome_yaml.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
from typing import Any, NamedTuple

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from ..access_key_store import AccessKeyRecord
from ..capability import effective_cap
from ..catalog_text import diff_summary_fields as _summary, review_fields, review_text
from ..const import CAP_DENY, MAX_FILE_BYTES
from ..data import PhoenixData
from ..esphome_builder import BuilderAuthRequired, BuilderCommandError, BuilderError
from ..esphome_constants import ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS
from ..esphome_yaml import DeclaredDevice, declared_device, redact_esphome_text
from ..helpers import content_hash
from ..request_authority import check_request_authority, write_boundary
from ..tool_common import (
    _CAP_FORBIDDEN_MESSAGE, _bind_reviewed, _gate, _read_text_capped, _record_version, _restore_ctx,
    _reviewed_conflict, _tool_error, _tool_refused_before_write, _tool_success, _tool_uncertain, _truncate,
    _version_content_payload,
)
from ..tool_contracts import handler_arguments
from ..tools import esphome as esphome_tools
from ..tools.esphome import _ESPHOME_BUILDER_ABSENT, _ESPHOME_NOT_FOUND, _ESPHOME_PATH_REFUSED
from ..yaml_includes import YamlParseError
from .esphome_draft import esphome_after_in_scope, esphome_judged, esphome_reach_refusal
from .esphome_judge import EsphomeJudged
from .esphome_splice import EsphomeWriteRefused, esphome_shown_file, esphome_splice_text
from .review_reasons import noting_reasons
from .tool_defs import CAP_ESPHOME_WRITE, DELETE_ESPHOME_YAML, SET_ESPHOME_YAML

_LOGGER = logging.getLogger(__name__)

RESOURCE_TYPE = "esphome_yaml"
_ESPHOME_NO_BUILDER = (
    f"{_ESPHOME_BUILDER_ABSENT} Device files are changed only through it, so nothing was written."
)
_ESPHOME_STALE = (
    "The file changed since you last read it (expected_hash no longer matches). Re-read it with "
    "get_esphome_yaml and reapply your change."
)
_ESPHOME_UNPARSED = (
    "The file on disk does not parse, so its credentials cannot be located and nothing can be spliced "
    "back. Fix it in the Device Builder first."
)
_ESPHOME_WITHHELD = "# Phoenix MCP withheld this file: it does not parse, so its credentials cannot be located.\n"
_ESPHOME_WRITE_NOTE = (
    "Saved through the Device Builder, which keeps the previous version in its history. The device keeps "
    "running its current firmware until a build is installed. Check the file with validate_esphome_yaml, "
    "then prove it builds with compile_esphome_firmware."
)
_ESPHOME_ARCHIVE_NOTE = (
    "The file is in the Device Builder's archive and its build files are gone. The device itself was not "
    "touched: it keeps running its current firmware and keeps its Home Assistant entities. The operator "
    "can bring the file back with Unarchive in the Device Builder."
)
# Codes the Builder answers before it writes anything.
_ESPHOME_REFUSED_CODES = frozenset({"precondition_failed", "not_found", "invalid_args"})

Result = tuple[dict, str, str]


class EsphomePrepared(NamedTuple):
    """A device file as read for a write: its text, the hash of its masked view, and what to write.

    `refusal` says why the content cannot be written over this file; it is reported after the
    hash, so a file changed since the agent read it is reported as that. `declared` is what the
    text to write states about its device, None when it states nothing a file can be matched by, and
    `judged` what it reaches past the device file, empty for an administrator's restore.
    """

    before: str
    shown_hash: str
    final: str | None
    masked_before: str
    masked_after: str | None
    refusal: str | None = None
    declared: DeclaredDevice | None = None
    judged: EsphomeJudged = EsphomeJudged()


def esphome_write_denied(access_key: AccessKeyRecord) -> bool:
    """Whether the key lacks either capability the file tools need."""
    return effective_cap(access_key, CAP_ESPHOME_WRITE) == CAP_DENY or effective_cap(
        access_key, "cap_esphome_yaml") == CAP_DENY


def _esphome_refused(message: str, rel: str) -> Result:
    return _tool_refused_before_write(message), "invalid_request", f"esphome:{rel}"


def esphome_read_device_file(
    hass: HomeAssistant, path: str, rel: str, content: str | None, view: Any, restoring: bool,
) -> EsphomePrepared | str:
    """Read the file and splice `content` onto it; a string when the file itself cannot be used. Executor only.

    The hash is get_esphome_yaml's: of the masked text with entities hidden as `view` decides.
    """
    try:
        before = _read_text_capped(path)
    except FileNotFoundError:
        return _ESPHOME_NOT_FOUND
    except (OSError, ValueError):
        return "The file cannot be read completely (too large, not UTF-8 text, or unreadable)."
    secret_values, secret_keys = esphome_tools._read_esphome_secrets(hass)
    packages = esphome_tools._esphome_packages(hass, rel)
    try:
        shown_text, _paths = esphome_tools._esphome_masked_text(hass, before, secret_values, view, rel)
        masked_before = redact_esphome_text(before, secret_values, packages)[0]
        if content is None:
            return EsphomePrepared(before, content_hash(shown_text), None, masked_before, None)
        shown = esphome_shown_file(before, secret_values, packages,
                                   lambda text: esphome_tools._esphome_hide_entities(text, view, hass))
    except (YamlParseError, RecursionError):
        if content is None:
            # A broken file can still be archived; its text is never shown, as nothing in it can be located.
            return EsphomePrepared(before, "", None, _ESPHOME_WITHHELD, None)
        return _ESPHOME_UNPARSED
    shown_hash = content_hash(shown_text)

    def esphome_refused_read(message: str) -> EsphomePrepared:
        return EsphomePrepared(before, shown_hash, None, masked_before, None, message)

    try:
        final = esphome_splice_text(content, shown, secret_values, secret_keys, packages, restoring=restoring)
    except EsphomeWriteRefused as err:
        return esphome_refused_read(str(err))
    if len(final.encode("utf-8")) > MAX_FILE_BYTES:
        return esphome_refused_read(f"The file would exceed the maximum file size of {MAX_FILE_BYTES} bytes.")
    try:
        masked_after = redact_esphome_text(final, secret_values, packages)[0]
        declared = declared_device(final)
        judged = EsphomeJudged() if restoring else esphome_judged(hass, rel, before, final)
    except (YamlParseError, RecursionError):
        return esphome_refused_read("The content does not parse once the masked values are restored.")
    return EsphomePrepared(before, shown_hash, final, masked_before, masked_after, declared=declared, judged=judged)


def esphome_read_back(hass: HomeAssistant, path: str, rel: str, view: Any) -> tuple[str | None, str | None]:
    """The file as it is now and the hash of its masked view, or Nones when unreadable. Executor only."""
    try:
        text = _read_text_capped(path)
    except (OSError, ValueError):
        return None, None
    secret_values, _keys = esphome_tools._read_esphome_secrets(hass)
    try:
        return text, content_hash(esphome_tools._esphome_masked_text(hass, text, secret_values, view, rel)[0])
    except YamlParseError:
        return text, None


def _esphome_content_refusal(args: dict, tool: str) -> Result | None:
    content = args.get("content")
    if not isinstance(content, str):
        return _tool_error("content must be a string."), "invalid_request", tool
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        return _tool_error(f"content exceeds the maximum file size of {MAX_FILE_BYTES} bytes."), "invalid_request", tool
    if not content.strip():
        return _tool_refused_before_write(
            "content is empty. To remove a device file, archive it with delete_esphome_yaml."), "invalid_request", tool
    return None


def _esphome_expected_conflict(args: dict, prepared: EsphomePrepared, rel: str) -> Result | None:
    """Hold the write to get_esphome_yaml's content_hash; only an administrator's restore omits it."""
    expected = args.get("expected_hash")
    if expected is None and "expected_hash" not in args:
        if _restore_ctx.get() is not None:
            return None
        return _esphome_refused("expected_hash is required: pass the content_hash from get_esphome_yaml.", rel)
    if not isinstance(expected, str) or not expected:
        return _tool_error("expected_hash must be the content_hash from get_esphome_yaml."), "invalid_request", f"esphome:{rel}"
    if hmac.compare_digest(prepared.shown_hash, expected):
        return None
    return _esphome_refused(_ESPHOME_STALE, rel)


def _esphome_owner_preview(
    hass: HomeAssistant, rel: str, declared: DeclaredDevice | None = None,
) -> tuple[str | None, list[str]]:
    """The file's sole adopted device name, and every entity of every owner (an admin-only list).

    ``declared`` adds the devices a text to write names, so a change that points the file at another
    device shows that device too.
    """
    entries = esphome_tools._esphome_entries_for_file(hass, rel, declared)
    device = getattr(getattr(getattr(entries[0], "runtime_data", None), "device_info", None), "name", None) \
        if len(entries) == 1 else None
    registry = er.async_get(hass)
    entities = sorted({row.entity_id for entry in entries for row in er.async_entries_for_config_entry(registry, entry.entry_id)})
    return device, entities


def _esphome_set_diff(hass: HomeAssistant, rel: str, prepared: EsphomePrepared) -> dict:
    """The approval diff of a device file write, as written: only the administrator reviews it."""
    device, entities = _esphome_owner_preview(hass, rel, prepared.declared)
    summary = (_summary("esphome_yaml.set.device", file=rel, device=device, count=len(entities))
               if device else _summary("esphome_yaml.set", file=rel))
    return {
        "kind": "yaml_diff", **summary,
        "target": {"type": "file", "id": f"esphome/{rel}", "label": rel},
        "before": _truncate(prepared.before),
        "after": _truncate(prepared.final or ""),
        "preview": {
            "file": rel, "device": device, "entities": entities,
            # The write lands in the file only; the device runs its old firmware until an install.
            "flashes_device": False,
        },
    }


async def _esphome_prepare(
    hass: HomeAssistant, access_key: AccessKeyRecord, args: dict, tool: str, *, content: str | None,
    restoring: bool = False,
) -> tuple[Result | None, str, str, EsphomePrepared | None]:
    """(refusal, path, rel, prepared): the jail, every owner's write scope, the read and the splice.

    With content, every device the text to write names must be in write scope as well, so a file
    cannot be pointed at a device the key cannot write; that refusal reads as a missing file.
    """
    refusal, path, rel = await esphome_tools._esphome_file_precheck(hass, access_key, args, tool, write=True)
    if refusal is not None:
        return refusal, path, rel, None
    view = esphome_tools._esphome_entity_view(access_key, hass)
    prepared = await hass.async_add_executor_job(
        esphome_read_device_file, hass, path, rel, content, view, restoring)
    if isinstance(prepared, str):
        outcome = "not_found" if prepared == _ESPHOME_NOT_FOUND else "invalid_request"
        return (_tool_refused_before_write(prepared), outcome, f"esphome:{rel}"), path, rel, None
    if prepared.final is not None and not await esphome_after_in_scope(
            hass, access_key, rel, prepared.before, prepared.final, prepared.declared):
        return (_tool_error(_ESPHOME_NOT_FOUND), "denied", f"esphome:{rel}"), path, rel, None
    return None, path, rel, prepared


# ---------------------------------------------------------------------------
# set_esphome_yaml
# ---------------------------------------------------------------------------


async def _tool_set_esphome_yaml(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: replace one device file through the Builder, approval-gated by cap_esphome_write."""
    tool = SET_ESPHOME_YAML
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    args, error = handler_arguments(tool, args)
    if error:
        return _tool_error(error), "invalid_request", tool
    if refusal := _esphome_content_refusal(args, tool):
        return refusal
    if esphome_tools._esphome_builder_url(hass) is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", tool
    refusal, _path, rel, prepared = await _esphome_prepare(hass, access_key, args, tool, content=args["content"])
    if refusal is not None:
        return refusal
    assert prepared is not None
    if stale := _esphome_expected_conflict(args, prepared, rel):
        return stale
    if prepared.refusal is not None:
        return _esphome_refused(prepared.refusal, rel)
    refusal, reasons = esphome_reach_refusal(hass, access_key, rel, prepared.judged)
    if refusal is not None:
        return refusal
    args = _bind_reviewed(args, prepared.before)
    blocked = await _gate(
        CAP_ESPHOME_WRITE, access_key, hass, data, tool_name=tool, args=args,
        request_id=request_id, client_ip=client_ip, review=bool(reasons),
        diff=noting_reasons(lambda: _esphome_set_diff(hass, rel, prepared), reasons),
    )
    if blocked is not None:
        return blocked
    return await _execute_set_esphome_yaml(args, access_key, hass, data)


@write_boundary
async def _execute_set_esphome_yaml(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck scope, the reviewed file and the splice, save through the Builder, read back, keep the version.

    Under an administrator's restore, expected_hash and the inline-credential refusals do not apply.
    """
    tool = SET_ESPHOME_YAML
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    restoring = _restore_ctx.get() is not None
    if refusal := _esphome_content_refusal(args, tool):
        return refusal
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", tool
    refusal, path, rel, prepared = await _esphome_prepare(
        hass, access_key, args, tool, content=args["content"], restoring=restoring)
    if refusal is not None:
        return refusal
    assert prepared is not None
    if stale := _reviewed_conflict(args, prepared.before, tool) or _esphome_expected_conflict(args, prepared, rel):
        return stale
    if prepared.refusal is not None or prepared.final is None:
        return _esphome_refused(prepared.refusal or "Nothing to write.", rel)
    refusal, _reasons = esphome_reach_refusal(hass, access_key, rel, prepared.judged)
    if refusal is not None:
        return refusal
    final = prepared.final
    check_request_authority()
    try:
        await esphome_tools.async_builder_command(
            hass, url, "devices/update_config", {"configuration": rel, "content": final, "expected": prepared.before},
            timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS,
        )
    except BuilderCommandError as err:
        # The message of a refused save quotes the file as it is now, so it is never relayed.
        if err.error_code == "precondition_failed":
            return _esphome_refused("The file changed while this write was prepared; nothing was written. Re-read "
                                    "it with get_esphome_yaml and reapply your change.", rel)
        if err.error_code == "not_found":
            return _tool_refused_before_write(_ESPHOME_NOT_FOUND), "not_found", f"esphome:{rel}"
        if err.error_code in _ESPHOME_REFUSED_CODES:
            return _esphome_refused(f"The ESPHome Device Builder refused the file ({err.error_code}); nothing was written.", rel)
        return await _esphome_write_uncertain(hass, path, rel, final, err.error_code)
    except BuilderAuthRequired as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}")
    except BuilderError:
        return await _esphome_write_uncertain(hass, path, rel, final, None)
    view = esphome_tools._esphome_entity_view(access_key, hass)
    observed, new_hash = await hass.async_add_executor_job(esphome_read_back, hass, path, rel, view)
    await _record_version(
        data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel, action="edit",
        before=_version_content_payload(prepared.before, path=rel),
        after=_version_content_payload(final, path=rel), alias=rel,
    )
    return _tool_success(json.dumps({
        "file": rel, "bytes_written": len(final.encode("utf-8")),
        # Compared ignoring trailing newlines, as the Builder compares a file it guards.
        "verified": observed is not None and observed.rstrip("\n") == final.rstrip("\n"),
        "content_hash": new_hash, "note": _ESPHOME_WRITE_NOTE,
    })), "allowed", f"esphome:{rel}"


async def _esphome_write_uncertain(hass: HomeAssistant, path: str, rel: str, final: str, code: str | None) -> Result:
    """A save whose outcome the Builder did not report: say what the file holds, never retry."""
    observed = await hass.async_add_executor_job(esphome_read_back_text, path)
    landed = observed is not None and observed.rstrip("\n") == final.rstrip("\n")
    reason = f"answered {code}" if code else "did not answer"
    _LOGGER.warning("ESPHome Device Builder %s while saving %s", reason, rel)
    return _tool_uncertain({
        "status": "unknown", "retry_safe": False, "file_matches_write": landed,
        "message": (f"The ESPHome Device Builder {reason} while saving the file, so whether it was saved and "
                    "recorded in its history is unknown. Re-read it with get_esphome_yaml before anything else; "
                    "do not retry blindly."),
    }), "invalid_request", f"esphome:{rel}"


def esphome_read_back_text(path: str) -> str | None:
    """The file's text now, or None when it cannot be read. Executor only."""
    try:
        return _read_text_capped(path)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# delete_esphome_yaml
# ---------------------------------------------------------------------------


def _esphome_archive_diff(hass: HomeAssistant, rel: str, prepared: EsphomePrepared) -> dict:
    """The approval diff of an archive: the file as written and every entity its device provides."""
    device, entities = _esphome_owner_preview(hass, rel)
    summary = (_summary("esphome_yaml.archive.device", file=rel, device=device, count=len(entities))
               if device else _summary("esphome_yaml.archive", file=rel))
    return {
        "kind": "yaml_diff", **summary,
        "target": {"type": "file", "id": f"esphome/{rel}", "label": rel},
        "before": _truncate(prepared.before), "after": None,
        "preview": {
            "file": rel, "device": device, "entities": entities,
            "device_still_running": bool(entities),
            **review_fields(warning=review_text("esphome.archive")),
        },
    }


async def _tool_delete_esphome_yaml(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: archive one device file through the Builder, approval-gated by cap_esphome_write."""
    tool = DELETE_ESPHOME_YAML
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    args, error = handler_arguments(tool, args)
    if error:
        return _tool_error(error), "invalid_request", tool
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", tool
    refusal, _path, rel, prepared = await _esphome_prepare(hass, access_key, args, tool, content=None)
    if refusal is not None:
        return refusal
    assert prepared is not None
    if inflight := await esphome_tools._esphome_inflight_refusal(hass, url, rel, f"esphome:{rel}"):
        return inflight
    args = _bind_reviewed(args, prepared.before)
    blocked = await _gate(
        CAP_ESPHOME_WRITE, access_key, hass, data, tool_name=tool, args=args,
        request_id=request_id, client_ip=client_ip, diff=lambda: _esphome_archive_diff(hass, rel, prepared),
    )
    if blocked is not None:
        return blocked
    return await _execute_delete_esphome_yaml(args, access_key, hass, data)


@write_boundary
async def _execute_delete_esphome_yaml(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck scope, the reviewed file and running jobs, archive through the Builder, keep the version.

    devices/archive takes no expected text, so the file is compared once more just before it is sent.
    """
    tool = DELETE_ESPHOME_YAML
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_ESPHOME_NO_BUILDER), "invalid_request", tool
    refusal, path, rel, prepared = await _esphome_prepare(hass, access_key, args, tool, content=None)
    if refusal is not None:
        return refusal
    assert prepared is not None
    if stale := _reviewed_conflict(args, prepared.before, tool):
        return stale
    if inflight := await esphome_tools._esphome_inflight_refusal(hass, url, rel, f"esphome:{rel}"):
        return inflight
    check_request_authority()
    if await hass.async_add_executor_job(esphome_read_back_text, path) != prepared.before:
        return _esphome_refused("The file changed while this archive was prepared; nothing was archived.", rel)
    try:
        await esphome_tools.async_builder_command(
            hass, url, "devices/archive", {"configuration": rel}, timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
    except BuilderCommandError as err:
        if err.error_code == "not_found":
            return _tool_refused_before_write(_ESPHOME_NOT_FOUND), "not_found", f"esphome:{rel}"
        if err.error_code in _ESPHOME_REFUSED_CODES:
            message = f"The ESPHome Device Builder refused to archive the file ({err.error_code}); nothing was archived."
            # Only an argument refusal is relayed, such as a device below devices/: a precondition one carries a diff.
            if err.details and err.error_code == "invalid_args":
                values = await hass.async_add_executor_job(esphome_tools._esphome_scrub_values, hass, path)
                view = esphome_tools._esphome_entity_view(access_key, hass)
                details = await hass.async_add_executor_job(
                    esphome_tools._esphome_builder_text, err.details, values, view, hass)
                message += f" Details: {details[:512]}"
            return _esphome_refused(message, rel)
        return await _esphome_archive_uncertain(hass, path, rel, err.error_code)
    except BuilderAuthRequired as err:
        return esphome_tools._builder_refusal(err, f"esphome:{rel}")
    except BuilderError:
        return await _esphome_archive_uncertain(hass, path, rel, None)
    gone = not await hass.async_add_executor_job(os.path.lexists, path)
    await _record_version(
        data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel, action="delete",
        before=_version_content_payload(prepared.before, path=rel), after=None, alias=rel,
    )
    return _tool_success(json.dumps({
        "file": rel, "archived": True, "verified": gone, "note": _ESPHOME_ARCHIVE_NOTE,
    })), "allowed", f"esphome:{rel}"


async def _esphome_archive_uncertain(hass: HomeAssistant, path: str, rel: str, code: str | None) -> Result:
    """An archive whose outcome the Builder did not report: say whether the file is still there."""
    present = await hass.async_add_executor_job(os.path.lexists, path)
    reason = f"answered {code}" if code else "did not answer"
    _LOGGER.warning("ESPHome Device Builder %s while archiving %s", reason, rel)
    return _tool_uncertain({
        "status": "unknown", "retry_safe": False, "file_still_present": present,
        "message": (f"The ESPHome Device Builder {reason} while archiving the file, so the outcome is unknown. "
                    "Check the file list with get_esphome_yaml; do not retry blindly."),
    }), "invalid_request", f"esphome:{rel}"


# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------


async def restore_esphome_version(
    resource_id: str, target: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Re-apply a device file version from Changes, through the set path, under the administrator's restore.

    The Builder saves only over a file that exists, so an archived file is unarchived first, in the Builder.
    """
    content = target.get("content")
    if not isinstance(content, str):
        return _tool_error("This version was too large to keep, so it cannot be restored."), "invalid_request", "async_restore_version"
    located = await hass.async_add_executor_job(esphome_tools._locate_esphome_file, hass, resource_id)
    if located is None or located[1] != resource_id:
        return _tool_error(_ESPHOME_PATH_REFUSED), "invalid_request", "async_restore_version"
    if not located[2]:
        return _tool_error(
            "The device file is not in the ESPHome folder. If it was archived, bring it back with Unarchive in the "
            "Device Builder, then restore this version."), "invalid_request", "async_restore_version"
    return await _execute_set_esphome_yaml({"file": resource_id, "content": content}, access_key, hass, data)
