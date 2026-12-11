"""Automations, scripts and scenes in hand-written split files, for keys holding cap_yaml_write.

The core writes only Home Assistant's editor files and asks the edition's authoring hook before
refusing anything else. Pro admits an entry in a file configuration.yaml loads for that domain
alone, through !include or !include_dir_*, chooses where a new one goes when the editor file is not
loaded, and rewrites, removes or creates the file that holds one entry. Packages and entries inline
in configuration.yaml stay refused: the core never locates them, and no file loaded under another
key is admitted. Every function runs inside the core's write job, under its domain lock.
"""

from __future__ import annotations

import os
import re
from typing import Any

import yaml
from homeassistant.util.file import write_utf8_file_atomic

from ..capability import effective_cap
from ..const import CAP_ALLOW, CAP_CONFIRM
from ..request_authority import AuthorityChangedError, _approved_exec_ctx, request_authority
from ..tool_common import _restore_ctx
from ..yaml_includes import (
    CONFIGURATION_YAML, HAND_WRITTEN_REVIEW, MSG_CHANGED_WHILE_WRITING, DomainLayout, DomainTarget, LocatedEntry, OpResult,
    PhoenixSafeLoader, TaggedValue, _refuse_if_abandoned, dump_tagged, encode_tags, in_existing_line_ending,
    is_secrets_file, load_tagged,
)
from .files import keeping_permissions
from .tool_defs import CAP_YAML_WRITE
from .yaml_mounts import YAML_PROTECTED_SUBTREES, scan_mount_points

# The capability each authoring tool gates on; its Confirm sends the change for approval.
_SPLIT_DOMAIN_CAPS = {"automation": "cap_automation_write", "script": "cap_script_write", "scene": "cap_scene_write"}
_SPLIT_PROTECTED_KEYS = frozenset(YAML_PROTECTED_SUBTREES)
_SPLIT_NAMED_FLAVORS = frozenset({"!include_dir_named", "!include_dir_merge_named"})
_SPLIT_UNSAFE_NAME = re.compile(r"[^a-z0-9_-]+")
# A named-directory file's stem is the script id, so the id must make a plain file name.
_SPLIT_FILE_ID = re.compile(r"[a-z0-9_]+")

MSG_SPLIT_NO_CAPABILITY = (
    "Changing a {domain} outside Home Assistant's editor file needs the Write YAML capability, which this access "
    "key does not have. Nothing was written."
)
MSG_SPLIT_CONFIRM = (
    "Changing hand-written {domain} YAML needs a person's approval for this access key, so nothing was "
    "written without one."
)
MSG_SPLIT_SHARED = (
    "Phoenix MCP changes a hand-written {domain} file only when configuration.yaml loads it for {domain} "
    "alone, and it cannot show that for {name}. Edit it by hand."
)
MSG_SPLIT_AMBIGUOUS = (
    "configuration.yaml loads {domain} from several places and not from exactly one plain !include file, "
    "so Phoenix MCP cannot choose where to create it. Create it in your own YAML instead."
)
MSG_SPLIT_NO_FOLDER = "configuration.yaml loads {domain} from the folder {name}, which does not exist."
MSG_SPLIT_COLLISION = "A file named '{name}' already exists in the {domain} folder, so nothing was written."
MSG_SPLIT_NAME = (
    "Phoenix MCP cannot name a file after {domain} id '{entry_id}'. Use lowercase letters, digits and "
    "underscores."
)
MSG_SPLIT_CHAIN = "{name} only includes another file, so Phoenix MCP does not change it. Edit it by hand."
MSG_SPLIT_UNVERIFIED = "Phoenix MCP could not verify that the file would read back as sent, so nothing was written."


def _split_refused(message: str, kind: str = "refused") -> OpResult:
    return OpResult(ok=False, error_kind=kind, message=message)


