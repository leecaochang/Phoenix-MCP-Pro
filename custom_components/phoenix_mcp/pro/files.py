"""write_file: create or replace a text file under www/, themes/ or custom_templates/.

Every write runs as a configuration recovery transaction: the previous content is snapshotted,
the file is written atomically and read back, and the version is kept in Changes. A file whose
before or after text holds a credential is refused before any approval, because its recovery
snapshot would have to store that credential. A YAML file, or any file configuration.yaml loads,
may not gain a tag such as !secret that Home Assistant's loader resolves from the host: a theme
would hand the value to every signed-in user. A file configuration.yaml loads anywhere but as a
theme belongs to the YAML tools, which judge what it configures.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
import json
import logging
import os
import stat

import yaml
from homeassistant.core import HomeAssistant
from homeassistant.util.file import write_utf8_file_atomic

from ..access_key_store import AccessKeyRecord
from ..capability import effective_cap
from ..catalog_text import diff_summary_fields as _summary
from ..config_recovery import ConfigurationRecoveryError, safe_snapshot
from ..const import CAP_DENY, FILESYSTEM_ALLOWED_DIRS, MAX_FILE_BYTES
from ..data import PhoenixData
from ..helpers import content_hash
from ..redaction import redact_secrets_in_text
from ..request_authority import AuthorityChangedError, check_request_authority, write_boundary
from ..tool_common import (
    _CAP_FORBIDDEN_MESSAGE, _bind_reviewed, _cas_conflict, _check_authority_before_dispatch, _gate,
    _read_text_capped, _record_version, _recovery_failure, _restore_ctx, _reviewed_conflict, _tool_error,
    _tool_refused_before_write, _tool_success, _tool_uncertain, _truncate, _version_content_payload,
)
from ..tool_contracts import handler_arguments
from ..tools.authoring import authoring_file_locks
from ..tools.config_files import _resolve_fs_path
from ..yaml_includes import FILE_WRITE_ERRORS, YAML_READ_ERRORS, PhoenixLenientLoader
from .tool_defs import CAP_FILE_WRITE, WRITE_FILE
from .yaml_mounts import loaded_outside_themes, scan_mount_points

_LOGGER = logging.getLogger(__name__)

SNAPSHOT_TYPE = "authored_file"
RESOURCE_TYPE = "file"
_OUTSIDE = f"Files can only be written under {', '.join(d + '/' for d in FILESYSTEM_ALLOWED_DIRS)}."
_NOT_OVERRIDABLE = " Approval cannot override this check; nothing was dispatched."


class _Unreadable(Exception):
    """The current file exists but cannot be read whole, so it cannot be snapshotted."""


def _read_current(target: str) -> str | None:
    """The file's text, or None when there is no file; raises _Unreadable otherwise."""
    if not os.path.isfile(target):
        if os.path.lexists(target):
            raise _Unreadable
        return None
    try:
        return _read_text_capped(target)
    except (OSError, ValueError) as exc:  # too large, not UTF-8, or unreadable
        raise _Unreadable from exc


@contextlib.contextmanager
def keeping_permissions(target: str) -> Iterator[bool]:
    """Around one atomic write of a file: give it back the permissions it had, as secrets.yaml can be its owner's alone.

    Yields whether to write privately, so the new file is never readable to more accounts than the old one.
    It writes nothing itself: each writer stays a write site of its own.
    """
    try:
        mode = stat.S_IMODE(os.stat(target).st_mode)
    except OSError:
        mode = None  # a new file gets Home Assistant's own permissions
    yield mode is not None
    if mode is not None:
        with contextlib.suppress(OSError):  # a share that keeps no permissions
            os.chmod(target, mode)


def _write_text(target: str, content: str) -> None:
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with keeping_permissions(target) as private:
        write_utf8_file_atomic(target, content, private=private)


def _remove_file(target: str) -> None:
    os.remove(target)


class CredentialInFile(ConfigurationRecoveryError):
    """A file Phoenix may not keep a recovery copy of, because one of its lines holds a credential."""

    def __init__(self, message: str, rel: str, line: int | None) -> None:
        super().__init__(message)
        self.rel = rel
        self.line = line


