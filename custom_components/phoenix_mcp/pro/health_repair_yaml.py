"""Health repairs, shared YAML machinery: where a domain's configuration lives, and one approved edit.

A repair edits exactly one spot of configuration.yaml, or of the one plain !include file that holds
a domain's whole configuration, through yaml_patch, so every other byte stays as it was. A domain
under a labeled key, loaded with !include_dir_* or any other tag, held in a file another key also
loads, or in a file that does not parse is refused. Each action names the protected keys
(yaml_mounts.YAML_PROTECTED_SUBTREES) it may change, and the parsed result is checked against them;
the general YAML tools keep refusing every protected key. A write is a configuration recovery
transaction (yaml_file) and a yaml_config version, as patch_yaml_config's are.

Each plan's ``binding`` (the keyed hash of the file text) is what Review shows: the core binds it
into the approval, and an approved run whose file no longer matches it is refused before anything
is written.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
import json
import os
from typing import Any

from homeassistant.core import HomeAssistant

from ..edition_types import HealthRepairFailed
from ..access_key_store import AccessKeyRecord
from ..catalog_text import diff_summary_fields as _summary
from ..catalog_text import version_summary_fields
from ..config_recovery import ConfigurationRecoveryError
from ..const import HEALTH_SECURITY_FIX_TOOL, MAX_FILE_BYTES
from ..data import PhoenixData
from ..tool_common import _record_version, _version_content_payload
from ..tools.config_files import _file_change_hash, _resolve_yaml_read_path
from ..yaml_includes import (
    CONFIGURATION_YAML, TaggedValue, YamlParseError, _resolve_include_path, is_secrets_file, load_tagged_lenient,
)
from . import yaml_patch
from .files import CredentialInFile, _read_current, _Unreadable, apply_file
from .yaml_files import RESOURCE_TYPE, SNAPSHOT_TYPE, _as_written, _write_text, yaml_snapshot
from .yaml_mounts import YAML_PROTECTED_SUBTREES, scan_mount_points

_MISSING = object()


class RepairRefused(Exception):
    """A repair that cannot be made exactly. The message is shown to the agent and quotes no file text."""


class RepairBlocked(RepairRefused):
    """A repair the file itself blocks: a line holding a credential, which the administrator can remove."""

    def __init__(self, message: str, rel: str, line: int | None) -> None:
        super().__init__(message)
        self.rel = rel
        self.line = line


class RepairFailed(HealthRepairFailed):
    """An approved repair that did not complete; ``result`` is the tool result tuple to report."""


def read_repair_file(path: str, name: str) -> str:
    """A file's whole text; refused when it is missing, too large, not UTF-8 or unreadable."""
    try:
        text = _read_current(path)
    except _Unreadable:
        raise RepairRefused(f"{name} cannot be read completely, so nothing can be located in it.") from None
    if text is None:
        raise RepairRefused(f"{name} does not exist.")
    return text


def parse_repair_yaml(text: str, name: str) -> Any:
    """The parsed document, tags kept; refused without quoting the parser, whose message holds source."""
    try:
        return load_tagged_lenient(text)
    except YamlParseError:
        raise RepairRefused(f"{name} is not valid YAML, so nothing can be located in it.") from None


@dataclass(frozen=True)
class Mount:
    """Where one domain's configuration is written: configuration.yaml under its key, or a whole include.

    ``prefix`` is the path to the domain's value inside the file: (domain,) in configuration.yaml,
    () in an included file. ``present`` is False when configuration.yaml has no such key.
    """

    path: str
    rel: str
    domain: str
    prefix: tuple[str, ...]
    text: str
    root: Any
    present: bool = True

    def value(self) -> Any:
        """The domain's configuration as parsed, or None when absent."""
        if not self.prefix:
            return self.root
        return self.root.get(self.domain) if isinstance(self.root, dict) else None

    def mounted(self, document: Any) -> Any:
        """A parsed version of this file as configuration.yaml sees it, for the protected-key check."""
        return {self.domain: document} if not self.prefix else document


