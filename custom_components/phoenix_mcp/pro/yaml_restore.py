"""Restore a YAML configuration file Pro wrote: from its recovery record, or from a version in Changes.

A recovery restore follows the core receipt flow: the first call returns the snapshot digest and
target fingerprint, a second call echoing both is approval-gated, and the executor revalidates both
against the live file. A restore rechecks placement, protected keys and the authoring checks the
YAML tools apply (yaml_files.authoring_checks) but not removal declarations, and never deletes a
file: a snapshot of an absent file is refused. The fingerprint covers the files the snapshot loads
too. An administrator's restore skips the authoring checks.
"""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..capability import effective_cap
from ..catalog_text import diff_summary_fields as _summary
from ..config_recovery import ConfigurationRecoveryError
from ..const import CAP_DENY
from ..data import PhoenixData
from ..edition_types import RecoveryAdapter
from ..helpers import content_hash
from ..tool_common import _CAP_FORBIDDEN_MESSAGE, _gate, _restore_ctx, _tool_error, _tool_success
from ..tools.recovery import _execute_restore_configuration
from .files import _read, apply_file
from .review_reasons import noting_reasons
from .tool_defs import CAP_YAML_WRITE
from .yaml_files import (
    SNAPSHOT_TYPE, _as_written, _execute_set_yaml_config, _masked, _reach, _with_loads, _write_text, authoring_checks,
    placement_refusal, resolve_target, yaml_snapshot,
)
from .yaml_mounts import WriteReach, protected_refusal

_TOOL = "restore_configuration"
_ABSENT = "This snapshot is of a file that did not exist; restoring it would delete configuration, so it is refused."


def _denied(access_key: AccessKeyRecord) -> bool:
    """Whether the key lacks either capability the YAML write tools need."""
    return CAP_DENY in (effective_cap(access_key, CAP_YAML_WRITE), effective_cap(access_key, "cap_yaml_edit"))


def _fingerprint(rel: str, current: str | None, reach: WriteReach) -> str:
    """What the receipt binds: the live file, the keys it lands under and the files the snapshot would load."""
    return content_hash([yaml_snapshot(rel, current), reach.reviewed])


def _valid(snapshot: Any) -> bool:
    return (isinstance(snapshot, dict) and snapshot.get("snapshot_type") == SNAPSHOT_TYPE
            and snapshot.get("schema") == 1 and isinstance(snapshot.get("resource_id"), str)
            and type(snapshot.get("exists")) is bool
            and snapshot["exists"] == isinstance(snapshot.get("content"), str))


async def _target(
    hass: HomeAssistant, snapshot: dict, *, restoring: bool,
) -> tuple[tuple[dict, str, str] | None, str, str, str | None]:
    """(refusal, target, rel, current text) for the file a snapshot names.

    With `restoring`, also refuse an absent side, a file no longer placeable, and content that
    would change a protected key.
    """
    resolved = await resolve_target(hass, snapshot["resource_id"])
    if resolved is None or resolved[1] != snapshot["resource_id"]:
        return (_tool_error("The file is outside the files Phoenix may write."), "invalid_request", _TOOL), "", "", None
    target, rel = resolved
    current, unreadable = await _read(hass, target, _TOOL)
    if unreadable is not None or not restoring:
        return unreadable, target, rel, current
    if not snapshot["exists"]:
        return (_tool_error(_ABSENT), "invalid_request", _TOOL), target, rel, current
    if refusal := await placement_refusal(hass, target, rel, _TOOL):
        return refusal, target, rel, current
    message = await hass.async_add_executor_job(protected_refusal, current, snapshot["content"])
    if message is not None:
        return (_tool_error(message), "invalid_request", _TOOL), target, rel, current
    return None, target, rel, current