def file_snapshot(rel: str, content: str | None, snapshot_type: str = SNAPSHOT_TYPE) -> dict:
    """The recovery snapshot of one file; refuses text holding a credential, naming its line."""
    if content is not None and redact_secrets_in_text(content, reader=False) != content:
        line = next((number for number, text in enumerate(content.splitlines(), 1)
                     if redact_secrets_in_text(text, reader=False) != text), None)
        where = f" on line {line}" if line else ""
        raise CredentialInFile(
            f"The file {rel} holds credential-shaped text{where}, so its recovery snapshot cannot be "
            "kept safely. Move the value to secrets.yaml first.", rel, line)
    return safe_snapshot({
        "snapshot_type": snapshot_type, "schema": 1, "resource_id": rel,
        "exists": content is not None, "content": content,
    }) or {}


async def _resolve(hass: HomeAssistant, path: object) -> tuple[str, str] | None:
    """(absolute target, path relative to the configuration directory), or None outside the jail."""
    if not isinstance(path, str):
        return None
    path = path.strip()
    target = await hass.async_add_executor_job(_resolve_fs_path, hass, path)
    if target is None:
        return None
    # The file that is written names its approval, version and recovery record, never another spelling of it.
    inside = os.path.relpath(target, await hass.async_add_executor_job(os.path.realpath, hass.config.config_dir))
    rel = (os.path.normpath(path) if inside.startswith("..") else inside).replace(os.sep, "/")
    if rel.startswith(("/", "../")) or rel.split("/", 1)[0] not in FILESYSTEM_ALLOWED_DIRS:
        return None
    return target, rel


async def _read(hass: HomeAssistant, target: str, tool: str) -> tuple[str | None, tuple[dict, str, str] | None]:
    try:
        return await hass.async_add_executor_job(_read_current, target), None
    except _Unreadable:
        return None, (_tool_refused_before_write(
            "The existing file cannot be read completely (too large, not UTF-8 text, or unreadable), "
            "so it cannot be snapshotted for recovery." + _NOT_OVERRIDABLE), "invalid_request", tool)


async def _precheck(
    args: dict, hass: HomeAssistant,
) -> tuple[tuple[dict, str, str] | None, str, str]:
    """Refuse a malformed call or a path outside the jail; returns (refusal, target, rel)."""
    content = args.get("content")
    if not isinstance(content, str):
        return (_tool_error("content must be a string."), "invalid_request", WRITE_FILE), "", ""
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        return (_tool_error(f"content exceeds the maximum file size of {MAX_FILE_BYTES} bytes."),
                "invalid_request", WRITE_FILE), "", ""
    resolved = await _resolve(hass, args.get("path"))
    if resolved is None:
        return (_tool_error(_OUTSIDE), "denied", WRITE_FILE), "", ""
    target, rel = resolved
    if await hass.async_add_executor_job(os.path.isdir, target):
        return (_tool_error("That path is a folder."), "invalid_request", WRITE_FILE), "", ""
    return None, target, rel


def _expected_conflict(args: dict, current: str | None) -> tuple[dict, str, str] | None:
    """An empty expected_hash creates only; a hash must match the current file. A restore sends none."""
    if "expected_hash" not in args:
        return None
    expected = args.get("expected_hash")
    if not isinstance(expected, str):
        return _tool_error("expected_hash must be a string."), "invalid_request", WRITE_FILE
    if expected == "":
        if current is None:
            return None
        return _tool_refused_before_write(
            "The file already exists. Read it with read_file and pass its content_hash as expected_hash."
        ), "invalid_request", WRITE_FILE
    if current is None:
        return _tool_refused_before_write(
            "The file does not exist. Pass an empty expected_hash to create it."), "invalid_request", WRITE_FILE
    return _cas_conflict(expected, current, WRITE_FILE)


def _host_tags(text: str | None) -> set[str] | None:
    """Every explicit tag outside YAML's safe schema in text, such as !secret; None when it does not parse."""
    if text is None:
        return set()
    try:
        root = yaml.compose(text, Loader=PhoenixLenientLoader)
    except YAML_READ_ERRORS:
        return None
    found: set[str] = set()
    seen: set[int] = set()
    stack = [root] if root is not None else []
    while stack:
        node = stack.pop()
        if id(node) in seen:  # an alias is the anchored node itself
            continue
        seen.add(id(node))
        if node.tag not in yaml.SafeLoader.yaml_constructors:
            found.add(f"{node.tag} {node.value}" if isinstance(node, yaml.ScalarNode) else node.tag)
        if isinstance(node, yaml.MappingNode):
            stack.extend(child for pair in node.value for child in pair)
        elif isinstance(node, yaml.SequenceNode):
            stack.extend(node.value)
    return found


