"""Splice a device file an agent wrote from its masked view back onto the file on disk.

get_esphome_yaml shows a device file with credentials masked and the entity IDs the key cannot
read hidden. An agent writes the whole file back from that view. Every line it kept as shown is
replaced by the same line on disk, which restores whatever the mask hid on it; a whole masked
value it kept inside a changed line is restored by its path. What the agent wrote itself is held
to the credential rules: no masked placeholder left in it, no credential written inline (a
!secret reference, or !phoenix_generate for a new one Phoenix creates as the file is written),
no !secret name the ESPHome secrets.yaml lacks, and no masked value moved to another place.
Nothing here touches Home Assistant: executor only.
"""

from __future__ import annotations

import base64
import difflib
import re
import secrets as secrets_module
from collections.abc import Callable, Collection, Mapping
from typing import NamedTuple

import yaml

from ..const import REDACTION_PLACEHOLDER_RE
from ..esphome_yaml import (
    PackageSource,
    _compose,
    _device_secret_key,
    _device_secret_path,
    _KEY_SEGMENT,
    _node_span,
    _normalized_path,
    _scan_scalars,
    _secret_spans,
    _walk,
    placeholder_for,
)
from ..yaml_includes import YamlParseError

# Write-time marker for a credential an agent must never choose: Phoenix generates the value as
# the file is written, so it exists only on disk and every later read masks it.
ESPHOME_GENERATE_TAG = "!phoenix_generate"

# Only the device's own API and OTA credentials are generated. Any other credential (Wi-Fi, MQTT, a
# web server login) has to match what another system expects: a random Wi-Fi one would take this
# device, and every device sharing the secret, off the network until it is reflashed over a cable.
_ESPHOME_GENERATE_SECTIONS: frozenset[str] = frozenset({"api", "ota"})
# ESPHome accepts exactly 32 base64-encoded bytes at these paths.
_ESPHOME_KEY_PATHS: frozenset[tuple[str, ...]] = frozenset({
    ("api", "encryption", "key"),
    ("ota", "encryption", "key"),
    ("ota", "[]", "encryption", "key"),
})
_ESPHOME_PLACEHOLDER_RE = re.compile(r"__PHOENIX_REDACTED__.*?__", re.S)
_ESPHOME_WHOLE_PLACEHOLDER_RE = re.compile(r"__PHOENIX_REDACTED__.*__", re.S)
# Lines end at CRLF, CR or LF, as YAML reads them.
_ESPHOME_LINE_SPLIT_RE = re.compile(r"(?<=\n)|(?<=\r)(?!\n)")
_ESPHOME_TERMINATOR_RE = re.compile(r"(\r\n|\r|\n)$")

_ESPHOME_FIX = "Use a !secret reference (the key must exist in the ESPHome secrets.yaml, see defined_secrets)"


class EsphomeWriteRefused(Exception):
    """A device file write that cannot go ahead; the message is safe to show the agent."""


class EsphomeShownUnit(NamedTuple):
    """One line of the file as get_esphome_yaml showed it, or several where a masked value spans lines."""

    shown: str
    raw: str


class EsphomeShownFile(NamedTuple):
    """A device file on disk, as its masked view maps back onto it."""

    raw: str
    units: tuple[EsphomeShownUnit, ...]
    # A whole masked value as shown, with its path in the file and its text on disk. None marks a
    # placeholder shown at more than one place, which cannot be restored by its text.
    placeholders: Mapping[str, tuple[str, str] | None]
    # (path, text on disk) of every credential span the mask hides.
    credentials: frozenset[tuple[str, str]]
    # Paths, as the mask names them, of every whole credential on disk.
    credential_paths: frozenset[str]
    # Paths, with every key named, of every whole credential on disk.
    credential_nodes: frozenset[str]


class EsphomeSegment(NamedTuple):
    """A piece of the text to write and where it came from: kept, agent, restored or generated."""

    text: str
    kind: str
    line: int


def esphome_split_lines(text: str) -> list[str]:
    """Lines with their terminators; the last one may have none."""
    return [line for line in _ESPHOME_LINE_SPLIT_RE.split(text) if line]


