"""Where a YAML file lands in the configuration tree, and what a write to it may change.

An include target's top level IS the value of the key that loads it: a file loaded at http:
holds trusted_proxies as a plain key, and a packages file carries whole integration configs.
So the mount scan asks which configuration.yaml keys reach a file and refuses anything not
provably harmless. The protected-subtree diff refuses changes to keys that define Home
Assistant's own trust boundary, and the removal checks make a write name what it deletes.
The write reach (write_reach) says which configuration keys a write changes, with their values
before and after and the files they load, so yaml_files can judge what Home Assistant would load.
Pure functions over the filesystem and text; no hass.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from ..const import REVIEWED_ACTION_DOMAINS
from ..esphome_yaml import links_to_secrets_yaml
from ..yaml_includes import (
    CONFIGURATION_YAML, INCLUDE_TAGS, MAX_INCLUDE_DEPTH, TaggedValue, YamlParseError, _iter_dir_files,
    _resolve_include_path, is_secrets_file, load_tagged_lenient,
)
from .yaml_judge import hidden_values, judged

# Configuration keys whose entries the core's authoring tools write, with the capability each
# tool needs. A YAML write that changes one meets the same checks.
AUTHORED_KEYS: Mapping[str, str] = MappingProxyType({
    "automation": "cap_automation_write", "script": "cap_script_write", "scene": "cap_scene_write",
    # An intent runs its action as a script does, from a voice sentence.
    "intent_script": "cap_script_write",
})
# An action saved under any other key (a template button, a universal media player's command) runs as an
# automation's does.
ACTION_CAP = "cap_automation_write"
# Keys that define a host command or a call the core holds for a person's review in any saved
# configuration. command_line runs a host command as a sensor, switch or cover, and panel_custom
# runs its code in the browser of everyone who opens the panel.
REVIEWED_KEYS = REVIEWED_ACTION_DOMAINS | frozenset({"command_line", "panel_custom"})
# Files one side of a write may load through its includes before it counts as unreadable.
_EXPAND_FILE_BUDGET = 1000

# Keys under configuration.yaml's own top level that redefine Home Assistant's trust boundary:
# authentication, proxy trust, brute-force defences, packages, the folders it may touch, and the code
# and files every dashboard loads.
# Adding, removing or changing any of them is refused. Keys a write may still change, such as
# automation, script, scene, shell_command and command_line, meet the authoring checks instead.
YAML_PROTECTED_SUBTREES: Mapping[str, frozenset[str]] = MappingProxyType({
    "homeassistant": frozenset({
        "auth_providers", "auth_mfa_modules", "packages",
        # Which folders actions may read and write, and which are served as media.
        "allowlist_external_dirs", "whitelist_external_dirs", "media_dirs",
    }),
    "http": frozenset({
        "trusted_proxies", "use_x_forwarded_for", "cors_allowed_origins",
        "ip_ban_enabled", "login_attempts_threshold",
    }),
    # The last two replace the whole frontend, sign-in page included, with another build.
    "frontend": frozenset({"extra_module_url", "extra_js_url_es5", "development_repo", "development_pr"}),
    # A YAML dashboard serves the file it names to every signed-in user.
    "lovelace": frozenset({"resources", "dashboards"}),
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
            reachable = reachable or real == target  # a link in an include folder loads the file it names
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
        if is_reachable:
            reached.add(top_key(key))
        if is_opaque:
            opaque.add(top_key(key))
    return MountScan(frozenset(reached), frozenset(opaque), readable=True)


def loaded_outside_themes(config_dir: str, target: str) -> list[str]:
    """The configuration.yaml keys that load a file as anything but a frontend theme."""
    scan = scan_mount_points(config_dir, target)
    loaded = scan.keys - {"frontend"}
    if "frontend" in scan.keys and _frontend_loads_outside_themes(config_dir, os.path.realpath(target)):
        loaded |= {"frontend"}
    return sorted(loaded)


def _frontend_loads_outside_themes(config_dir: str, target: str) -> bool:
    """Whether the frontend configuration loads a file anywhere but under its ``themes`` key."""
    config_path = os.path.join(config_dir, CONFIGURATION_YAML)
    root = _load_lenient_file(config_path)
    pending = [(config_path, value, 0) for key, value in root.items() if top_key(key) == "frontend"]
    while pending:
        containing, node, depth = pending.pop()
        if isinstance(node, TaggedValue) and node.tag == "!include" and depth <= MAX_INCLUDE_DEPTH:
            path = _resolve_include_path(containing, node.value, config_dir)
            if path is None or path == target or not os.path.isfile(path):
                return True
            pending.append((path, _load_lenient_file(path), depth + 1))
        elif isinstance(node, dict):
            others = [value for key, value in node.items() if key != "themes"]
            if _reaches_target(_collect_directives(containing, others, config_dir), target, config_dir, 1, set())[0]:
                return True
        elif node is not None:
            return True
    return False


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
                "that define Home Assistant's own authentication, proxy trust, packages, folder access and "
                "what dashboards load. Those cannot be written through this tool wherever they live; an "
                "administrator edits them by hand.")
    if unproven := sorted(scan.opaque & protected):
        return (f"Refused: the {', '.join(unproven)} configuration includes a file that could not be read, "
                f"so Phoenix MCP cannot rule out that {rel} is loaded there.")
    if not scan.keys:
        return (f"Refused: {CONFIGURATION_YAML} does not load {rel}, so writing it would change nothing. "
                "Check the path, or read configuration.yaml with get_yaml_config to see which files it includes.")
    return None


def top_key(key: Any) -> str:
    """The integration a top-level key configures: `automation manual` is `automation`."""
    return str(key).split(" ", 1)[0]


def _labeled(document: dict, top: str) -> dict:
    """The entries of a document's top level that configure `top` under a label."""
    return {key: value for key, value in document.items() if isinstance(key, str) and key != top and top_key(key) == top}


