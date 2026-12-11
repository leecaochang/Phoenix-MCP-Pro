"""What the configuration a YAML write adds names, picks, runs and hides, for yaml_files to judge.

Any field of any integration can name an entity, so values are read rather than a list of integrations.
Home Assistant settles some values only when it loads a file (a tag on a key, !env_var), and those are
reported as hidden. Callers compare both sides of a write: what the configuration already held is not new.
Pure functions over parsed YAML; no hass.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
import json
import re
from typing import Any, NamedTuple

from jinja2 import Environment, TemplateSyntaxError, nodes
from jinja2.defaults import DEFAULT_FILTERS, DEFAULT_TESTS

from ..automation_refs import AutomationConfigError, authored_steps, call_name
from ..const import (
    HELPER_TEMPLATE_PURE_FILTERS, HELPER_TEMPLATE_PURE_FUNCTIONS, HELPER_TEMPLATE_PURE_TESTS,
    HELPER_TEMPLATE_STATE_FUNCTIONS,
)
from ..template_scope import HelperScopeError, is_template, template_entities
from ..yaml_includes import TaggedValue
from .review_reasons import PATTERN_REVIEW, QUERY_REVIEW, SECRET_REVIEW, TEMPLATE_REVIEW

_ENTITY_ID_RE = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
# An entity can also be named by its registry ID.
_REGISTRY_ID_RE = re.compile(r"[0-9a-f]{32}")
_PATTERN_RE = re.compile(r"(?=.*[*?])[A-Za-z0-9_*?]+\.[A-Za-z0-9_*?]+")
_TAG_TEXT_RE = re.compile(r"!(secret|env_var|input)\b")
_PIECE_RE = re.compile(r"[,|]")

# Fields whose plain text is a label, a type or a name of the entity being made, never an entity it uses. The
# calls behind action and service are judged as steps.
_NOT_A_REFERENCE = frozenset({
    "action", "service", "service_template", "trigger", "condition", "platform", "event", "event_type",
    "name", "alias", "friendly_name", "description", "unique_id", "object_id", "default_entity_id", "icon",
})
_SELECTOR_FIELDS = frozenset({"area_id", "device_id", "floor_id", "label_id"})
# Fields that hold an entity, where a value kept in secrets.yaml would hide which one.
_ENTITY_FIELDS = frozenset({
    "entity", "entities", "entity_ids", "heater", "cooler", "target_sensor", "source", "sources", "children", "zone",
})
# These only choose what Home Assistant itself keeps and shows, so a pattern in them publishes nothing.
_HISTORY_KEYS = frozenset({"recorder", "logbook", "history"})

# Values a template is handed by the integration that runs it: plain data, not a lookup.
_TEMPLATE_DATA = frozenset({
    "value", "value_json", "this", "trigger", "response", "payload", "topic", "code", "brightness", "red", "green",
    "blue", "white", "warm_white", "cold_white", "hs", "hue", "sat", "xy", "rgb", "rgbw", "rgbww", "color_mode",
    "color_temp", "color_temp_kelvin", "effect", "transition", "flash", "position", "tilt", "tilt_position",
    "percentage", "preset_mode", "oscillating", "direction", "temperature", "humidity", "volume_level", "wait", "repeat",
})
_JINJA_FUNCTIONS = frozenset({"range", "dict", "namespace", "cycler", "joiner", "loop", "zip", "set", "tuple"})
_PLAIN_FILTERS = HELPER_TEMPLATE_PURE_FILTERS | frozenset(DEFAULT_FILTERS) | {
    "timestamp_custom", "timestamp_local", "timestamp_utc", "as_timestamp", "as_datetime", "as_local", "slugify",
    "ordinal", "multiply", "add", "base64_encode", "base64_decode", "from_hex", "bitwise_and", "bitwise_or",
    "bitwise_xor", "pack", "unpack", "urlencode", "version", "contains", "flatten", "md5", "sha1", "sha256", "sha512",
}
_PLAIN_TESTS = HELPER_TEMPLATE_PURE_TESTS | frozenset(DEFAULT_TESTS)
# A longer template counts as unreadable rather than being parsed on the event loop.
_TEMPLATE_MAX_CHARS = 32_768

# State attributes Phoenix's own checks read to learn what an entity is or reaches: a group's members, a
# stored item's ID. A customization replaces them in the state, so it may not set one.
_TRUSTED_ATTRIBUTES = frozenset({"entity_id", "group_entities", "id", "restored", "supported_features"})
_CUSTOMIZE_SECTIONS = ("customize", "customize_domain", "customize_glob")

# Home Assistant's core configuration as the homeassistant key spells it. set_core_config always waits for
# a person, so a write that sets the same values as YAML does too; the addresses count with them.
CORE_SETTINGS = frozenset({
    "name", "latitude", "longitude", "elevation", "radius", "time_zone", "country", "currency", "language",
    "unit_system", "internal_url", "external_url",
})

# Integrations that hand every entity's state to another system, or every device's control, unless a filter
# says otherwise. Such a key names nothing a scope or guardrail check could judge, so a person reads it.
# tests/pro/test_yaml_write.py finds them in Home Assistant.
SHARING_KEYS = frozenset({
    "alexa", "apache_kafka", "azure_data_explorer", "azure_event_hub", "cloud", "emulated_hue", "google_assistant",
    "google_pubsub", "graphite", "homekit", "influxdb", "mqtt_eventstream", "mqtt_statestream", "prometheus",
    "splunk", "statsd", "zabbix",
})


def hidden_values(*documents: Any) -> Counter[str]:
    """How often each value only Home Assistant can read appears in parsed YAML, by how it is written.

    That is any tag on a mapping key, !env_var, and the YAML types a check cannot walk (!!set, !!omap,
    !!pairs, !!binary).
    """
    found: Counter[str] = Counter()
    pending = list(documents)
    while pending:
        node = pending.pop()
        if isinstance(node, TaggedValue):
            if node.tag == "!env_var":
                found[str(node)] += 1
        elif isinstance(node, Mapping):
            for key, value in node.items():
                if isinstance(key, TaggedValue):
                    found[f"{key}:"] += 1
                elif key != str(key) and str(key) in node:
                    found[f"{key!r}:"] += 1  # 1 and "1" are two keys here and one in judged()
                pending.append(value)
        elif isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, (set, frozenset, tuple, bytes)):
            found[f"!!{type(node).__name__} {node!r}"] += 1
            if not isinstance(node, bytes):
                pending.extend(node)
    return found


def judged(node: Any) -> Any:
    """Parsed YAML as plain JSON shapes, each tag as its text, as the core's step readers expect it."""
    if isinstance(node, Mapping):
        return {str(key): judged(value) for key, value in node.items()}
    if isinstance(node, (list, tuple, set, frozenset)):
        return [judged(item) for item in node]
    if node is None or isinstance(node, (str, bool, int, float)):
        return node
    return str(node)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _parts(values: list[Any]) -> dict[str, Any]:
    """The entries of a key's values, by content: each list item, each pair of a mapping, or the value itself."""
    parts: dict[str, Any] = {}
    for value in values:
        items = value if isinstance(value, list) else [
            {key: item} for key, item in value.items()] if isinstance(value, dict) else [value]
        parts.update((_canonical(item), item) for item in items)
    return parts


