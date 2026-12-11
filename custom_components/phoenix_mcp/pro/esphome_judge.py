"""What a device file change adds that reaches past the device: host code, outside files, Home Assistant.

ESPHome imports an external component's Python when it only validates a file, and runs a library's or
platform's scripts when it builds one, so new code of either kind waits for a person. An include outside
the ESPHome folder is refused, since validation prints what it loads. A device can also publish or drive
Home Assistant entities, which must be the key's own. Only what the new text adds over the old counts.
Files are read for their location only: executor only, no hass.
"""

from __future__ import annotations

from collections import Counter
import os
import re
from typing import Any, NamedTuple

import yaml

from ..esphome_yaml import _SUBSTITUTION_RE, _compose, _keys, _plain, _scalar_entries
from ..policy_engine import is_sensitive_key
from ..yaml_includes import YamlParseError, is_secrets_file
from .review_reasons import COMPUTED_REVIEW, HOME_ACTION_REVIEW, HOST_CODE_REVIEW

_ENTITY_ID_RE = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
# Options that bring in code a person has not seen, whatever holds them: ESPHome runs the first while
# validating, a build runs the rest, and a device's web page runs the js ones in its visitor's browser.
_CODE_KEYS = frozenset({
    "external_components", "dashboard_import", "includes", "includes_c", "libraries", "platformio_options",
    "js_include", "js_url",
})
# The build framework's own code, named by these options of a `framework` block.
_FRAMEWORK_KEYS = frozenset({"source", "platform_version", "components"})
# Options that take the path of a file ESPHome copies into the build.
_PATH_KEYS = frozenset({"includes", "includes_c", "js_include", "css_include"})
_HOME_ACTIONS = frozenset({"homeassistant.action", "homeassistant.service"})
# The Home Assistant platforms that only show an entity; any other one also controls it.
_READING_DOMAINS = frozenset({"sensor", "text_sensor", "binary_sensor"})

OUTSIDE_INCLUDE = (
    "The change includes a file that is not an ordinary file in the ESPHome folder ({names}). ESPHome prints "
    "what it includes when it checks a file, so only files in that folder can be included, never a secrets file or "
    "a hidden one. Approval cannot override this check; nothing was written."
)
HOST_ENVIRONMENT = (
    "The change adds !env_var, which reads the environment of the ESPHome app. Write the value itself or a !secret "
    "reference instead. Approval cannot override this check; nothing was written."
)
HIDDEN_ATTRIBUTE = (
    "The change reads an entity attribute that holds a credential, which a device would show to anyone who can see "
    "it. Approval cannot override this check; nothing was written."
)


class EsphomeJudged(NamedTuple):
    """What a change adds: why it is refused, what a person must review, and the entities it uses.

    `reads` are entities the device shows, `drives` the ones it can control; both as the file names them.
    """

    refusal: str | None = None
    reviewed: tuple[str, ...] = ()
    reads: frozenset[str] = frozenset()
    drives: frozenset[str] = frozenset()