def _changed_tagged_keys(old: Any, new: Any) -> list[str]:
    """Every key with a tag on its name that one side lacks or holds with another value."""
    before, after = ({key: value for key, value in side.items() if isinstance(key, TaggedValue)}
                     if isinstance(side, dict) else {} for side in (old, new))
    return [str(key) for key in {**before, **after} if before.get(key, _MISSING) != after.get(key, _MISSING)]


def protected_subtree_diff(old_text: str | None, new_text: str, *, allow_aliases: bool = True) -> list[str]:
    """Sorted dotted paths under YAML_PROTECTED_SUBTREES whose value the write adds, removes or changes.

    A protected key whose value is not a mapping on either side (an include) and changes counts
    whole, since what it loads cannot be compared, and so does one written with a label. A key whose
    name carries a tag, at the top or directly under a protected key, counts whatever it says, since
    Home Assistant decides its name when it loads the file. Raises YamlParseError when the new text does
    not parse. Old text that does not parse counts as empty, so every protected key in the new
    text counts as changed.
    """
    new_doc = load_tagged_lenient(new_text, allow_aliases=allow_aliases)
    try:
        old_doc = load_tagged_lenient(old_text) if old_text else None
    except YamlParseError:
        old_doc = None
    new_map = new_doc if isinstance(new_doc, dict) else {}
    old_map = old_doc if isinstance(old_doc, dict) else {}
    changed = _changed_tagged_keys(old_map, new_map)
    for top, children in YAML_PROTECTED_SUBTREES.items():
        new_top, old_top = new_map.get(top, _MISSING), old_map.get(top, _MISSING)
        if _labeled(new_map, top) != _labeled(old_map, top):
            changed.append(top)
            continue
        changed += _changed_tagged_keys(old_top, new_top)
        if new_top != old_top and any(side not in (_MISSING, None) and not isinstance(side, dict)
                                      for side in (new_top, old_top)):
            changed.append(top)
            continue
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
            "define Home Assistant's own authentication, proxy trust, packages, folder access and what "
            "dashboards load, so they cannot be added, removed or changed through this tool. Leave them exactly as they are; "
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


@dataclass(frozen=True)
class WriteReach:
    """The configuration a YAML write changes, by label-stripped configuration.yaml key.

    `before` and `after` map each changed key to its values on that side (one per labeled
    key or per loading route, none where the side lacks the key), includes expanded as Home Assistant loads them and tags as their
    text. `unreadable` is True when an include on the written side could not be read, so it cannot
    be judged. `loads` holds the text of each file the written side includes, None for a missing
    one, `added` those the old side did not include, and `hidden` the values the write adds that
    only Home Assistant can read (yaml_judge.hidden_values).
    """

    before: Mapping[str, list[Any]] = field(default_factory=dict)
    after: Mapping[str, list[Any]] = field(default_factory=dict)
    unreadable: bool = False
    loads: Mapping[str, str | None] = field(default_factory=dict)
    added: tuple[str, ...] = ()
    hidden: tuple[str, ...] = ()

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self.before) | frozenset(self.after)

    @property
    def reviewed(self) -> list[Any]:
        """What an approval of this write is bound to besides the written file's own text."""
        return [sorted(self.keys), dict(self.loads)]