def changed_parts(before: list[Any], after: list[Any]) -> tuple[list[Any], list[Any]]:
    """(entries only the old side holds, entries only the new side holds) of one configuration key."""
    old, new = _parts(before), _parts(after)
    return ([part for name, part in old.items() if name not in new],
            [part for name, part in new.items() if name not in old])


def runs_actions(top: str, part: Any) -> bool:
    """Whether an entry of a configuration key calls an action, acts on a device or starts a scene.

    True when it cannot be read. A call name without a domain, as a notify group lists its members, is the
    integration's own, and a template entry with an action block counts even while the block is empty.
    """
    if top == "template" and isinstance(part, dict) and ("action" in part or "actions" in part):
        return True
    try:
        steps = authored_steps(part)
    except AutomationConfigError:
        return True
    return bool(steps.device_actions or steps.scenes or steps.unread
                or any("." in (name := call_name(call)) or name.startswith("!") or is_template(name)
                       for call in steps.calls))


def scene_configs(values: list[Any]) -> list[dict]:
    """Every scene in the scene key's values, the ones inside a platform entry included."""
    found: list[dict] = []
    for value in values:
        for item in value if isinstance(value, list) else [value]:
            if not isinstance(item, dict):
                continue
            states = item.get("states")
            if "platform" in item and states is not None:
                found += [scene for scene in (states if isinstance(states, list) else [states]) if isinstance(scene, dict)]
            else:
                found.append(item)
    return found