def locate_domain(hass: HomeAssistant, domain: str) -> Mount:
    """Where configuration.yaml defines ``domain``; refused for any layout a repair cannot edit exactly.

    Runs in the executor.
    """
    config_dir = os.path.realpath(hass.config.config_dir)
    config_path = os.path.join(config_dir, CONFIGURATION_YAML)
    text = read_repair_file(config_path, CONFIGURATION_YAML)
    root = parse_repair_yaml(text, CONFIGURATION_YAML)
    if not isinstance(root, dict):
        raise RepairRefused(f"{CONFIGURATION_YAML} does not hold a mapping of keys.")
    if any(isinstance(key, str) and key != domain and key.split(" ", 1)[0] == domain for key in root):
        raise RepairRefused(f"{domain} is split over labeled keys in {CONFIGURATION_YAML}; edit it by hand.")
    if domain not in root:
        return Mount(config_path, CONFIGURATION_YAML, domain, (domain,), text, root, present=False)
    value = root[domain]
    if not isinstance(value, TaggedValue):
        return Mount(config_path, CONFIGURATION_YAML, domain, (domain,), text, root)
    if value.tag != "!include":
        raise RepairRefused(f"{domain} is loaded with {value.tag}, which a repair does not edit; edit it by hand.")
    target = _resolve_include_path(config_path, value.value, config_dir)
    if target is None or is_secrets_file(target):
        raise RepairRefused(f"The file {domain} is loaded from is outside the files Phoenix may write.")
    resolved = _resolve_yaml_read_path(hass, os.path.relpath(target, config_dir))
    if resolved is None or resolved[0] != target:
        raise RepairRefused(f"The file {domain} is loaded from is outside the files Phoenix may write.")
    rel = resolved[1].replace(os.sep, "/")
    scan = scan_mount_points(config_dir, target)
    if not scan.readable or scan.opaque or scan.keys != {domain}:
        raise RepairRefused(f"{rel} is not loaded by {domain} alone, or an include could not be read, so a "
                            "repair cannot tell what an edit there changes.")
    included = read_repair_file(target, rel)
    return Mount(target, rel, domain, (), included, parse_repair_yaml(included, rel))


def packages_may_define(root: dict) -> bool:
    """Whether homeassistant.packages exists, or the core configuration is itself included."""
    core = root.get("homeassistant")
    return isinstance(core, TaggedValue) or (isinstance(core, dict) and "packages" in core)


def protected_changes(old: Any, new: Any) -> set[str]:
    """Dotted protected keys whose value differs between two parsed configuration.yaml views."""
    old_map = old if isinstance(old, dict) else {}
    new_map = new if isinstance(new, dict) else {}
    changed: set[str] = set()
    for top, children in YAML_PROTECTED_SUBTREES.items():
        old_top, new_top = old_map.get(top), new_map.get(top)
        for child in children:
            before = old_top.get(child, _MISSING) if isinstance(old_top, dict) else _MISSING
            after = new_top.get(child, _MISSING) if isinstance(new_top, dict) else _MISSING
            if before is not _MISSING or after is not _MISSING:
                if before is _MISSING or after is _MISSING or before != after:
                    changed.add(f"{top}.{child}")
    return changed


def patch_repair_text(text: str, op: str, path: Sequence[str | int], content: str | None = None) -> str:
    """The file with one addressed value set, appended or removed, verified by yaml_patch."""
    try:
        value = yaml_patch.parse_value(content) if op != "remove" else None
        return yaml_patch.apply_patch(text, None, op, content, value, list(path)).text
    except yaml_patch.PatchError as err:  # its messages quote no source
        raise RepairRefused(f"The change cannot be made exactly: {err}") from None


def block_list(items: Sequence[Any]) -> str:
    """A YAML block list of plain strings, as patch content."""
    return "\n".join(f"- {json.dumps(item) if _needs_quotes(item) else item}" for item in items)


def _needs_quotes(item: Any) -> bool:
    text = str(item)
    try:
        return load_tagged_lenient(text) != text or text != text.strip() or "#" in text
    except YamlParseError:
        return True


def remove_item(mount: Mount, text: str, list_path: Sequence[str | int], index: int, length: int) -> str:
    """Remove one list entry; the last entry takes its key with it, leaving no empty list behind."""
    if length > 1:
        return patch_repair_text(text, "remove", [*list_path, index])
    if not list_path:  # an included file that is the list itself
        return patch_repair_text(text, "remove", [index])
    return remove_key(mount, text, list_path)