async def request_restore(
    args: dict, record: dict, side: str, access_key: AccessKeyRecord, hass: HomeAssistant,
    data: PhoenixData, request_id: str, client_ip: str | None,
) -> tuple[dict, str, str]:
    """Return a receipt, or with the receipt echoed, gate and run the restore."""
    if _denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    snapshot = record.get(side)
    if not _valid(snapshot):
        return _tool_error("The selected file snapshot is incomplete."), "invalid_request", _TOOL
    assert isinstance(snapshot, dict)
    refusal, target, rel, current = await _target(hass, snapshot, restoring=True)
    if refusal is not None:
        return refusal
    gate_cap = CAP_YAML_WRITE
    actions: list[str] = []
    reach = WriteReach()
    if _restore_ctx.get() is None:
        reach = await _reach(hass, target, rel, current, snapshot["content"])
        refusal, gate_cap, actions = await authoring_checks(reach, access_key, hass, data, _TOOL)
        if refusal is not None:
            return refusal
    try:
        digest, fingerprint = content_hash(snapshot), _fingerprint(rel, current, reach)
    except ConfigurationRecoveryError as exc:
        return _tool_error(str(exc)), "invalid_request", _TOOL
    after = snapshot.get("content")

    async def diff(masked: bool = False) -> dict:
        # The agent's confirmation reply is masked; the approval the administrator reviews is not.
        before_shown, after_shown = await hass.async_add_executor_job(
            lambda: (_masked(current), _masked(after)) if masked else (_as_written(current), _with_loads(after, reach)))
        return {"kind": "yaml_diff", **_summary("restore.yaml_file", label=rel),
                "target": {"type": "file", "id": rel, "label": rel},
                "before": before_shown, "after": after_shown}

    if args.get("snapshot_digest") is None and args.get("target_fingerprint") is None:
        return _tool_success(json.dumps({
            "status": "needs_confirmation", "recovery_id": record["id"], "side": side,
            "snapshot_digest": digest, "target_fingerprint": fingerprint, "diff": await diff(masked=True),
        })), "allowed", _TOOL
    if args.get("snapshot_digest") != digest or args.get("target_fingerprint") != fingerprint:
        return _tool_error("The selected file snapshot or the file changed; request a fresh restore receipt."), "invalid_request", _TOOL
    bound = {"recovery_id": record["id"], "side": side, "snapshot_digest": digest, "target_fingerprint": fingerprint}
    blocked = await _gate(gate_cap, access_key, hass, data, tool_name=_TOOL, args=bound,
                          request_id=request_id, client_ip=client_ip,
                          diff=noting_reasons(diff, actions), review=bool(actions))
    if blocked is not None:
        return blocked
    return await _execute_restore_configuration(bound, access_key, hass, data)


async def execute_restore(
    args: dict, record: dict, side: str, snapshot: dict, access_key: AccessKeyRecord,
    hass: HomeAssistant, data: PhoenixData,
) -> tuple[dict, str, str]:
    """Revalidate the snapshot, placement, protected keys, every authoring check and the live files after approval, then write."""
    if _denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", _TOOL
    if not _valid(snapshot) or content_hash(snapshot) != args.get("snapshot_digest"):
        return _tool_error("The selected file snapshot changed after approval."), "invalid_request", _TOOL
    refusal, target, rel, current = await _target(hass, snapshot, restoring=True)
    if refusal is not None:
        return refusal
    administrator = _restore_ctx.get() is not None
    reach = WriteReach() if administrator else await _reach(hass, target, rel, current, snapshot["content"])
    try:
        if _fingerprint(rel, current, reach) != args.get("target_fingerprint"):
            return _tool_error("The file, or one it loads, changed after approval."), "invalid_request", _TOOL
    except ConfigurationRecoveryError as exc:
        return _tool_error(str(exc)), "invalid_request", _TOOL
    if not administrator and (refusal := (await authoring_checks(reach, access_key, hass, data, _TOOL))[0]):
        return refusal
    return await apply_file(hass, data, access_key, target, rel, current, snapshot["content"], _TOOL,
                            source=snapshot, snapshot_type=SNAPSHOT_TYPE, writer=_write_text)


async def observe(hass: HomeAssistant, record: dict, snapshot: dict) -> dict:
    """The live file as a snapshot, for reconciliation; no effects."""
    refusal, _target_path, rel, current = await _target(hass, snapshot, restoring=False)
    if refusal is not None:
        raise ConfigurationRecoveryError("The file cannot be read completely.")
    return yaml_snapshot(rel, current)


async def restore_version(
    resource_id: str, target: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> tuple[dict, str, str]:
    """Re-apply a YAML file version from Changes under the administrator's restore."""
    content = target.get("content")
    if not isinstance(content, str):
        return _tool_error("This version was too large to keep, so it cannot be restored."), "invalid_request", "async_restore_version"
    return await _execute_set_yaml_config({"file": resource_id, "content": content}, access_key, hass, data)


ADAPTER = RecoveryAdapter(caps=(CAP_YAML_WRITE,), request=request_restore, execute=execute_restore, observe=observe)
