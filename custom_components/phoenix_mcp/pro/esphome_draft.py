"""Shared rules for the Device Builder write tools that preview a change before making it.

add_esphome_component and the automation tools ask the Device Builder for the changed file
without saving (a dry run over the text Phoenix read), apply its answer locally and show both
sides masked. restore_esphome_version and create_esphome_device share the read, the ownership
rule for a file no device owns yet and the report of an uncertain effect. Nothing here relays
the Builder's raw text: what reaches an agent or a reviewer is Phoenix's own masked view.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from typing import Any, NamedTuple

from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..const import MAX_FILE_BYTES, REDACTION_PLACEHOLDER_RE
from awesomeversion import AwesomeVersion, AwesomeVersionException

from ..esphome_builder import BuilderCommandError, BuilderResult
from ..esphome_constants import ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS
from ..esphome_yaml import (
    DeclaredDevice, _compose, _device_secret_key, _device_secret_path, _scan_scalars, _walk, declared_device,
    redact_esphome_text,
)
from ..policy_engine import Permission, group_member_denied, resolve
from ..rules_gate import evaluate_service_call, fire_rule_blocked_event, report_refused_entities
from ..tool_common import _read_text_capped, _tool_error, _tool_refused_before_write, _tool_uncertain
from ..tools import esphome as esphome_tools
from ..tools.esphome import _ESPHOME_DIR, _ESPHOME_NOT_FOUND
from ..yaml_includes import YamlParseError
from .esphome_judge import EsphomeJudged, esphome_judge

_LOGGER = logging.getLogger(__name__)

Result = tuple[dict, str, str]

# The only shapes a dry run may take: each command writes nothing while the named argument holds a
# draft text (add_component) or save is False (the automation commands). Sent through
# esphome_builder_dry_run alone, which refuses any other shape before anything is sent.
_ESPHOME_DRY_RUN_COMMANDS = frozenset({"devices/add_component", "automations/upsert", "automations/delete"})
# The first Device Builder whose add_component honours a draft `yaml` and returns the merge unsaved;
# an older one ignores it and saves, so a preview there would be a write.
ESPHOME_DRY_RUN_MIN_BUILDER = "1.25.0"
ESPHOME_BUILDER_TOO_OLD = "builder_too_old"
# A component's fields and an automation tree are agent data sent to the Builder as JSON.
ESPHOME_FIELDS_MAX_CHARS = 32_768
ESPHOME_AUTOMATION_MAX_CHARS = 65_536
# Catalog and location identifiers as the Builder spells them (sensor.template, on_press, valves.0.x).
ESPHOME_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")
_ESPHOME_PLACEHOLDER_TEXT = "__PHOENIX_REDACTED__"
_ESPHOME_ENTITIES_OUT_OF_SCOPE = (
    "The change makes the device use entities that do not exist or are outside this access key's scope: {names}. A "
    "device shows the entities it reads and can control the ones it calls, so a file may name only entities this "
    "access key could read, or write for the ones it controls."
)
ESPHOME_NAME_OUT_OF_SCOPE = (
    "An adopted ESPHome device already goes by this name, and this key cannot write to it. Choose another name."
)


class EsphomeDraftRead(NamedTuple):
    """A device file as read before a previewed write: its text and its masked view."""

    before: str
    masked_before: str


class EsphomeDraftChecked(NamedTuple):
    """The changed text of a previewed write once it passed every rule, with its masked view."""

    after: str
    masked_after: str
    declared: DeclaredDevice | None
    judged: EsphomeJudged


def esphome_judged(hass: HomeAssistant, rel: str, before: str | None, after: str) -> EsphomeJudged:
    """What a change adds that reaches past the device file. Raises as esphome_judge. Executor only."""
    return esphome_judge(os.path.join(hass.config.config_dir, _ESPHOME_DIR), rel, before, after)


def esphome_reach_refusal(
    hass: HomeAssistant, access_key: AccessKeyRecord, rel: str, judged: EsphomeJudged,
) -> tuple[Result | None, list[str]]:
    """(refusal, what sends the change to a person) for what it reaches past the device file.

    An entity the device reads must be readable by the key and one it controls writable, and the guardrails
    apply to the second as they do to a call.
    """
    resource = f"esphome:{rel}"
    if judged.refusal is not None:
        return (_tool_refused_before_write(judged.refusal), "invalid_request", resource), []
    outside = {name for name in judged.reads if resolve(name, access_key, hass) not in (Permission.READ, Permission.WRITE)}
    outside |= {name for name in judged.drives if resolve(name, access_key, hass) != Permission.WRITE
                or group_member_denied(name, access_key, hass)}
    if outside:
        report_refused_entities(hass, access_key, sorted(outside))
        return (_tool_error(_ESPHOME_ENTITIES_OUT_OF_SCOPE.format(names=", ".join(sorted(outside)[:20]))),
                "denied", resource), []
    verdict = evaluate_service_call(hass, access_key, sorted(judged.drives))
    if verdict.blocked:
        fire_rule_blocked_event(hass, access_key, verdict.blocked)
        reasons = " ".join(dict.fromkeys(reason for _entity, _rule, reason in verdict.blocked))
        return (_tool_error(f"This change uses entities the owner's guardrails do not allow. {reasons}"),
                "denied", resource), []
    return None, [*judged.reviewed, *verdict.confirm]


def esphome_secret_state(hass: HomeAssistant) -> tuple[set[str], set[str] | None]:
    """(secrets.yaml values, its key names or None when unreadable). Executor only."""
    values, keys = esphome_tools._read_esphome_secrets(hass)
    return set(values or set()), keys


def esphome_draft_read(hass: HomeAssistant, path: str, rel: str) -> EsphomeDraftRead | str:
    """Read a device file and mask it whole; a refusal string when it cannot be used. Executor only."""
    try:
        before = _read_text_capped(path)
    except FileNotFoundError:
        return _ESPHOME_NOT_FOUND
    except (OSError, ValueError):
        return "The file cannot be read completely (too large, not UTF-8 text, or unreadable)."
    secret_values, _keys = esphome_secret_state(hass)
    try:
        masked = redact_esphome_text(before, secret_values, esphome_tools._esphome_packages(hass, rel))[0]
    except (YamlParseError, RecursionError):
        return ("The file on disk does not parse, so its credentials cannot be located and no change can be "
                "previewed. Fix it in the Device Builder first.")
    return EsphomeDraftRead(before, masked)


def esphome_credential_texts(text: str, secret_values: set[str], packages: Any) -> Counter[str]:
    """How often each credential text the mask would hide occurs in a device file."""
    scan = _scan_scalars(text, _device_secret_path, _device_secret_key, secret_values, packages)
    return Counter(text[start:end] for start, end, _dotted, _replacement in scan.spans)


def esphome_secret_names(text: str) -> Counter[str]:
    """How often each !secret name is referenced in a device file."""
    root = _compose(text)
    if root is None:
        return Counter()
    return Counter(str(node.value).strip() for _dotted, _path, node in _walk(root, ())
                   if getattr(node, "tag", None) == "!secret")


def esphome_sentinel_count(text: str) -> int:
    """How many redaction placeholders a text holds, of either form a masked read shows."""
    return len(REDACTION_PLACEHOLDER_RE.findall(text)) + text.count(_ESPHOME_PLACEHOLDER_TEXT)


def esphome_draft_check(hass: HomeAssistant, rel: str, before: str, after: str) -> EsphomeDraftChecked | str:
    """Hold a previewed change to the credential rules; a refusal string when it breaks one. Executor only.

    The change may add no credential text, copy none, add no redaction placeholder and name no
    !secret that secrets.yaml lacks. The masked view must parse.
    """
    if len(after.encode("utf-8")) > MAX_FILE_BYTES:
        return f"The changed file would exceed the maximum file size of {MAX_FILE_BYTES} bytes."
    if after == before:
        return "The change leaves the file as it is, so there is nothing to write."
    secret_values, secret_keys = esphome_secret_state(hass)
    packages = esphome_tools._esphome_packages(hass, rel)
    try:
        masked_after = redact_esphome_text(after, secret_values, packages)[0]
        new_credentials = esphome_credential_texts(after, secret_values, packages) - esphome_credential_texts(
            before, secret_values, packages)
        new_secrets = esphome_secret_names(after) - esphome_secret_names(before)
        declared = declared_device(after)
        judged = esphome_judged(hass, rel, before, after)
    except (YamlParseError, RecursionError):
        return "The changed file does not parse, so its credentials cannot be located; nothing was written."
    if new_credentials:
        return ("The change writes a credential inline, which is refused. Put the value in the ESPHome "
                "secrets.yaml and refer to it with a !secret reference (see defined_secrets in get_esphome_yaml).")
    if secret_keys is not None and set(new_secrets) - secret_keys:
        return ("The change refers to a secret that the ESPHome secrets.yaml does not define. Ask the operator "
                "to add it there first, then retry.")
    if esphome_sentinel_count(after) > esphome_sentinel_count(before):
        return ("The change holds a masked value (<redacted>, <redacted-entity> or a __PHOENIX_REDACTED__ "
                "placeholder), and writing it would replace what it hides. Use the intended value or a !secret "
                "reference instead.")
    return EsphomeDraftChecked(after, masked_after, declared, judged)


def esphome_json_refusal(value: Any, name: str, max_chars: int) -> str | None:
    """Why agent data sent to the Builder as JSON is refused: unencodable, too large, or masked."""
    try:
        encoded = json.dumps(value, allow_nan=False, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        return f"{name} must be plain JSON data."
    if len(encoded) > max_chars:
        return f"{name} may be at most {max_chars} characters as JSON."
    if esphome_sentinel_count(encoded):
        return (f"{name} holds a masked value (<redacted>, <redacted-entity> or a __PHOENIX_REDACTED__ "
                "placeholder). Use the intended value or a !secret reference instead.")
    return None


def _esphome_write_in_scope(
    hass: HomeAssistant, access_key: AccessKeyRecord, rel: str, declared: DeclaredDevice | None,
) -> bool:
    """Core's write scope for a device file, reporting the entities of its devices that only a guardrail held."""
    if esphome_tools._esphome_file_in_scope(hass, access_key, rel, write=True, declared=declared):
        return True
    esphome_tools._report_refused_file(hass, access_key, rel, declared)
    return False