def _host_tag_refusal(config_dir: str, target: str, rel: str, before: str | None, content: str) -> str | None:
    """Why a YAML file, or one configuration.yaml loads, may not take this content, or None.

    Home Assistant's loader resolves !secret, !env_var and !include from the host, and a theme
    goes to every signed-in user, so a write may not add such a tag; ones already in the file stay.
    A file loaded as anything but a theme is refused: the YAML tools review what it configures.
    """
    if loaded := loaded_outside_themes(config_dir, target):
        return (f"Refused: configuration.yaml loads {rel} under {', '.join(loaded)}, so it is configuration and not a "
                f"plain file. Change it with set_yaml_config or patch_yaml_config.{_NOT_OVERRIDABLE}")
    if not rel.endswith((".yaml", ".yml")) and not scan_mount_points(config_dir, target).keys:
        return None
    added = _host_tags(content)
    if added is None:
        return (f"Refused: {rel} is read as YAML by Home Assistant and this content does not parse, so Phoenix MCP "
                f"cannot check it for tags that read the host.{_NOT_OVERRIDABLE}")
    if not (new := added - (_host_tags(before) or set())):
        return None
    tags = ", ".join(sorted({tag.split(" ", 1)[0] for tag in new}))
    return (f"Refused: this content adds the YAML tag {tags} to {rel}. Home Assistant resolves such tags from "
            "secrets.yaml, the environment or other files when it loads the file, and a theme is sent to every "
            f"signed-in user. Write the values themselves.{_NOT_OVERRIDABLE}")


async def _tag_refusal(
    hass: HomeAssistant, target: str, rel: str, before: str | None, content: str,
) -> tuple[dict, str, str] | None:
    message = await hass.async_add_executor_job(
        _host_tag_refusal, hass.config.config_dir, target, rel, before, content)
    return None if message is None else (_tool_refused_before_write(message), "invalid_request", WRITE_FILE)


def _diff(rel: str, before: str | None, content: str) -> dict:
    return {
        "kind": "yaml_diff",
        **_summary("file.write" if before is not None else "file.create", path=rel),
        "target": {"type": "file", "id": rel, "label": rel},
        "before": _truncate(before) if before is not None else None,
        "after": _truncate(content),
        "preview": {"path": rel, "bytes": len(content.encode("utf-8")), "served": rel.startswith("www/")},
    }


