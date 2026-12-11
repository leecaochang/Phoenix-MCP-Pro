"""Restore a file Pro wrote: from its configuration recovery record, or from a version in Changes.

A recovery restore follows the core receipt flow: the first call returns the snapshot digest and
target fingerprint, a second call echoing both is approval-gated, and the executor revalidates both
against the live file before writing.
"""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..capability import effective_cap
from ..catalog_text import diff_summary_fields as _summary
from ..config_recovery import ConfigurationRecoveryError, restore_deletes
from ..const import CAP_DENY
from ..data import PhoenixData
from ..edition_types import RecoveryAdapter
from ..helpers import content_hash
from ..tool_common import _CAP_FORBIDDEN_MESSAGE, _gate, _tool_error, _tool_success
from ..tools.recovery import _execute_restore_configuration
from .files import SNAPSHOT_TYPE, _execute_write_file, _read, _resolve, apply_file, file_snapshot
from .tool_defs import CAP_FILE_WRITE

_TOOL = "restore_configuration"


def _valid(snapshot: Any) -> bool:
    return (isinstance(snapshot, dict) and snapshot.get("snapshot_type") == SNAPSHOT_TYPE
            and snapshot.get("schema") == 1 and isinstance(snapshot.get("resource_id"), str)
            and type(snapshot.get("exists")) is bool
            and snapshot["exists"] == isinstance(snapshot.get("content"), str))


async def _target(hass: HomeAssistant, snapshot: dict) -> tuple[tuple[dict, str, str] | None, str, str, str | None]:
    """(refusal, target, rel, current text) for the file a snapshot names."""
    resolved = await _resolve(hass, snapshot["resource_id"])
    if resolved is None or resolved[1] != snapshot["resource_id"]:
        return (_tool_error("The file is outside the folders Phoenix may write."), "invalid_request", _TOOL), "", "", None
    target, rel = resolved
    current, unreadable = await _read(hass, target, _TOOL)
    return unreadable, target, rel, current


async def request_restore(
    args: dict, record: dict, side: str, access_key: AccessKeyRecord, hass: HomeAssistant,
    data: PhoenixData, request_id: str, client_ip: str | None,
) -> tuple[dict, str, str]:
    """Return a receipt, or with the receipt echoed, gate and run the restore."""
    if effective_cap(access_key, CAP_FILE_WRITE) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    snapshot = record.get(side)
    if not _valid(snapshot):
        return _tool_error("The selected file snapshot is incomplete."), "invalid_request", _TOOL
    assert isinstance(snapshot, dict)
    refusal, _target_path, rel, current = await _target(hass, snapshot)
    if refusal is not None:
        return refusal
    try:
        live = file_snapshot(rel, current)
        digest, fingerprint = content_hash(snapshot), content_hash(live)
    except ConfigurationRecoveryError as exc:
        return _tool_error(str(exc)), "invalid_request", _TOOL

    def diff() -> dict:
        return {"kind": "yaml_diff",
                **_summary("restore.file.delete" if restore_deletes(snapshot, live) else "restore.file", label=rel),
                "target": {"type": "file", "id": rel, "label": rel},
                "before": current, "after": snapshot.get("content")}

    if args.get("snapshot_digest") is None and args.get("target_fingerprint") is None:
        return _tool_success(json.dumps({
            "status": "needs_confirmation", "recovery_id": record["id"], "side": side,
            "snapshot_digest": digest, "target_fingerprint": fingerprint, "diff": diff(),
        })), "allowed", _TOOL
    if args.get("snapshot_digest") != digest or args.get("target_fingerprint") != fingerprint:
        return _tool_error("The selected file snapshot or the file changed; request a fresh restore receipt."), "invalid_request", _TOOL
    bound = {"recovery_id": record["id"], "side": side, "snapshot_digest": digest, "target_fingerprint": fingerprint}
    blocked = await _gate(CAP_FILE_WRITE, access_key, hass, data, tool_name=_TOOL, args=bound,
                          request_id=request_id, client_ip=client_ip, diff=diff)
    if blocked is not None:
        return blocked
    return await _execute_restore_configuration(bound, access_key, hass, data)


async def execute_restore(
    args: dict, record: dict, side: str, snapshot: dict, access_key: AccessKeyRecord,
    hass: HomeAssistant, data: PhoenixData,
) -> tuple[dict, str, str]:
    """Revalidate the snapshot and the live file after approval, then write or delete it."""
    if effective_cap(access_key, CAP_FILE_WRITE) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    if not _valid(snapshot) or content_hash(snapshot) != args.get("snapshot_digest"):
        return _tool_error("The selected file snapshot changed after approval."), "invalid_request", _TOOL
    refusal, target, rel, current = await _target(hass, snapshot)
    if refusal is not None:
        return refusal
    try:
        if content_hash(file_snapshot(rel, current)) != args.get("target_fingerprint"):
            return _tool_error("The file changed after approval."), "invalid_request", _TOOL
    except ConfigurationRecoveryError as exc:
        return _tool_error(str(exc)), "invalid_request", _TOOL
    return await apply_file(hass, data, access_key, target, rel, current, snapshot.get("content"), _TOOL,
                            source=snapshot)


async def observe(hass: HomeAssistant, record: dict, snapshot: dict) -> dict:
    """The live file as a snapshot, for reconciliation; no effects."""
    refusal, _target_path, rel, current = await _target(hass, snapshot)
    if refusal is not None:
        raise ConfigurationRecoveryError("The file cannot be read completely.")
    return file_snapshot(rel, current)


async def restore_version(
    resource_id: str, target: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> tuple[dict, str, str]:
    """Re-apply a file version from Changes under the administrator's restore."""
    content = target.get("content")
    if not isinstance(content, str):
        return _tool_error("This version was too large to keep, so it cannot be restored."), "invalid_request", "async_restore_version"
    return await _execute_write_file({"path": resource_id, "content": content}, access_key, hass, data)


ADAPTER = RecoveryAdapter(caps=(CAP_FILE_WRITE,), request=request_restore, execute=execute_restore, observe=observe)