def _esphome_without_terminator(line: str) -> str:
    return _ESPHOME_TERMINATOR_RE.sub("", line)


def _esphome_terminator(line: str) -> str:
    match = _ESPHOME_TERMINATOR_RE.search(line)
    return match.group(1) if match else ""


def _esphome_node_paths(text: str, root: object, hidden: bool) -> dict[tuple[int, int], tuple[str, tuple[str, ...]]]:
    """Each scalar's source span mapped to its path; with `hidden`, keys are hidden as the mask hides them."""
    if root is None:
        return {}
    walk = _walk(root, (), _device_secret_key) if hidden else _walk(root, ())
    return {_node_span(text, node): (dotted, path) for dotted, path, node in walk}


def esphome_shown_file(
    raw: str, secret_values: Collection[str], packages: PackageSource | None, hide: Callable[[str], str],
) -> EsphomeShownFile:
    """Map a device file's masked view back onto its text, unit by unit.

    `hide` replaces the entity IDs the reading key cannot see, as get_esphome_yaml does. Raises
    YamlParseError for a file that does not parse, whose credentials cannot be located.
    """
    spans = _secret_spans(raw, secret_values, packages)
    root = _compose(raw)
    node_paths = _esphome_node_paths(raw, root, True)
    plain_paths = _esphome_node_paths(raw, root, False)
    pieces: list[tuple[str, str]] = []
    placeholders: dict[str, tuple[str, str] | None] = {}
    credentials: set[tuple[str, str]] = set()
    credential_paths: set[str] = set()
    credential_nodes: set[str] = set()
    cursor = 0
    # The order and overlap rule of the mask's own splice, so the pieces are what it showed.
    for start, end, dotted, replacement in sorted(spans, key=lambda span: (span[0], span[3] is not None)):
        if start < cursor:
            continue
        pieces.append((raw[cursor:start], raw[cursor:start]))
        original = raw[start:end]
        if replacement is None:
            shown = placeholder_for(dotted)
            pieces.append((original, shown))
            key = hide(shown)
            placeholders[key] = None if key in placeholders else (node_paths.get((start, end), (dotted,))[0], original)
            credential_paths.add(dotted)
            credential_nodes.add(plain_paths.get((start, end), (dotted,))[0])
        else:
            pieces.append((original, replacement))
        if dotted:
            credentials.add((dotted, original))
        cursor = end
    pieces.append((raw[cursor:], raw[cursor:]))

    units: list[EsphomeShownUnit] = []
    shown_buffer: list[str] = []
    raw_buffer: list[str] = []
    for original, shown in pieces:
        if original is shown or original == shown:
            for line in esphome_split_lines(original):
                shown_buffer.append(line)
                raw_buffer.append(line)
                if _esphome_terminator(line):
                    units.append(EsphomeShownUnit(hide("".join(shown_buffer)), "".join(raw_buffer)))
                    shown_buffer, raw_buffer = [], []
        else:
            shown_buffer.append(shown)
            raw_buffer.append(original)
    if shown_buffer or raw_buffer:
        units.append(EsphomeShownUnit(hide("".join(shown_buffer)), "".join(raw_buffer)))
    return EsphomeShownFile(raw, tuple(units), placeholders, frozenset(credentials),
                            frozenset(credential_paths), frozenset(credential_nodes))