def _split_caller_refusal(domain: str, refusal: OpResult) -> OpResult | None:
    """None when the caller may write hand-written YAML for this domain, else the refusal to give.

    An admin restore may. Otherwise the request's current key needs cap_yaml_write: Allow, or Confirm
    when a person approved this write or the domain capability sends it for approval. At Confirm with
    the domain capability at Allow, the change is admitted after review: the tool sends it to a person
    (HAND_WRITTEN_REVIEW), and any other path refuses it. A key without the capability is told it needs it;
    a job with no caller and a key no longer current get the core's own refusal.
    """
    if _restore_ctx.get() is not None:
        return None
    authority = request_authority.get()
    if authority is None:
        return refusal
    try:
        key = authority.current_access_key()
    except AuthorityChangedError:
        # A PermissionError, which the core's write jobs would report as an unreadable file.
        return refusal
    mode = effective_cap(key, CAP_YAML_WRITE)
    if mode == CAP_ALLOW:
        return None
    if mode != CAP_CONFIRM:
        return _split_refused(MSG_SPLIT_NO_CAPABILITY.format(domain=domain))
    if _approved_exec_ctx.get() or effective_cap(key, _SPLIT_DOMAIN_CAPS[domain]) == CAP_CONFIRM:
        return None
    return _split_refused(MSG_SPLIT_CONFIRM.format(domain=domain), HAND_WRITTEN_REVIEW)


def _split_file_refusal(path: str, domain: str, config_dir: str) -> OpResult | None:
    """Refuse a file outside the configuration directory, configuration.yaml or secrets.yaml, a link in an
    include folder to a file kept elsewhere, or one loaded under any key but the domain's (packages
    included), or when that cannot be shown."""
    refusal = _split_refused(MSG_SPLIT_SHARED.format(domain=domain, name=os.path.basename(path)))
    real, base = os.path.realpath(path), os.path.realpath(config_dir)
    if (os.path.islink(path) or not real.startswith(base + os.sep) or real == os.path.join(base, CONFIGURATION_YAML)
            or is_secrets_file(real)):
        return refusal
    scan = scan_mount_points(config_dir, real)
    if not scan.readable or scan.keys != {domain} or scan.opaque & _SPLIT_PROTECTED_KEYS:
        return refusal
    return None


def _split_list_file_name(entry_id: str) -> str:
    """The new file's name in a list directory: the id made safe, prefixed phoenix_mcp_."""
    stem = _SPLIT_UNSAFE_NAME.sub("_", entry_id.lower()).strip("_") or "entry"
    return f"{stem if stem.startswith('phoenix_mcp_') else f'phoenix_mcp_{stem}'}.yaml"


def _split_still_holds(current: Any, located: LocatedEntry) -> bool:
    """Whether a re-read file still holds the located body (an empty named file reads as {})."""
    return current == located.config or (current is None and located.config == {})


def admit_hand_written(located: LocatedEntry, domain: str, config_dir: str, refusal: OpResult) -> OpResult | None:
    """None to let the core change a located hand-written entry, else the refusal (the core's own for Deny)."""
    denied = _split_caller_refusal(domain, refusal)
    if denied is not None:
        return denied
    for path in (located.ref_file, located.content_file):
        if path is not None and (refused := _split_file_refusal(path, domain, config_dir)) is not None:
            return refused
    return None


def hand_written_create_target(layout: DomainLayout, domain: str, refusal: OpResult) -> DomainTarget | OpResult:
    """Where a new entry goes when the editor file is not loaded: the only target, else the one plain !include.

    Refuses when several targets leave no single plain !include, when a folder is missing, and as
    admit_hand_written does.
    """
    denied = _split_caller_refusal(domain, refusal)
    if denied is not None:
        return denied
    targets = layout.targets
    if not targets:
        return refusal
    plain = [target for target in targets if target.flavor == "!include"]
    if len(targets) > 1 and len(plain) != 1:
        return _split_refused(MSG_SPLIT_AMBIGUOUS.format(domain=domain))
    target = targets[0] if len(targets) == 1 else plain[0]
    probe = target.path
    if target.flavor != "!include":
        if not os.path.isdir(target.path):
            return _split_refused(MSG_SPLIT_NO_FOLDER.format(domain=domain, name=os.path.basename(target.path)), "io_error")
        probe = os.path.join(target.path, _split_list_file_name("new"))
    return _split_file_refusal(probe, domain, layout.config_dir) or target