class _Expansion:
    """One side's include expansion: the file budget left, what it loaded and whether anything was unreadable."""

    def __init__(self, config_dir: str) -> None:
        self.base = os.path.realpath(config_dir)
        self.config_dir = config_dir
        self.budget = _EXPAND_FILE_BUDGET
        self.unreadable = False
        self.loaded: dict[str, str | None] = {}

    def file(self, path: str, depth: int, chain: tuple[str, ...]) -> Any:
        """One included file's document, expanded; None when it cannot be read (and unreadable unless missing).

        A missing file loads nothing, as Home Assistant fails that branch; a file a later write
        creates there meets these checks itself.
        """
        real = os.path.realpath(path)
        self.budget -= 1
        if _within(self.base, real) and self._private(real):
            self.unreadable = True
            return None
        rel = os.path.relpath(real, self.base).replace(os.sep, "/")
        if _within(self.base, real) and not os.path.lexists(real):
            self.loaded[rel] = None
            return None
        if (self.budget < 0 or depth > MAX_INCLUDE_DEPTH or real in chain or not _within(self.base, real)
                or is_secrets_file(real) or not os.path.isfile(real) or links_to_secrets_yaml(real, self.base)):
            self.unreadable = True
            return None
        try:
            with open(real, encoding="utf-8") as stream:
                text = stream.read()
            document = load_tagged_lenient(text)
        except (OSError, UnicodeDecodeError, YamlParseError):
            self.unreadable = True
            return None
        self.loaded[rel] = text
        return self.node(document, real, depth, (*chain, real))

    def _private(self, real: str) -> bool:
        """Whether a file is Home Assistant's own storage or an ESPHome device file, which hold credentials.

        Loaded as configuration, its content could end in a state attribute every user sees.
        """
        parts = [part.casefold() for part in os.path.relpath(real, self.base).split(os.sep)]
        return parts[0] == "esphome" or any(part.startswith(".") for part in parts)

    def node(self, node: Any, containing: str, depth: int, chain: tuple[str, ...]) -> Any:
        """`node` with every include replaced by what it loads, flavor by flavor."""
        if isinstance(node, dict):
            return {key: self.node(value, containing, depth, chain) for key, value in node.items()}
        if isinstance(node, list):
            return [self.node(item, containing, depth, chain) for item in node]
        if not isinstance(node, TaggedValue) or node.tag not in INCLUDE_TAGS:
            return node
        resolved = _resolve_include_path(containing, node.value, self.config_dir)
        if resolved is None:
            self.unreadable = True
            return None
        if node.tag == "!include":
            return self.file(resolved, depth + 1, chain)
        if not os.path.isdir(resolved):
            self.unreadable = self.unreadable or os.path.lexists(resolved)
            self.loaded[os.path.relpath(resolved, self.base).replace(os.sep, "/")] = None
            return None
        leaves = [(leaf, self.file(leaf, depth + 1, chain)) for leaf in _iter_dir_files(resolved)]
        if node.tag == "!include_dir_list":
            return [loaded for _leaf, loaded in leaves if loaded is not None]
        if node.tag == "!include_dir_named":
            return {os.path.splitext(os.path.basename(leaf))[0]: loaded for leaf, loaded in leaves}
        if node.tag == "!include_dir_merge_list":
            return [item for _leaf, loaded in leaves if isinstance(loaded, list) for item in loaded]
        return {key: value for _leaf, loaded in leaves if isinstance(loaded, dict) for key, value in loaded.items()}


def write_reach(config_dir: str, target: str, rel: str, old_text: str | None, new_text: str) -> WriteReach:
    """Which configuration keys a write of `new_text` over `old_text` changes, with both sides.

    configuration.yaml is compared key by key. An included file counts under every key that
    loads it, or might (an unreadable branch). Text that does not parse counts as unreadable.
    """
    try:
        new_doc = load_tagged_lenient(new_text)
    except YamlParseError:
        return WriteReach(unreadable=True)
    old_doc = _parsed(old_text)
    old_side, new_side = _Expansion(config_dir), _Expansion(config_dir)
    before: dict[str, list[Any]] = {}
    after: dict[str, list[Any]] = {}
    if rel == CONFIGURATION_YAML:
        containing = os.path.join(config_dir, CONFIGURATION_YAML)
        old_map = old_doc if isinstance(old_doc, dict) else {}
        new_map = new_doc if isinstance(new_doc, dict) else {}
        for key in dict.fromkeys([*old_map, *new_map]):
            old_value, new_value = old_map.get(key), new_map.get(key)
            if key in old_map and key in new_map and old_value == new_value:
                continue
            top = top_key(key)
            # A side without the key has no value for it: a key with nothing under it still sets an integration up.
            for side, values, held, value in ((old_side, before, old_map, old_value), (new_side, after, new_map, new_value)):
                values.setdefault(top, []).extend([side.node(value, containing, 1, (containing,))] if key in held else [])
    elif old_doc != new_doc or old_text is None:
        scan = scan_mount_points(config_dir, target)
        real = os.path.realpath(target)
        old_value = old_side.node(old_doc, real, 1, (real,))
        new_value = new_side.node(new_doc, real, 1, (real,))
        for top in sorted(scan.keys | scan.opaque):
            before[top] = [old_value]
            after[top] = [new_value]
    if not before and not after:
        return WriteReach()
    hidden = hidden_values(new_doc, list(after.values())) - hidden_values(old_doc, list(before.values()))
    return WriteReach(
        judged(before), judged(after), new_side.unreadable, new_side.loaded,
        tuple(sorted(new_side.loaded.keys() - old_side.loaded.keys())), tuple(sorted(hidden)))