def _esphome_kept_lines(shown: EsphomeShownFile, new_lines: list[str]) -> list[EsphomeSegment]:
    """The new text as segments: each unit the agent kept as shown becomes the text on disk."""
    shown_lines: list[str] = []
    starts: dict[int, tuple[int, int]] = {}
    for index, shown_unit in enumerate(shown.units):
        lines = esphome_split_lines(shown_unit.shown) or [""]
        starts[len(shown_lines)] = (index, len(lines))
        shown_lines.extend(lines)
    matcher = difflib.SequenceMatcher(
        None, [_esphome_without_terminator(line) for line in shown_lines],
        [_esphome_without_terminator(line) for line in new_lines], autojunk=False)
    matched: dict[int, int] = {}
    for tag, first, end, new_first, _new_end in matcher.get_opcodes():
        if tag == "equal":
            matched.update({new_first + offset: first + offset for offset in range(end - first)})
    segments: list[EsphomeSegment] = []
    position = 0
    while position < len(new_lines):
        start = matched.get(position)
        found = starts.get(start) if start is not None else None
        if start is not None and found is not None and all(
                matched.get(position + offset) == start + offset for offset in range(found[1])):
            original = shown.units[found[0]].raw
            ending = _esphome_terminator(new_lines[position + found[1] - 1])
            # The agent's line ending, so a file read with CRLF and written with LF stays uniform.
            text = _esphome_without_terminator(original) + ending if ending or _esphome_terminator(original) \
                else original
            segments.append(EsphomeSegment(text, "kept", position + 1))
            position += found[1]
            continue
        segments.append(EsphomeSegment(new_lines[position], "agent", position + 1))
        position += 1
    return segments


def _esphome_line_at(segments: list[EsphomeSegment], offset: int) -> int:
    """The agent's line number of an offset in the joined segments."""
    cursor = 0
    for segment in segments:
        if offset < cursor + len(segment.text):
            return segment.line
        cursor += len(segment.text)
    return segments[-1].line if segments else 1


def _esphome_kinds(segments: list[EsphomeSegment], start: int, end: int) -> set[str]:
    """The kinds of segment a span of the joined text touches."""
    kinds: set[str] = set()
    cursor = 0
    for segment in segments:
        following = cursor + len(segment.text)
        if following > start and cursor < max(end, start + 1):
            kinds.add(segment.kind)
        cursor = following
    return kinds


def _esphome_generated(path: tuple[str, ...]) -> str:
    """Fresh randomness for one credential path, double-quoted so it cannot change the document's shape."""
    if _normalized_path(path) in _ESPHOME_KEY_PATHS:
        value = base64.b64encode(secrets_module.token_bytes(32)).decode("ascii")
    else:
        value = secrets_module.token_urlsafe(24)
    return f'"{value}"'


def _esphome_generate_refusal(line: int, path: tuple[str, ...], node_path: str, shown: EsphomeShownFile) -> str | None:
    """Why a !phoenix_generate request cannot be honored, or None."""
    if not _device_secret_path(path):
        return (f"Line {line} is not a credential field, so there is nothing to generate there. "
                f"{ESPHOME_GENERATE_TAG} is only for API and OTA credentials, such as an API encryption key or an "
                "OTA password.")
    if not path or path[0] not in _ESPHOME_GENERATE_SECTIONS:
        return (f"Line {line} asks for a generated value outside the api and ota sections. Phoenix generates only "
                "API and OTA credentials: any other credential, such as a Wi-Fi or MQTT password, must match what "
                "the network or another system expects, and a random Wi-Fi one would take this device off the "
                f"network. {_ESPHOME_FIX}.")
    if node_path in shown.credential_nodes:
        return (f"Line {line} already holds a credential, and generating a new one would change the value the "
                "device is running: it can be left unreachable until it is reflashed over a cable, and Home "
                "Assistant would need the new key before it could reconnect. Keep the masked value as shown.")
    return None