def rewrite_hand_written_file(located: LocatedEntry, domain: str, config: dict, config_dir: str) -> OpResult:
    """Replace the file holding a whole-file entry or a plain-included body with config.

    A plain-included body keeps its reference. Refuses when the file no longer holds the located
    body or only includes another file, and when the new text would not read back as config.
    """
    path = located.content_file or located.ref_file
    refused = _split_file_refusal(path, domain, config_dir)
    if refused is not None:
        return refused
    current = load_tagged(path)
    if isinstance(current, TaggedValue):
        return _split_refused(MSG_SPLIT_CHAIN.format(name=os.path.basename(path)))
    if not _split_still_holds(current, located):
        return _split_refused(MSG_CHANGED_WHILE_WRITING, "conflict")
    text = in_existing_line_ending(path, dump_tagged(config))
    if yaml.load(text, Loader=PhoenixSafeLoader) != config:
        return _split_refused(MSG_SPLIT_UNVERIFIED, "io_error")
    _refuse_if_abandoned()
    real = os.path.realpath(path)
    with keeping_permissions(real) as private:
        write_utf8_file_atomic(real, text, private=private)
    return OpResult(ok=True, before=encode_tags(located.config), file=path)


def unlink_hand_written_file(located: LocatedEntry, domain: str, config_dir: str) -> OpResult:
    """Remove the include-directory file that holds one whole-file entry.

    A file that only includes another loses only that reference. Refuses when it no longer holds
    the located entry.
    """
    path = located.ref_file
    refused = _split_file_refusal(path, domain, config_dir)
    if refused is not None:
        return refused
    current = load_tagged(path)
    if not isinstance(current, TaggedValue) and not _split_still_holds(current, located):
        return _split_refused(MSG_CHANGED_WHILE_WRITING, "conflict")
    _refuse_if_abandoned()
    os.unlink(path)
    return OpResult(ok=True, before=encode_tags(located.config), file=path)


def create_hand_written_file(target: DomainTarget, domain: str, entry_id: str, config: dict, config_dir: str) -> OpResult:
    """Write a new entry as a new file in an include directory, shaped for the directory's flavor.

    Named directories take '<id>.yaml', list directories 'phoenix_mcp_<id>.yaml'. Refuses an existing
    name, a missing folder, an id that cannot name a file, and text that would not read back.
    """
    if target.flavor in _SPLIT_NAMED_FLAVORS:
        if not _SPLIT_FILE_ID.fullmatch(entry_id) or entry_id == "secrets":
            return _split_refused(MSG_SPLIT_NAME.format(domain=domain, entry_id=entry_id[:80]))
        name = f"{entry_id}.yaml"
    else:
        name = _split_list_file_name(entry_id)
    if not os.path.isdir(target.path):
        return _split_refused(MSG_SPLIT_NO_FOLDER.format(domain=domain, name=os.path.basename(target.path)), "io_error")
    path = os.path.join(target.path, name)
    if os.path.lexists(path):
        return _split_refused(MSG_SPLIT_COLLISION.format(name=name, domain=domain), "io_error")
    refused = _split_file_refusal(path, domain, config_dir)
    if refused is not None:
        return refused
    document: Any = {
        "!include_dir_list": config,
        "!include_dir_merge_list": [config],
        "!include_dir_named": config,
        "!include_dir_merge_named": {entry_id: config},
    }[target.flavor]
    text = dump_tagged(document)
    if yaml.load(text, Loader=PhoenixSafeLoader) != document:
        return _split_refused(MSG_SPLIT_UNVERIFIED, "io_error")
    _refuse_if_abandoned()
    write_utf8_file_atomic(path, text)
    return OpResult(ok=True, file=path)
