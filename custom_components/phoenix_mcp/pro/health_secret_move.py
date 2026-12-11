"""Health repair secret_move: move a file's written-in credentials into secrets.yaml.

Each literal the Security Checkup found (a credential key's value, or a URL carrying a user name
and password) is added to the main secrets.yaml under a new name made from its key path, and the
literal is replaced by ``!secret <name>``. The spots are those the checkup's own scan reports; each
must be exactly one single-line scalar, or nothing is moved. A name is never one any secrets.yaml
Home Assistant would search for that file already holds, and a moved value parses back exactly.

Review shows the administrator the file as written and masks only values that sign someone in; the
result and Changes name only keys and secret names, and no log line or message quotes them. Configuration recovery never stores a
credential, so this move has no recovery record; both files are written under their recovery locks,
the config file only after secrets.yaml, and a failed second write puts secrets.yaml back.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import logging
import os
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util.file import write_utf8_file_atomic
import yaml

from ..access_key_store import AccessKeyRecord
from ..catalog_text import diff_summary_fields as _summary
from ..catalog_text import version_summary_fields
from ..config_recovery import ConfigurationRecoveryError
from ..const import CONFIG_RECOVERY_UNRESOLVED, HEALTH_SECURITY_FIX_TOOL, MAX_FILE_BYTES
from ..data import PhoenixData
from ..health.security_files import SECRET_KEYS, FileSecrets, _scan_text, _URL_CREDENTIALS
from ..redaction import redact_secrets_in_text
from ..request_authority import check_request_authority
from ..tool_common import _record_version, _tool_error, _tool_refused_before_write, _tool_uncertain
from ..tools.authoring import authoring_file_locks
from ..tools.config_files import _file_change_hash, _resolve_yaml_read_path
from ..yaml_includes import (
    FILE_WRITE_ERRORS,
    CONFIGURATION_YAML, SECRETS_YAML, YAML_READ_ERRORS, PhoenixLenientLoader, TaggedValue, YamlParseError,
    line_ending, load_tagged_lenient,
)
from .files import _read_current, _Unreadable, keeping_permissions
from .health_repair_yaml import RepairFailed, RepairRefused, parse_repair_yaml, protected_changes, read_repair_file
from .yaml_files import RESOURCE_TYPE, _as_written, _write_text
from .yaml_mounts import mount_refusal

_LOGGER = logging.getLogger(__name__)

ACTION = "secret_move"
URL_SUFFIX = ":url"
_NAME_MAX = 60
_SCALARS = (str, int, float, bool)
_SAFE_NAME = re.compile(r"[^a-z0-9_]+")


def _write_secrets(path: str, text: str) -> None:
    """Replace the main secrets.yaml atomically."""
    with keeping_permissions(path) as private:
        write_utf8_file_atomic(path, text, private=private)


def _remove_secrets(path: str) -> None:
    """Remove a secrets.yaml this move created, when the move is undone."""
    os.remove(path)


@dataclass(frozen=True)
class _Spot:
    path: tuple[str | int, ...]
    start: int
    end: int


def _walk(node: Any, path: tuple, found: list[tuple[tuple, Any, Any]]) -> None:
    """Every scalar under node with its path and the key node naming it (None in a list).

    An alias is walked again, so a value two places share is found twice and refused.
    """
    if isinstance(node, yaml.MappingNode):
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            child = (*path, key.value)
            if isinstance(value, yaml.ScalarNode):
                found.append((child, key, value))
            else:
                _walk(value, child, found)
    elif isinstance(node, yaml.SequenceNode):
        for index, item in enumerate(node.value):
            if isinstance(item, yaml.ScalarNode):
                found.append(((*path, index), None, item))
            else:
                _walk(item, (*path, index), found)


def _secret_spots(text: str, spots: FileSecrets, url_mode: bool) -> list[_Spot]:
    """The exact scalar each reported spot names; refused unless each is one plain single-line value."""
    try:
        root = yaml.compose(text, Loader=PhoenixLenientLoader)
    except YAML_READ_ERRORS:
        raise RepairRefused("The file is not valid YAML, so its credentials cannot be located.") from None
    found: list[tuple[tuple, Any, Any]] = []
    if root is not None:
        _walk(root, (), found)
    picked: list[_Spot] = []
    for spot in spots.urls if url_mode else spots.keys:
        number, _, key = spot.partition(" ")
        line = int(number) - 1
        if url_mode:
            hits = [(path, node) for path, _key, node in found
                    if node.start_mark.line == line and _URL_CREDENTIALS.search(str(node.value))]
        else:
            hits = [(path, node) for path, key_node, node in found
                    if key_node is not None and key_node.start_mark.line == line and key_node.value == key
                    and key.lower() in SECRET_KEYS]
        if len(hits) != 1:
            raise RepairRefused("A credential in this file cannot be located exactly; move it by hand.")
        path, node = hits[0]
        # The scan reports only a literal after its key, never a tag, anchor, alias or block scalar.
        if node.start_mark.line != node.end_mark.line:
            raise RepairRefused("A credential in this file is not a plain one-line value; move it by hand.")
        picked.append(_Spot(path, node.start_mark.index, node.end_mark.index))
    if len({spot.path for spot in picked}) != len(picked):
        raise RepairRefused("Two reported credentials are the same value; move them by hand.")
    return picked


def _at(document: Any, path: tuple) -> Any:
    for step in path:
        document = document[step]
    return document


def _set(document: Any, path: tuple, value: Any) -> None:
    _at(document, path[:-1])[path[-1]] = value


def _base_name(rel: str, document: Any, path: tuple) -> str:
    """A secret name from the key path: list entries go by their name or platform, a file by its stem."""
    parts: list[str] = []
    if rel != CONFIGURATION_YAML:
        parts.append(os.path.splitext(os.path.basename(rel))[0])
    node = document
    for step in path:
        if isinstance(step, int):
            item = node[step] if isinstance(node, list) else None
            label = next((item[key] for key in ("name", "platform")
                          if isinstance(item, dict) and isinstance(item.get(key), str)), None)
            if label:
                parts.append(label)
        else:
            parts.append(step)
        node = node[step]
    cleaned = [_SAFE_NAME.sub("_", part.lower()).strip("_") for part in parts]
    name = "_".join(part for part in cleaned if part)[:_NAME_MAX].strip("_")
    return name or "secret"


def _secrets_names(path: str) -> tuple[str | None, set[str]]:
    """(text, names) of one secrets.yaml, or (None, empty) when absent; refused when unreadable."""
    if os.path.lexists(path) and (os.path.islink(path) or not os.path.isfile(path)):
        raise RepairRefused("A secrets.yaml is not a plain file, so a repair does not write to it.")
    try:
        text = _read_current(path)
    except _Unreadable:
        raise RepairRefused("A secrets.yaml cannot be read completely.") from None
    if text is None:
        return None, set()
    try:
        document = load_tagged_lenient(text)
    except YamlParseError:
        raise RepairRefused("A secrets.yaml is not valid YAML, so new secrets cannot be added safely.") from None
    if document is None:
        return text, set()
    if not isinstance(document, dict):
        raise RepairRefused("A secrets.yaml is not a mapping of names.")
    return text, {str(key) for key in document}


def _chain(config_dir: str, file_path: str) -> list[str]:
    """Every secrets.yaml Home Assistant searches for a file: its folder up to the configuration folder."""
    out, folder = [], os.path.dirname(file_path)
    while True:
        out.append(os.path.join(folder, SECRETS_YAML))
        if folder == config_dir or not folder.startswith(config_dir + os.sep):
            return out
        folder = os.path.dirname(folder)


@dataclass(frozen=True)
class SecretMove:
    """A planned move: both files before and after, and the names and keys involved, never values."""

    target: str
    path: str
    rel: str
    before: str
    after: str
    secrets_path: str
    secrets_before: str | None
    secrets_after: str
    names: tuple[str, ...]
    keys: tuple[str, ...]
    action: str = ACTION

    @property
    def binding(self) -> str:
        """The keyed hash of both files as reviewed."""
        return _file_change_hash(f"{self.before}\0{self.secrets_before}")

    def diff(self) -> dict[str, Any]:
        """Review: the file before and after as written, and the new secret names.

        The approval store masks only values that sign someone in; passwords and URL credentials
        stay as written for the administrator.
        """
        return {
            "kind": "yaml_diff", **_summary(f"health_repair.{ACTION}", file=self.rel, count=len(self.names)),
            "target": {"type": "file", "id": self.rel, "label": self.rel},
            "before": _as_written(self.before), "after": _as_written(self.after),
            "preview": {"file": self.rel, "secrets_file": SECRETS_YAML, "names_added": list(self.names),
                        "keys": list(self.keys)},
        }

    async def apply(self, hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord) -> dict[str, Any]:
        """Write secrets.yaml, then the file; undo secrets.yaml if the file cannot be written."""
        recovery = data.config_recovery
        resources = (f"yaml_file:{self.rel}", f"yaml_file:{SECRETS_YAML}")
        try:
            async with recovery.resource(resources[0]), recovery.resource(resources[1]):
                if any(record["resource"] in resources and record["phase"] in CONFIG_RECOVERY_UNRESOLVED
                       for record in recovery.records()):
                    raise ConfigurationRecoveryError("Resolve the configuration recovery request in Approvals first.")
                await self._write(hass)
        except ConfigurationRecoveryError as exc:
            raise RepairFailed((_tool_refused_before_write(str(exc)), "invalid_request", HEALTH_SECURITY_FIX_TOOL)) from None
        # Changes never holds a credential: the earlier text is withheld, the new one kept when clean.
        clean = redact_secrets_in_text(self.after, reader=False) == self.after
        await _record_version(
            data, access_key, resource_type=RESOURCE_TYPE, resource_id=self.rel, action="edit",
            before={"path": self.rel, "content": None, "withheld": "credentials"},
            after={"path": self.rel, "content": self.after} if clean else
            {"path": self.rel, "content": None, "withheld": "credentials"},
            alias=self.rel, summary=version_summary_fields("patch.set", subject=", ".join(self.keys)),
        )
        # The agent reads the result and may run on a cloud model; its finding names the file and lines, never
        # the keys, whose names people choose.
        return {"file": self.rel, "secrets_file": SECRETS_YAML, "moved": len(self.names),
                "note": "Restart Home Assistant, or reload what uses these values, so it reads them from secrets.yaml."}

    async def _write(self, hass: HomeAssistant) -> None:
        async with authoring_file_locks(hass):
            await self._write_locked(hass)

    async def _write_locked(self, hass: HomeAssistant) -> None:
        def read_both() -> tuple[str | None, str | None]:
            return _read_current(self.path), _read_current(self.secrets_path)

        if await hass.async_add_executor_job(read_both) != (self.before, self.secrets_before):
            raise RepairFailed((_tool_refused_before_write(
                "A file changed while the move was prepared; nothing was written."), "invalid_request",
                HEALTH_SECURITY_FIX_TOOL))
        check_request_authority()
        try:
            await hass.async_add_executor_job(_write_secrets, self.secrets_path, self.secrets_after)
        except FILE_WRITE_ERRORS:
            _LOGGER.warning("Writing secrets.yaml for a Health repair failed")
            await self._settle_secrets(hass)
            raise RepairFailed((_tool_error("secrets.yaml could not be written; nothing changed."),
                                "invalid_request", HEALTH_SECURITY_FIX_TOOL)) from None
        try:
            await hass.async_add_executor_job(_write_text, self.path, self.after)
        except FILE_WRITE_ERRORS:
            _LOGGER.warning("Writing %s for a Health repair failed; putting secrets.yaml back", self.rel)
            if await hass.async_add_executor_job(_read_current, self.path) != self.before:
                raise RepairFailed((_tool_uncertain({
                    "status": "unknown", "retry_safe": False,
                    "message": f"{self.rel} was written in part; inspect it and secrets.yaml before any retry."}),
                    "invalid_request", HEALTH_SECURITY_FIX_TOOL)) from None
            await self._settle_secrets(hass)
            raise RepairFailed((_tool_error(f"{self.rel} could not be written; secrets.yaml was put back and "
                                            "nothing changed."), "invalid_request", HEALTH_SECURITY_FIX_TOOL)) from None
        if await hass.async_add_executor_job(read_both) != (self.after, self.secrets_after):
            raise RepairFailed((_tool_uncertain({
                "status": "partial", "retry_safe": False,
                "message": "The files read back differently; inspect them before any retry."}),
                "invalid_request", HEALTH_SECURITY_FIX_TOOL))

    async def _settle_secrets(self, hass: HomeAssistant) -> None:
        """Put secrets.yaml back as it was; uncertain when that cannot be confirmed."""
        try:
            if await hass.async_add_executor_job(_read_current, self.secrets_path) != self.secrets_before:
                if self.secrets_before is None:
                    await hass.async_add_executor_job(_remove_secrets, self.secrets_path)
                else:
                    await hass.async_add_executor_job(_write_secrets, self.secrets_path, self.secrets_before)
            if await hass.async_add_executor_job(_read_current, self.secrets_path) == self.secrets_before:
                return
        except (*FILE_WRITE_ERRORS, _Unreadable) as exc:
            _LOGGER.warning("Putting secrets.yaml back after a failed Health repair failed (%s)", type(exc).__name__)
        raise RepairFailed((_tool_uncertain({
            "status": "unknown", "retry_safe": False,
            "message": "secrets.yaml could not be put back; inspect it before any retry."}),
            "invalid_request", HEALTH_SECURITY_FIX_TOOL))


def plan_secret_move(hass: HomeAssistant, target: str) -> SecretMove:
    """Plan the move of a file's reported credentials (or its URL logins, for a ``:url`` target)."""
    url_mode = target.endswith(URL_SUFFIX)
    resolved = _resolve_yaml_read_path(hass, target[: -len(URL_SUFFIX)] if url_mode else target)
    if resolved is None:
        raise RepairRefused("This file is outside the files Phoenix may write.")
    path, rel = resolved[0], resolved[1].replace(os.sep, "/")
    config_dir = os.path.realpath(hass.config.config_dir)
    if rel != CONFIGURATION_YAML and (message := mount_refusal(config_dir, path, rel)):
        raise RepairRefused(message)
    text = read_repair_file(path, rel)
    spots = FileSecrets(rel)
    _scan_text(text, spots)
    if not (spots.urls if url_mode else spots.keys):
        raise RepairRefused("This file no longer holds a written-in credential of this kind.")
    picked = _secret_spots(text, spots, url_mode)
    document = parse_repair_yaml(text, rel)
    values = [_at(document, spot.path) for spot in picked]
    if not all(isinstance(value, _SCALARS) for value in values):
        raise RepairRefused("A credential in this file is not a plain value; move it by hand.")
    taken: set[str] = set()
    secrets_path = os.path.join(config_dir, SECRETS_YAML)
    secrets_before: str | None = None
    for candidate in _chain(config_dir, path):
        found_text, candidate_names = _secrets_names(candidate)
        taken |= candidate_names
        if candidate == secrets_path:
            secrets_before = found_text
    names: list[str] = []
    for spot in picked:
        base = name = _base_name(rel, document, spot.path)
        counter = 2
        while name in taken:
            name, counter = f"{base}_{counter}", counter + 1
        taken.add(name)
        names.append(name)
    after = text
    for spot, name in sorted(zip(picked, names), key=lambda pair: -pair[0].start):
        after = after[:spot.start] + f"!secret {name}" + after[spot.end:]
    expected = copy.deepcopy(document)
    for spot, name in zip(picked, names):
        _set(expected, spot.path, TaggedValue("!secret", name))
    if parse_repair_yaml(after, rel) != expected or len(after.encode("utf-8")) > MAX_FILE_BYTES:
        raise RepairRefused("The credentials cannot be replaced exactly; move them by hand.")
    if rel == CONFIGURATION_YAML and protected_changes(document, expected):
        raise RepairRefused("A credential sits under a protected key; move it by hand.")
    secrets_after = _append(secrets_before, dict(zip(names, values)))
    keys = tuple(".".join(str(step) for step in spot.path) for spot in picked)
    return SecretMove(target, path, rel, text, after, secrets_path, secrets_before, secrets_after,
                      tuple(names), keys)


def _append(before: str | None, added: dict[str, Any]) -> str:
    """secrets.yaml with the new names appended; refused unless it parses back to exactly that."""
    eol = line_ending(before) if before else "\n"
    lines = yaml.safe_dump(added, default_flow_style=False, allow_unicode=True, sort_keys=False, width=1 << 30)
    head = before or ""
    if head and not head.endswith(("\n", "\r")):
        head += eol
    after = head + lines.replace("\n", eol)
    try:
        old = load_tagged_lenient(before) if before else None
        new = load_tagged_lenient(after)
    except YamlParseError:
        raise RepairRefused("secrets.yaml would not parse after the move; move the credentials by hand.") from None
    if new != {**(old or {}), **added}:
        raise RepairRefused("secrets.yaml would not read back exactly; move the credentials by hand.")
    return after