def trusted_customizations(values: list[Any]) -> set[str]:
    """Each customization, by content, that sets an attribute the checks trust or has a shape they cannot read."""
    found: set[str] = set()
    for value in values:
        for section in _CUSTOMIZE_SECTIONS if isinstance(value, dict) else ():
            entries = value.get(section)
            if entries is None:
                continue
            if not isinstance(entries, dict):
                found.add(_canonical([section, entries]))
                continue
            for target, attributes in entries.items():
                if attributes is None:
                    continue
                if not isinstance(attributes, dict):
                    found.add(_canonical([section, target, attributes]))
                    continue
                found.update(_canonical([section, target, name, setting]) for name, setting in attributes.items()
                             if name.strip().lower() in _TRUSTED_ATTRIBUTES)
    return found


def changed_core_settings(before: list[Any], after: list[Any]) -> list[str]:
    """The core settings the homeassistant key adds, changes or removes between two sides."""
    def settings(values: list[Any], name: str) -> list[Any]:
        return [value[name] for value in values if isinstance(value, dict) and name in value]
    return sorted(name for name in CORE_SETTINGS
                  if _canonical(settings(before, name)) != _canonical(settings(after, name)))


def shares_home(before: Mapping[str, list[Any]], after: Mapping[str, list[Any]]) -> list[str]:
    """The keys a write adds or changes that share the home with another system; a removed key shares nothing.

    The Recorder counts when its database address changes: the whole history goes there.
    """
    def ordered(values: list[Any]) -> list[str]:
        return sorted(map(_canonical, values))

    def addresses(side: Mapping[str, list[Any]]) -> list[Any]:
        return [value["db_url"] for value in side.get("recorder", []) if isinstance(value, dict) and "db_url" in value]

    found = {key for key in SHARING_KEYS if after.get(key) and ordered(after[key]) != ordered(before.get(key, []))}
    if addresses(after) and ordered(addresses(after)) != ordered(addresses(before)):
        found.add("recorder")
    return sorted(found)


class Named(NamedTuple):
    """What some configuration names, each with the field that names it.

    `used` are entity-shaped words an integration can drive or watch, `read` the entities its templates
    read, `selected` its (kind, ID) selectors, and `unknown` (reason, content) of what cannot be named.
    """

    used: frozenset[tuple[str, str]]
    read: frozenset[tuple[str, str]]
    selected: frozenset[tuple[str, str]]
    unknown: frozenset[tuple[str, str]]