def _esphome_agent_nodes(
    text: str, segments: list[EsphomeSegment], shown: EsphomeShownFile, secret_keys: Collection[str] | None,
) -> list[tuple[int, int, str, str]]:
    """Replacements for what the agent wrote: placeholders restored by path, generated values.

    Raises EsphomeWriteRefused for a placeholder with no value or a moved one, a generate request
    that cannot be honored, and a !secret name secrets.yaml does not define.
    """
    root = _compose(text)
    if root is None:
        return []
    replacements: dict[tuple[int, int], tuple[str, str]] = {}
    try:
        nodes = list(_walk(root, (), _device_secret_key))
        # A credential written with no value is its own key's value to the mask, so generation
        # reads the keys by name.
        plain = _esphome_node_paths(text, root, False)
    except RecursionError as err:
        raise EsphomeWriteRefused("The content is nested too deeply to check.") from err
    for node_path, _hidden_path, node in nodes:
        start, end = _node_span(text, node)
        if "agent" not in _esphome_kinds(segments, start, end) or (start, end) in replacements:
            continue
        line = _esphome_line_at(segments, start)
        if node.tag == ESPHOME_GENERATE_TAG:
            named, path = plain.get((start, end), (node_path, (_KEY_SEGMENT,)))
            if path[-1:] == (_KEY_SEGMENT,):
                raise EsphomeWriteRefused(f"Line {line} puts {ESPHOME_GENERATE_TAG} on a key; it fills a value.")
            if refusal := _esphome_generate_refusal(line, path, named, shown):
                raise EsphomeWriteRefused(refusal)
            replacements[(start, end)] = (_esphome_generated(path), "generated")
            continue
        if node.tag == "!secret":
            name = str(node.value).strip()
            if secret_keys is not None and name and name not in secret_keys:
                raise EsphomeWriteRefused(
                    f"Line {line} refers to a secret that the ESPHome secrets.yaml does not define. Ask the "
                    "operator to add it there first (with the value that is currently inline, if any), then retry.")
            continue
        value = node.value.strip() if isinstance(node.value, str) else ""
        if not _ESPHOME_WHOLE_PLACEHOLDER_RE.fullmatch(value):
            continue
        if value not in shown.placeholders:
            raise EsphomeWriteRefused(
                f"Line {line} holds a masked placeholder with no masked value on disk to restore. A placeholder "
                f"can only stay where get_esphome_yaml showed it. In new content, {_ESPHOME_FIX[0].lower()}"
                f"{_ESPHOME_FIX[1:]}, or {ESPHOME_GENERATE_TAG} for a new credential.")
        found = shown.placeholders[value]
        if found is None or found[0] != node_path:
            raise EsphomeWriteRefused(
                f"Line {line} moves a masked value to another place. A masked value cannot be copied or moved; "
                "leave each placeholder under the key where get_esphome_yaml showed it.")
        replacements[(start, end)] = (found[1], "restored")
    return [(start, end, text_, kind) for (start, end), (text_, kind) in sorted(replacements.items())]


def _esphome_apply(segments: list[EsphomeSegment], replacements: list[tuple[int, int, str, str]]) -> list[EsphomeSegment]:
    """Segments with each replacement spliced in as its own segment."""
    out: list[EsphomeSegment] = []
    cursor = 0
    pending = list(replacements)
    for segment in segments:
        following = cursor + len(segment.text)
        local = 0
        while pending and pending[0][0] < following:
            start, end, text, kind = pending[0]
            if end > following:
                # A replacement spanning segments takes the rest of each segment it covers.
                out.append(EsphomeSegment(segment.text[local:start - cursor], segment.kind, segment.line))
                out.append(EsphomeSegment(text, kind, segment.line))
                pending[0] = (following, end, "", kind)
                local = len(segment.text)
                break
            out.append(EsphomeSegment(segment.text[local:start - cursor], segment.kind, segment.line))
            if text or start < end:
                out.append(EsphomeSegment(text, kind, segment.line))
            local = end - cursor
            pending.pop(0)
        out.append(EsphomeSegment(segment.text[local:], segment.kind, segment.line))
        cursor = following
    return [segment for segment in out if segment.text]


_ESPHOME_EXPRESSION_RE = re.compile(r"\$\{([^{}]{1,512})\}")


def _esphome_computed_secret(text: str) -> str | None:
    """A substitution holding a !secret that an expression computes with, rather than names alone."""
    root = _compose(text)
    if not isinstance(root, yaml.MappingNode):
        return None
    held = {key.value for name, block in root.value
            if isinstance(name, yaml.ScalarNode) and name.value == "substitutions" and isinstance(block, yaml.MappingNode)
            for key, value in block.value if isinstance(key, yaml.ScalarNode) and value.tag == "!secret"}
    if not held:
        return None
    for match in _ESPHOME_EXPRESSION_RE.finditer(text):
        expression = match[1].strip()
        if not expression.isidentifier():
            for word in re.findall(r"[A-Za-z_]\w*", expression):
                if word in held:
                    return word
    return None