async def _tool_write_file(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> tuple[dict, str, str]:
    """MCP tool: create or replace a text file in the file jail, approval-gated by cap_file_write."""
    if effective_cap(access_key, CAP_FILE_WRITE) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", WRITE_FILE
    args, error = handler_arguments(WRITE_FILE, args)
    if error:
        return _tool_error(error), "invalid_request", WRITE_FILE
    refusal, target, rel = await _precheck(args, hass)
    if refusal is not None:
        return refusal
    current, unreadable = await _read(hass, target, WRITE_FILE)
    if unreadable is not None:
        return unreadable
    if stale := _expected_conflict(args, current):
        return stale
    if refusal := await _tag_refusal(hass, target, rel, current, args["content"]):
        return refusal
    try:
        file_snapshot(rel, current)
        file_snapshot(rel, args["content"])
    except ConfigurationRecoveryError as exc:
        return _tool_refused_before_write(f"{exc}{_NOT_OVERRIDABLE}"), "invalid_request", WRITE_FILE
    args = _bind_reviewed(args, current)
    blocked = await _gate(
        CAP_FILE_WRITE, access_key, hass, data, tool_name=WRITE_FILE, args=args,
        request_id=request_id, client_ip=client_ip, diff=lambda: _diff(rel, current, args["content"]),
    )
    if blocked is not None:
        return blocked
    return await _execute_write_file(args, access_key, hass, data)


@write_boundary
async def _execute_write_file(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> tuple[dict, str, str]:
    """Write the file inside a recovery transaction, read it back, and keep its version.

    An administrator's restore may put back a host tag the file held; any other write may not add one.
    """
    if effective_cap(access_key, CAP_FILE_WRITE) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", WRITE_FILE
    refusal, target, rel = await _precheck(args, hass)
    if refusal is not None:
        return refusal
    content: str = args["content"]
    before, unreadable = await _read(hass, target, WRITE_FILE)
    if unreadable is not None:
        return unreadable
    if stale := _reviewed_conflict(args, before, WRITE_FILE) or _expected_conflict(args, before):
        return stale
    if _restore_ctx.get() is None and (refusal := await _tag_refusal(hass, target, rel, before, content)):
        return refusal
    result = await apply_file(hass, data, access_key, target, rel, before, content, WRITE_FILE)
    if result[1] != "allowed":
        return result
    body = json.loads(result[0]["content"][0]["text"])
    await _record_version(
        data, access_key, resource_type=RESOURCE_TYPE, resource_id=rel,
        action="edit" if before is not None else "create",
        before=_version_content_payload(before, path=rel), after=_version_content_payload(content, path=rel),
        alias=rel,
    )
    if rel.startswith("themes/"):
        check_request_authority()
        try:
            await hass.services.async_call("frontend", "reload_themes", blocking=True)
            body["post_action"] = "themes_reloaded"
        except AuthorityChangedError:
            raise
        except Exception:  # the file is written; a failed reload is reported, not undone
            _LOGGER.warning("Themes did not reload after writing %s", rel, exc_info=True)
            body["post_action"] = "themes_reload_failed"
    return _tool_success(json.dumps(body)), "allowed", f"file:{rel}"


async def apply_file(
    hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord, target: str, rel: str,
    before: str | None, content: str | None, operation: str, *, source: dict | None = None,
    snapshot_type: str = SNAPSHOT_TYPE, writer: Callable[[str, str], None] = _write_text,
) -> tuple[dict, str, str]:
    """Write (or, with content None, delete) one file as a recovery transaction, verified by read-back.

    `snapshot_type` names the recovery record family and `writer` the primitive that replaces the file.
    A configuration file is compared and replaced under the locks of the core's own authoring tools, which
    write the same files.
    """
    resource = f"{snapshot_type}:{rel}"
    recovery = data.config_recovery
    sent = None
    try:
        before_snapshot = file_snapshot(rel, before, snapshot_type)
        expected = file_snapshot(rel, content, snapshot_type)
    except ConfigurationRecoveryError as exc:
        return _tool_refused_before_write(f"{exc}{_NOT_OVERRIDABLE}"), "invalid_request", operation
    try:
        async with (recovery.resource(resource),
                    contextlib.nullcontext() if snapshot_type == SNAPSHOT_TYPE else authoring_file_locks(hass)):
            rid = await recovery.begin(resource, operation, access_key.id, before_snapshot,
                                       expected=expected, **({"source": source} if source else {}))
            try:
                await recovery.mark(rid, "dispatching")
                if await hass.async_add_executor_job(_read_current, target) != before:
                    await recovery.mark(rid, "not_applied")
                    return _tool_refused_before_write(
                        "The file changed while its recovery snapshot was prepared; nothing was written."
                    ), "invalid_request", operation
                await _check_authority_before_dispatch(recovery, rid)
                sent = rid
                try:
                    if content is not None:
                        await hass.async_add_executor_job(writer, target, content)
                    elif before is not None:
                        await hass.async_add_executor_job(_remove_file, target)
                except FILE_WRITE_ERRORS:
                    _LOGGER.warning("Writing %s failed", rel, exc_info=True)
                    if await hass.async_add_executor_job(_read_current, target) == before:
                        await recovery.mark(rid, "not_applied", error="write_failed")
                        return _tool_error("The file could not be written; nothing changed."), "invalid_request", operation
                    await recovery.mark(rid, "unknown", error="write_failed")
                    return _tool_uncertain({
                        "status": "unknown", "recovery_id": rid, "retry_safe": False,
                        "message": "The write failed part way; inspect the file before any retry.",
                    }), "invalid_request", f"file:{rel}"
                observed = await hass.async_add_executor_job(_read_current, target)
                if observed != content:
                    await recovery.mark(rid, "partial", observed_hash=content_hash(observed or ""))
                    return _tool_uncertain({
                        "status": "partial", "recovery_id": rid,
                        "message": "The file was written but reads back differently; do not retry automatically.",
                    }), "invalid_request", f"file:{rel}"
                await recovery.mark(rid, "verified", observed_hash=content_hash(observed or ""))
                await recovery.set_source(rid, file_snapshot(rel, observed, snapshot_type))
            finally:
                recovery.leave(rid)
    except AuthorityChangedError:
        raise
    except Exception as exc:  # a recovery record stays unresolved when read-back is incomplete
        _LOGGER.exception("File recovery transaction failed for %s", rel)
        return _recovery_failure(
            exc, sent, lost="The file write is uncertain; inspect configuration recovery before retrying.",
            unsent="The recovery record could not be saved, so nothing was written."), "invalid_request", operation
    return _tool_success(json.dumps({
        "path": rel, "action": "deleted" if content is None else ("overwrote" if before is not None else "created"),
        "bytes_written": len(content.encode("utf-8")) if content is not None else 0, "recovery_id": rid,
    })), "allowed", f"file:{rel}"