class _Found:
    """What one text holds, each by its content with the file's own substitutions filled in."""

    def __init__(self, text: str) -> None:
        self.root = _compose(text)
        self.substitutions = _scalar_entries(_keys(self.root).get("substitutions"))
        self.reviewed: Counter[tuple[str, str]] = Counter()
        self.includes: Counter[str] = Counter()
        self.environment: Counter[str] = Counter()
        self.credentials: Counter[str] = Counter()
        self.reads: set[str] = set()
        self.drives: set[str] = set()
        self._walk()

    def text(self, value: str) -> str:
        """A scalar with known substitutions filled in; one that stays open is tied to every definition."""
        for _ in range(8):  # a substitution may name another
            filled = _SUBSTITUTION_RE.sub(
                lambda match: self.substitutions.get(match[1] or match[2], match[0]), value)
            if filled == value:
                break
            value = filled
        return f"{value} {sorted(self.substitutions.items())}" if "$" in value else value

    def shape(self, node: Any) -> Any:
        """A node as comparable nested tuples."""
        if isinstance(node, yaml.MappingNode):
            return ("map", node.tag, tuple((self.shape(key), self.shape(value)) for key, value in node.value))
        if isinstance(node, yaml.SequenceNode):
            return ("seq", node.tag, tuple(self.shape(item) for item in node.value))
        return ("scalar", getattr(node, "tag", None), self.text(str(getattr(node, "value", ""))))

    def review(self, reason: str, *nodes: Any) -> None:
        self.reviewed[(reason, repr([self.shape(node) for node in nodes]))] += 1

    def _walk(self) -> None:
        pending: list[tuple[tuple[str, ...], Any]] = [((), self.root)] if self.root is not None else []
        while pending:
            path, node = pending.pop()
            tag = str(getattr(node, "tag", ""))
            if tag.startswith("!include"):
                self._include(node)
            elif tag == "!env_var":
                self.environment[str(getattr(node, "value", ""))] += 1
            if isinstance(node, yaml.SequenceNode):
                pending.extend((path, item) for item in node.value)
            elif isinstance(node, yaml.MappingNode):
                self._platform(path, node)
                for key_node, value in node.value:
                    key = self._key(key_node)
                    self._option(path, key, value)
                    pending.append(((*path, key), value))
                    pending.append((path, key_node))

    def _key(self, node: Any) -> str:
        if not isinstance(node, yaml.ScalarNode):
            return ""
        if node.tag.startswith("!") or "$" in self.text(node.value):
            self.review(COMPUTED_REVIEW, node)
        return self.text(node.value).strip()

    def _include(self, node: Any) -> None:
        target = _keys(node).get("file") if isinstance(node, yaml.MappingNode) else node
        self.includes[self.text(target.value) if isinstance(target, yaml.ScalarNode) else "!include"] += 1

    def _option(self, path: tuple[str, ...], key: str, value: Any) -> None:
        if key in _CODE_KEYS or (key in _FRAMEWORK_KEYS and path[-1:] == ("framework",)):
            self.review(HOST_CODE_REVIEW, value)
        elif key == "packages":
            for entry in self._remote_packages(value):
                self.review(HOST_CODE_REVIEW, entry)
        elif key in _HOME_ACTIONS:
            self.review(HOME_ACTION_REVIEW, value)
            self._entities(value, self.drives)
        if key in _PATH_KEYS:
            for item in value.value if isinstance(value, yaml.SequenceNode) else [value]:
                # A system header in angle brackets is the compiler's own.
                if isinstance(item, yaml.ScalarNode) and item.value and not re.fullmatch(r"<.*>", item.value.strip()):
                    self.includes[self.text(item.value)] += 1

    def _remote_packages(self, node: Any) -> list[Any]:
        """The packages that are neither an include nor written out in the file itself."""
        if isinstance(node, yaml.SequenceNode):
            entries = list(node.value)
        elif isinstance(node, yaml.MappingNode) and not node.tag.startswith("!") and "url" not in _keys(node):
            entries = [value for _key, value in node.value]
        else:
            entries = [node]
        return [entry for entry in entries if not entry.tag.startswith("!include") and (
            (isinstance(entry, yaml.ScalarNode) and bool(entry.value))
            or (isinstance(entry, yaml.MappingNode) and "url" in _keys(entry)))]

    def _platform(self, path: tuple[str, ...], node: yaml.MappingNode) -> None:
        """A component entry that takes its state from a Home Assistant entity."""
        fields = _keys(node)
        if "entity_id" not in fields or self.text(_plain(fields.get("platform"))) != "homeassistant":
            return
        self._entities(fields["entity_id"], self.reads if path[:1] and path[0] in _READING_DOMAINS else self.drives)
        attribute = fields.get("attribute")
        if isinstance(attribute, yaml.ScalarNode):
            name = self.text(attribute.value)
            if attribute.tag.startswith("!") or "$" in name:
                self.review(COMPUTED_REVIEW, attribute)
            elif is_sensitive_key(name):
                self.credentials[name] += 1

    def _entities(self, node: Any, into: set[str]) -> None:
        """Add each entity a node names; one ESPHome only settles later waits for a person."""
        pending = [node]
        while pending:
            current = pending.pop()
            if isinstance(current, yaml.MappingNode):
                for key, value in current.value:
                    if not (isinstance(key, yaml.ScalarNode) and key.value in ("action", "service")):
                        pending.append(value)
            elif isinstance(current, yaml.SequenceNode):
                pending.extend(current.value)
            elif isinstance(current, yaml.ScalarNode):
                text = self.text(current.value)
                if current.tag.startswith("!") or "$" in text:
                    self.review(COMPUTED_REVIEW, current)
                else:
                    into.update(piece for part in text.split(",")
                                if _ENTITY_ID_RE.fullmatch(piece := part.strip().lower())
                                and not all(word.isdecimal() for word in piece.split(".")))


def _inside(root: str, folder: str, name: str) -> bool:
    """Whether an include names an ordinary file or folder in the ESPHome folder."""
    if "$" in name or "\0" in name:
        return False
    base = os.path.realpath(root)
    real = os.path.realpath(os.path.join(folder, name.strip()))
    if real != base and not real.startswith(base + os.sep):
        return False
    parts = os.path.relpath(real, base).split(os.sep)
    return not any(part.startswith(".") and part != "." for part in parts) and not is_secrets_file(real)


def esphome_judge(root: str, rel: str, before: str | None, after: str) -> EsphomeJudged:
    """Judge what `after` adds to the device file `rel` in the ESPHome folder `root`.

    Text on disk that does not parse counts as empty. Raises YamlParseError or RecursionError when the
    new text cannot be read.
    """
    new = _Found(after)
    try:
        old = _Found(before or "")
    except (YamlParseError, RecursionError):
        old = _Found("")
    folder = os.path.dirname(os.path.join(root, rel))
    outside = sorted(name for name in new.includes - old.includes if not _inside(root, folder, name))
    refusal = None
    if outside:
        refusal = OUTSIDE_INCLUDE.format(names=", ".join(name[:80] for name in outside[:10]))
    elif new.environment - old.environment:
        refusal = HOST_ENVIRONMENT
    elif new.credentials - old.credentials:
        refusal = HIDDEN_ATTRIBUTE
    return EsphomeJudged(
        refusal, tuple(sorted({reason for reason, _content in new.reviewed - old.reviewed})),
        frozenset(new.reads - old.reads - new.drives), frozenset(new.drives - old.drives))
