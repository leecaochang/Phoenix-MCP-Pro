"""Where a YAML file lands in the configuration tree, and what a write to it may change.

An include target's top level IS the value of the key that loads it: a file loaded at http:
holds trusted_proxies as a plain key, and a packages file carries whole integration configs.
So the mount scan asks which configuration.yaml keys reach a file and refuses anything not
provably harmless. The protected-subtree diff refuses changes to keys that define Home
Assistant's own trust boundary, and the removal checks make a write name what it deletes.
Pure functions over the filesystem and text; no hass.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from ..yaml_includes import (
    CONFIGURATION_YAML, INCLUDE_TAGS, MAX_INCLUDE_DEPTH, TaggedValue, YamlParseError, _iter_dir_files,
    _resolve_include_path, is_secrets_file, load_tagged_lenient,
)

# Keys under configuration.yaml's own top level that redefine Home Assistant's trust boundary:
# authentication, proxy trust, brute-force defences, packages, and code every dashboard loads.
# Adding, removing or changing any of them is refused; command_line and shell_command stay writable.
YAML_PROTECTED_SUBTREES: Mapping[str, frozenset[str]] = MappingProxyType({
    "homeassistant": frozenset({"auth_providers", "auth_mfa_modules", "packages"}),
    "http": frozenset({
        "trusted_proxies", "use_x_forwarded_for", "cors_allowed_origins",
        "ip_ban_enabled", "login_attempts_threshold",
    }),
    "frontend": frozenset({"extra_module_url"}),
    "lovelace": frozenset({"resources"}),
})

_MISSING = object()


@dataclass(frozen=True)
class MountScan:
    """Which configuration.yaml top-level keys can reach a file.

    `keys` are label-stripped (`automation manual` is `automation`). `opaque` names keys with a
    branch that could not be read, which a caller treats like a reached key. `readable` False
    means configuration.yaml is missing or unparseable, so nothing is known.
    """

    keys: frozenset[str]
    opaque: frozenset[str]
    readable: bool


def _load_lenient_file(path: str) -> Any:
    """Parse one file with the lenient loader, so a vendor tag does not make its branch opaque."""
    with open(path, encoding="utf-8") as stream:
        return load_tagged_lenient(stream.read())


def _collect_directives(containing_file: str, node: Any, config_dir: str) -> list[tuple[str, str]]:
    """Every (include flavor, realpath) named anywhere under `node`, contained to config_dir."""
    found: list[tuple[str, str]] = []
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, TaggedValue):
            if current.tag in INCLUDE_TAGS:
                resolved = _resolve_include_path(containing_file, current.value, config_dir)
                if resolved is not None:
                    found.append((current.tag, resolved))
        elif isinstance(current, dict):
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return found


def _within(directory: str, candidate: str) -> bool:
    """True when candidate sits inside directory (both realpaths)."""
    return candidate.startswith(directory + os.sep)


def _reaches_target(
    directives: list[tuple[str, str]], target: str, config_dir: str, depth: int, seen: set[str],
) -> tuple[bool, bool]:
    """Walk an include branch; returns (target reachable, branch opaque).

    A directory include matches by containment, covering a file about to be created there. A
    leaf that cannot be read, leaves the configuration directory, or is a secrets file makes
    the branch opaque.
    """
    if depth > MAX_INCLUDE_DEPTH:
        return False, True
    base = os.path.realpath(config_dir)
    reachable = opaque = False
    for flavor, path in directives:
        if flavor == "!include":
            reachable = reachable or path == target
            leaves = [path]
        else:
            reachable = reachable or _within(path, target)
            leaves = _iter_dir_files(path) if os.path.isdir(path) else []
        for leaf in leaves:
            real = os.path.realpath(leaf)
            if real in seen or not os.path.isfile(real):
                continue
            seen.add(real)
            if not _within(base, real) or is_secrets_file(real):
                opaque = True
                continue
            try:
                document = _load_lenient_file(real)
            except (OSError, UnicodeDecodeError, YamlParseError):
                opaque = True
                continue
            nested = _collect_directives(real, document, config_dir)
            if nested:
                sub_reachable, sub_opaque = _reaches_target(nested, target, config_dir, depth + 1, seen)
                reachable, opaque = reachable or sub_reachable, opaque or sub_opaque
    return reachable, opaque


def scan_mount_points(config_dir: str, target: str) -> MountScan:
    """Which top-level configuration.yaml keys route to `target`.

    Each key is walked with its own `seen` set, so a file shared by two keys reports both.
    """
    config_path = os.path.join(config_dir, CONFIGURATION_YAML)
    unknown = MountScan(frozenset(), frozenset(), readable=False)
    if not os.path.isfile(config_path):
        return unknown
    try:
        root = _load_lenient_file(config_path)
    except (OSError, UnicodeDecodeError, YamlParseError):
        return unknown
    if not isinstance(root, dict):
        return unknown
    resolved_target = os.path.realpath(target)
    reached: set[str] = set()
    opaque: set[str] = set()
    for key, value in root.items():
        if not isinstance(key, str):
            continue
        directives = _collect_directives(config_path, value, config_dir)
        if not directives:
            continue
        is_reachable, is_opaque = _reaches_target(directives, resolved_target, config_dir, 1, set())
        top_key = key.split(" ", 1)[0]
        if is_reachable:
            reached.add(top_key)
        if is_opaque:
            opaque.add(top_key)
    return MountScan(frozenset(reached), frozenset(opaque), readable=True)


def mount_refusal(config_dir: str, target: str, rel: str) -> str | None:
    """Why a write to an included file is refused, or None when it lands only under ordinary keys.

    Refused: configuration.yaml unreadable, the file loaded under a protected key, a protected
    branch that could not be read, or nothing loading the file. configuration.yaml itself is
    never routed here.
    """
    scan = scan_mount_points(config_dir, target)
    protected = frozenset(YAML_PROTECTED_SUBTREES)
    if not scan.readable:
        return (f"Refused: {CONFIGURATION_YAML} is missing or does not parse, so Phoenix MCP cannot tell "
                f"where {rel} is loaded into the configuration. Fix {CONFIGURATION_YAML} first.")
    if loaded_under := sorted(scan.keys & protected):
        return (f"Refused: {CONFIGURATION_YAML} loads {rel} under {', '.join(loaded_under)}, which holds keys "
                "that define Home Assistant's own authentication, proxy trust, packages and dashboard "
                "code-loading. Those cannot be written through this tool wherever they live; an "
                "administrator edits them by hand.")
    if unproven := sorted(scan.opaque & protected):
        return (f"Refused: the {', '.join(unproven)} configuration includes a file that could not be read, "
                f"so Phoenix MCP cannot rule out that {rel} is loaded there.")
    if not scan.keys:
        return (f"Refused: {CONFIGURATION_YAML} does not load {rel}, so writing it would change nothing. "
                "Check the path, or read configuration.yaml with get_yaml_config to see which files it includes.")
    return None


def protected_subtree_diff(old_text: str | None, new_text: str, *, allow_aliases: bool = True) -> list[str]:
    """Sorted dotted paths under YAML_PROTECTED_SUBTREES whose value the write adds, removes or changes.

    Raises YamlParseError when the new text does not parse. Old text that does not parse counts
    as empty, so every protected key in the new text counts as changed.
    """
    new_doc = load_tagged_lenient(new_text, allow_aliases=allow_aliases)
    try:
        old_doc = load_tagged_lenient(old_text) if old_text else None
    except YamlParseError:
        old_doc = None
    new_map = new_doc if isinstance(new_doc, dict) else {}
    old_map = old_doc if isinstance(old_doc, dict) else {}
    changed: list[str] = []
    for top, children in YAML_PROTECTED_SUBTREES.items():
        new_top, old_top = new_map.get(top), old_map.get(top)
        for child in children:
            new_val = new_top.get(child, _MISSING) if isinstance(new_top, dict) else _MISSING
            old_val = old_top.get(child, _MISSING) if isinstance(old_top, dict) else _MISSING
            if new_val is _MISSING and old_val is _MISSING:
                continue
            if new_val is _MISSING or old_val is _MISSING or new_val != old_val:
                changed.append(f"{top}.{child}")
    return sorted(changed)


def protected_refusal(old_text: str | None, new_text: str, *, allow_aliases: bool = True) -> str | None:
    """Why a write is refused for unparseable new text or a protected change, or None."""
    try:
        changed = protected_subtree_diff(old_text, new_text, allow_aliases=allow_aliases)
    except YamlParseError as err:  # its text is yaml_error_detail's, which quotes no source
        return f"content is not valid YAML: {err}"
    if not changed:
        return None
    return (f"Refused: this write changes protected configuration keys: {', '.join(changed)}. These keys "
            "define Home Assistant's own authentication, proxy trust, packages and dashboard code-loading, "
            "so they cannot be added, removed or changed through this tool. Leave them exactly as they are; "
            "an administrator edits them by hand.")


def _parsed(text: str | None) -> Any:
    """The parsed document, or None when absent or unparseable (the removal checks abstain)."""
    if not text:
        return None
    try:
        return load_tagged_lenient(text)
    except YamlParseError:
        return None


def removed_top_level_keys(old_text: str | None, new_text: str, declared: Sequence[str]) -> list[str]:
    """Sorted top-level keys of an old mapping file that the new text drops and `declared` does not name."""
    old_doc = _parsed(old_text)
    if not isinstance(old_doc, dict):
        return []
    try:
        new_doc = load_tagged_lenient(new_text)
    except YamlParseError:
        return []
    new_map = new_doc if isinstance(new_doc, dict) else {}
    allowed = set(declared)
    return sorted(str(key) for key in old_doc if key not in new_map and key not in allowed)


def removed_list_entries(old_text: str | None, new_text: str) -> int:
    """How many top-level entries a write to a list-shaped file drops; 0 when either side is not a list."""
    old_doc, new_doc = _parsed(old_text), _parsed(new_text)
    if not isinstance(old_doc, list) or not isinstance(new_doc, list):
        return 0
    return max(0, len(old_doc) - len(new_doc))


def declared_entry_removals(value: Any) -> int:
    """The remove_entries count a write declares; a wrong-shaped value declares nothing."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def removal_refusal(old_text: str | None, new_text: str, remove_keys: Sequence[str], remove_entries: int) -> str | None:
    """Why a write that drops undeclared top-level keys or list entries is refused, or None.

    A list file must declare exactly how many entries it drops. Abstains on absent or
    unparseable old text, so a broken file stays repairable.
    """
    dropped = removed_list_entries(old_text, new_text)
    if dropped and dropped != remove_entries:
        return (f"Refused: this write removes {dropped} top-level entries that were not declared. If you meant "
                f"to remove them, pass remove_entries: {dropped}. If you did not, re-read the file with "
                "get_yaml_config and keep every entry you are not changing, or change one entry with "
                "patch_yaml_config, which resends nothing else.")
    if removed := removed_top_level_keys(old_text, new_text, remove_keys):
        return (f"Refused: this write removes top-level configuration keys that were not declared: "
                f"{', '.join(removed)}. If you meant to remove them, pass remove_keys naming exactly those "
                "keys. If you did not, re-read the file with get_yaml_config and keep every key you are not changing.")
    return None


def patch_declared_removals(path: Sequence[str | int], op: str) -> tuple[list[str], int]:
    """(top-level keys, list entries) a patch declares it removes: a top-level remove names itself."""
    if op != "remove" or len(path) != 1:
        return [], 0
    return ([path[0]], 0) if isinstance(path[0], str) else ([], 1)