def _loose_template(source: str, data: frozenset[str]) -> tuple[set[str], bool]:
    """(entities a template names literally, whether the rest only works on data the template is handed)."""
    if len(source) > _TEMPLATE_MAX_CHARS:
        return set(), False
    try:
        tree = Environment().parse(source)
        constants = {node.value.strip().lower() for node in tree.find_all(nodes.Const) if isinstance(node.value, str)}
        named = {text for text in constants if _ENTITY_ID_RE.fullmatch(text)}
        for node in tree.find_all(nodes.Getattr):
            inner = node.node
            if isinstance(inner, nodes.Getattr) and isinstance(inner.node, nodes.Name) and inner.node.name == "states":
                named.add(f"{inner.attr}.{node.attr}".lower())
        names = list(tree.find_all(nodes.Name))
        known = (data | HELPER_TEMPLATE_PURE_FUNCTIONS | _JINJA_FUNCTIONS
                 | {node.name for node in names if node.ctx != "load"}
                 | {node.name for node in tree.find_all(nodes.Macro)}) - HELPER_TEMPLATE_STATE_FUNCTIONS - {"states"}
        plain = (next(tree.find_all((nodes.Include, nodes.Import, nodes.FromImport, nodes.Extends)), None) is None
                 and all(node.name in known for node in names if node.ctx == "load")
                 and all(node.name in _PLAIN_FILTERS for node in tree.find_all(nodes.Filter))
                 and all(node.name in _PLAIN_TESTS for node in tree.find_all(nodes.Test)))
    except (TemplateSyntaxError, RecursionError, ValueError, OverflowError):
        return set(), False
    return named, plain


def template_names(source: str, data: frozenset[str] = frozenset()) -> tuple[set[str], bool]:
    """(the entities a template reads, whether those are all of them)."""
    try:
        return template_entities(source, _TEMPLATE_DATA | data), True
    except HelperScopeError:
        return _loose_template(source, _TEMPLATE_DATA | data)


def _own_variables(part: Any) -> frozenset[str]:
    """The names a part's own variables blocks define for its templates."""
    found: set[str] = set()
    pending = [part]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            for key, value in node.items():
                if key in ("variables", "trigger_variables") and isinstance(value, dict):
                    found.update(value)
                pending.append(value)
    return frozenset(found)


def named_in(top: str, parts: list[Any]) -> Named:
    """What entries of one configuration key name, whatever field or integration names it."""
    used: set[tuple[str, str]] = set()
    read: set[tuple[str, str]] = set()
    selected: set[tuple[str, str]] = set()
    unknown: set[tuple[str, str]] = set()

    def text(field: str, value: str, data: frozenset[str]) -> None:
        if is_template(value):
            names, whole = template_names(value, data)
            read.update((field, name) for name in names)
            if not whole:
                unknown.add((TEMPLATE_REVIEW, f"{field}: {value}"))
            return
        if _TAG_TEXT_RE.match(value):
            if field in _ENTITY_FIELDS or field in _SELECTOR_FIELDS or field.endswith("entity_id"):
                unknown.add((SECRET_REVIEW, f"{field}: {value}"))
            return
        if field in _SELECTOR_FIELDS:
            selected.add((field, value.strip()))
        if field in _NOT_A_REFERENCE:
            return
        for piece in (piece.strip() for piece in _PIECE_RE.split(value)):
            lowered = piece.lower()
            if _REGISTRY_ID_RE.fullmatch(piece) or (
                    _ENTITY_ID_RE.fullmatch(lowered) and not all(word.isdecimal() for word in lowered.split("."))):
                used.add((field, lowered))
            elif _PATTERN_RE.fullmatch(piece) and top not in _HISTORY_KEYS:
                unknown.add((PATTERN_REVIEW, f"{field}: {value}"))

    for part in parts:
        data = _own_variables(part)
        pending: list[tuple[str, Any, bool]] = [(top, part, top == "sql")]
        while pending:
            field, node, queries = pending.pop()
            if isinstance(node, dict):
                queries = queries or node.get("platform") == "sql"
                for key, value in node.items():
                    text(field, key, data)
                    if top not in _HISTORY_KEYS and value not in (None, [], {}) and (
                            key.endswith(("domains", "entity_globs")) or key in _CUSTOMIZE_SECTIONS[1:]):
                        unknown.add((PATTERN_REVIEW, f"{key}: {_canonical(value)}"))
                    if queries and key == "query":
                        unknown.add((QUERY_REVIEW, _canonical(value)))
                    pending.append((key, value, queries))
            elif isinstance(node, list):
                pending.extend((field, item, queries) for item in node)
            elif isinstance(node, str):
                text(field, node, data)
    return Named(frozenset(used), frozenset(read), frozenset(selected), frozenset(unknown))