def _esphome_check_credentials(
    text: str, segments: list[EsphomeSegment], shown: EsphomeShownFile, secret_values: Collection[str],
    packages: PackageSource | None, restoring: bool,
) -> None:
    """Refuse a credential the agent wrote inline or fed to an expression, or a masked one that ended up
    somewhere else."""
    if not restoring and (name := _esphome_computed_secret(text)) is not None:
        raise EsphomeWriteRefused(
            f"An expression uses the substitution {name}, which stands for a !secret. ESPHome would print the "
            "computed value where it masks the secret itself, so use ${" + name + "} alone, under the option that "
            "takes the credential.")
    scan = _scan_scalars(text, _device_secret_path, _device_secret_key, secret_values, packages)
    for start, end, dotted, replacement in scan.spans:
        if not dotted:
            continue
        kinds = _esphome_kinds(segments, start, end)
        line = _esphome_line_at(segments, start)
        if kinds == {"generated"} or restoring:
            continue
        if "agent" in kinds:
            if replacement is None and dotted in shown.credential_paths:
                raise EsphomeWriteRefused(
                    f"Line {line} changes a masked credential to a new value, which is refused: {_ESPHOME_FIX} "
                    "and set the value there instead. Changing an API encryption key or OTA password in place "
                    "can also leave the device unreachable until it is reflashed over a cable.")
            raise EsphomeWriteRefused(
                f"Line {line} writes a credential inline, which is refused. {_ESPHOME_FIX}, or write "
                f"{ESPHOME_GENERATE_TAG} for a new API or OTA credential Phoenix creates for you.")
        if (dotted, text[start:end]) not in shown.credentials:
            raise EsphomeWriteRefused(
                f"Line {line} leaves a masked value somewhere other than where get_esphome_yaml showed it. Keep "
                "masked lines under their original keys and in their original order.")


def esphome_splice_text(
    new_text: str, shown: EsphomeShownFile, secret_values: Collection[str], secret_keys: Collection[str] | None,
    packages: PackageSource | None, *, restoring: bool = False,
) -> str:
    """Return the text to write: the agent's content with every masked value restored from disk.

    `restoring` is the administrator's version restore, which re-applies text Phoenix recorded
    raw: it waives the inline-credential and moved-value refusals but keeps the placeholder and
    !secret rules. Raises EsphomeWriteRefused with a message for the agent.
    """
    try:
        _compose(new_text)
    except YamlParseError as err:
        raise EsphomeWriteRefused(f"The content is not valid YAML: {err}") from err
    segments = _esphome_kept_lines(shown, esphome_split_lines(new_text))
    spliced = "".join(segment.text for segment in segments)
    try:
        segments = _esphome_apply(segments, _esphome_agent_nodes(spliced, segments, shown, secret_keys))
    except YamlParseError as err:
        raise EsphomeWriteRefused(
            "The content does not parse once the masked lines are restored. Keep each masked line exactly as "
            "get_esphome_yaml showed it.") from err
    for segment in segments:
        if segment.kind == "agent" and (REDACTION_PLACEHOLDER_RE.search(segment.text)
                                        or _ESPHOME_PLACEHOLDER_RE.search(segment.text)):
            raise EsphomeWriteRefused(
                f"Line {segment.line} still holds a masked value from get_esphome_yaml (a placeholder such as "
                "<redacted>, <redacted-entity> or a masked comment) on a line you changed, and writing it would "
                "replace what it hides. Keep that line exactly as shown, or replace the masked part with the "
                "intended value or a !secret reference.")
    final = "".join(segment.text for segment in segments)
    try:
        _esphome_check_credentials(final, segments, shown, secret_values, packages, restoring)
    except YamlParseError as err:
        raise EsphomeWriteRefused(
            "The content does not parse once the masked values are restored. Keep each masked value exactly "
            "as get_esphome_yaml showed it.") from err
    except RecursionError as err:
        raise EsphomeWriteRefused("The content is nested too deeply to check.") from err
    return final