async def esphome_after_in_scope(
    hass: HomeAssistant, access_key: AccessKeyRecord, rel: str, before: str | None, after: str,
    declared: DeclaredDevice | None,
) -> bool:
    """Whether the key may write the file as the change leaves it: every owner the new text names, too.

    A change to the file on disk (``before``) that keeps what decides its device is judged by the
    Device Builder's answer for that file, as core's own file checks are. A refusal tells the owner of an
    entity only a guardrail held, as theirs does.
    """
    if before is not None:
        declared = await esphome_tools._esphome_draft_declared(hass, access_key, rel, before, after, declared)
    return _esphome_write_in_scope(hass, access_key, rel, declared)


def esphome_new_file_in_scope(hass: HomeAssistant, access_key: AccessKeyRecord, rel: str, name: str) -> bool:
    """Whether the key may write a new file that states only this device name, by core's file rule.

    A self-contained file whose name no adopted device uses has no owner, so the capability decides;
    an adopted device going by that name (its file missing) owns it and must be in write scope.
    """
    declared = declared_device(f"esphome:\n  name: {name}\n")
    return _esphome_write_in_scope(hass, access_key, rel, declared)


async def esphome_builder_dry_run(hass: HomeAssistant, url: str, command: str, args: dict) -> BuilderResult:
    """Send one Device Builder command in its no-save shape and return the reply.

    Raises ValueError, before anything is sent, for a command or shape that could save: add_component
    without a draft `yaml`, or an automation command whose save is not False or that lacks `yaml`.
    """
    if command not in _ESPHOME_DRY_RUN_COMMANDS or not isinstance(args.get("yaml"), str):
        raise ValueError(f"Not a dry run: {command}")
    if command != "devices/add_component" and args.get("save") is not False:
        raise ValueError(f"Not a dry run: {command}")
    # Learn the Builder's version from a read first: an older one would save the "preview".
    probe = await esphome_tools.async_builder_command(
        hass, url, "devices/list", {}, timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
    if not _builder_previews(probe.server_version):
        raise BuilderCommandError(
            ESPHOME_BUILDER_TOO_OLD,
            f"this change needs Device Builder {ESPHOME_DRY_RUN_MIN_BUILDER} or later to preview it without saving; "
            "update the ESPHome Device Builder app")
    # The command arrives as a variable: with the draft text it is a read, which the marking scan
    # in test_rules_device_actions only counts by literal name.
    return await esphome_tools.async_builder_command(
        hass, url, command, args, timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)


def _builder_previews(version: str) -> bool:
    """Whether a Device Builder of this version previews a change without saving it."""
    try:
        return bool(version) and AwesomeVersion(version) >= AwesomeVersion(ESPHOME_DRY_RUN_MIN_BUILDER)
    except AwesomeVersionException:
        return False


def esphome_read_now(path: str) -> str | None:
    """The file's text now, or None when it is absent or unreadable. Executor only."""
    try:
        return _read_text_capped(path)
    except (OSError, ValueError):
        return None


def esphome_same_text(observed: str | None, expected: str) -> bool:
    """Whether a file holds the expected text, ignoring trailing newlines as the Builder does."""
    return observed is not None and observed.rstrip("\n") == expected.rstrip("\n")


def esphome_too_old_refusal(rel: str, err: BuilderCommandError) -> Result:
    """The refusal when the Builder is too old to preview a change; its details are Phoenix's own text."""
    return (_tool_refused_before_write(f"Nothing was sent: {err.details}."), "invalid_request", f"esphome:{rel}")


def esphome_builder_refused(rel: str, code: str, what: str) -> Result:
    """A Builder refusal that wrote nothing; its text is never relayed, as it can quote the file."""
    return (_tool_refused_before_write(f"The ESPHome Device Builder refused {what} ({code}); nothing was written."),
            "invalid_request", f"esphome:{rel}")


async def esphome_effect_uncertain(
    hass: HomeAssistant, path: str, rel: str, expected: str | None, code: str | None, what: str,
) -> Result:
    """A write whose outcome the Builder did not report: say what the file holds now, never retry.

    `expected` is the text the write would leave, or None for an outcome read as the file's presence.
    """
    observed = await hass.async_add_executor_job(esphome_read_now, path)
    reason = f"answered {code}" if code else "did not answer"
    _LOGGER.warning("ESPHome Device Builder %s while %s %s", reason, what, rel)
    body: dict[str, Any] = {"status": "unknown", "retry_safe": False}
    if expected is None:
        body["file_present"] = await hass.async_add_executor_job(os.path.lexists, path)
    else:
        body["file_matches_write"] = esphome_same_text(observed, expected)
    body["message"] = (f"The ESPHome Device Builder {reason} while {what} the file, so whether it changed is "
                       "unknown. Check the file with get_esphome_yaml and its history with get_esphome_history "
                       "before anything else; do not retry blindly.")
    return _tool_uncertain(body), "invalid_request", f"esphome:{rel}"