def remove_key(mount: Mount, text: str, key_path: Sequence[str | int]) -> str:
    """Remove a mapping key; a parent left with no key becomes {} rather than null."""
    parent_path = list(key_path[:-1])
    parent: Any = mount.root
    for step in parent_path:
        parent = parent[step]
    if parent_path and isinstance(parent, dict) and len(parent) == 1:
        return patch_repair_text(text, "set", parent_path, "{}")
    return patch_repair_text(text, "remove", key_path)


@dataclass(frozen=True)
class Edit:
    """One planned repair of one YAML file: the text before and after, and what Review and the agent see.

    ``version_op`` and ``version_subject`` name the change for Changes (patch.set, patch.append or
    patch.remove). ``after_write`` runs once the file is written, for a reload. ``restart`` marks a change
    Home Assistant loads only when it starts: Health may then queue a restart, and re-checks the findings
    this repair answers once Home Assistant has started again.
    """

    action: str
    target: str
    path: str
    rel: str
    before: str
    after: str
    summary_params: dict[str, Any]
    preview: dict[str, Any]
    result: dict[str, Any]
    version_op: str
    version_subject: str
    after_write: Callable[..., Any] | None = field(default=None, compare=False)
    restart: bool = False
    # A value the administrator picked that the edit writes: bound into what Review approved, so a pick
    # changed after Review refuses the approved run.
    chosen: str = ""
    # The approval summary when one action has several, as a change that waits for a restart; the action's otherwise.
    summary: str = ""

    @property
    def binding(self) -> str:
        """The keyed hash of the reviewed file, and of the picked value when the edit writes one."""
        return _file_change_hash(self.before if not self.chosen else f"{self.before}\0{self.chosen}")

    def diff(self) -> dict[str, Any]:
        """What Review shows: the whole file before and after, credentials masked."""
        return {
            "kind": "yaml_diff", **_summary(f"health_repair.{self.summary or self.action}", **self.summary_params),
            "target": {"type": "file", "id": self.rel, "label": self.rel},
            "before": _as_written(self.before), "after": _as_written(self.after),
            "preview": {"file": self.rel, **self.preview},
        }

    async def apply(self, hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord) -> dict[str, Any]:
        """Write in a recovery transaction, keep the version, and say what was done; RepairFailed otherwise."""
        result = await apply_file(hass, data, access_key, self.path, self.rel, self.before, self.after,
                                  HEALTH_SECURITY_FIX_TOOL, snapshot_type=SNAPSHOT_TYPE, writer=_write_text)
        if result[1] != "allowed":
            raise RepairFailed(result)
        body = json.loads(result[0]["content"][0]["text"])
        await _record_version(
            data, access_key, resource_type=RESOURCE_TYPE, resource_id=self.rel, action="edit",
            before=_version_content_payload(self.before, path=self.rel),
            after=_version_content_payload(self.after, path=self.rel), alias=self.rel,
            summary=version_summary_fields(f"patch.{self.version_op}", subject=self.version_subject),
        )
        done = {"file": self.rel, "recovery_id": body["recovery_id"], **self.result}
        if self.after_write is not None:
            done.update(await self.after_write(hass))
        if self.restart and (health := getattr(data, "health", None)) is not None:
            fix_target = f"{self.action}:{self.target}"
            refs = [str(item.get("ref")) for item in (getattr(health.store, "last_scan", None) or {}).get("findings", [])
                    if (item.get("fix") or {}).get("target") == fix_target]
            await health.async_restart_needed(access_key, refs)
        return done


def check_repair_edit(mount: Mount, after: str, allowed: frozenset[str] = frozenset()) -> None:
    """Refuse an edit that is too large, changes a protected key it may not, or cannot be kept for recovery."""
    if len(after.encode("utf-8")) > MAX_FILE_BYTES:
        raise RepairRefused(f"The repaired file would exceed the maximum file size of {MAX_FILE_BYTES} bytes.")
    changed = protected_changes(mount.mounted(mount.root), mount.mounted(parse_repair_yaml(after, mount.rel)))
    if not changed <= allowed:
        raise RepairRefused(f"This repair would change protected configuration keys: {', '.join(sorted(changed))}.")
    try:
        yaml_snapshot(mount.rel, mount.text)
        yaml_snapshot(mount.rel, after)
    except CredentialInFile as exc:  # names a line, never a value
        raise RepairBlocked(str(exc), exc.rel, exc.line) from None
    except ConfigurationRecoveryError as exc:  # names a line, never a value
        raise RepairRefused(str(exc)) from None
