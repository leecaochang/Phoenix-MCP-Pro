"""set_esphome_secret: store one value in the ESPHome secrets.yaml, typed by the approving person.

The agent names the secret and never sees, sends or receives its value. Every call goes to a person,
whatever the capability allows: the request carries `approver_input`, so Approve in Review takes the
value in a password field and hands it to this executor alone (approval_secret). The value is sent to
the Device Builder's config/set_secret and is never stored, logged, audited or returned. `overwrite`
is always sent, false unless the agent asked to replace an existing secret. The Builder keeps no
history of secrets.yaml, so nothing goes to Changes: a replaced value cannot be restored.
"""

from __future__ import annotations

import json
import logging
import os
import re

from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..approval_secret import SECRET_INPUT_KEY, approval_secret_value
from ..catalog_text import diff_summary_fields as _summary
from ..data import PhoenixData
from ..esphome_builder import BuilderAuthRequired, BuilderCommandError, BuilderError
from ..esphome_constants import ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS
from ..esphome_yaml import secret_keys_from_text
from ..request_authority import check_request_authority, write_boundary
from ..tool_common import (
    _CAP_FORBIDDEN_MESSAGE, _gate, _read_text_capped, _tool_error, _tool_refused_before_write, _tool_success,
    _tool_uncertain,
)
from ..tool_contracts import handler_arguments
from .. import yaml_includes
from ..tools import esphome as esphome_tools
from ..tools.esphome import _ESPHOME_BUILDER_ABSENT, _ESPHOME_DIR
from .esphome_write import esphome_write_denied
from .tool_defs import CAP_ESPHOME_WRITE, SET_ESPHOME_SECRET

_LOGGER = logging.getLogger(__name__)

# The shape the Device Builder accepts and can find again in secrets.yaml, limited to ASCII.
_SECRET_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_NO_BUILDER = (
    f"{_ESPHOME_BUILDER_ABSENT} Secrets are stored only through it, so nothing was stored."
)
_BAD_NAME = (
    "A secret name starts with a letter or underscore and holds only ASCII letters, digits and "
    "underscores, at most 64 characters."
)
_EXISTS = (
    "secrets.yaml already defines '{name}'. To replace its value, call again with overwrite true; the "
    "old value cannot be restored afterwards."
)
_MISSING = "secrets.yaml does not define '{name}', so there is nothing to replace. Call again with overwrite false."
_NO_VALUE = "This request runs only when a person approves it in Review and types the value; nothing was stored."
_STORED_NOTE = (
    "Stored. Refer to it in a device file as !secret {name}. The device uses it after its firmware is "
    "rebuilt and installed."
)
_REFUSED_CODES = frozenset({"invalid_args", "precondition_failed"})

Result = tuple[dict, str, str]


def _resource(name: str) -> str:
    return f"esphome_secret:{name}"


def _defined_names(hass: HomeAssistant) -> set[str] | None:
    """Secret names secrets.yaml defines now, or None when it cannot be read. Blocking: executor only."""
    path = os.path.join(hass.config.config_dir, _ESPHOME_DIR, yaml_includes.SECRETS_YAML)
    try:
        text = _read_text_capped(path)
    except FileNotFoundError:
        return set()
    except (OSError, ValueError):
        return None
    return secret_keys_from_text(text)


async def _name_refusal(hass: HomeAssistant, name: str, overwrite: bool) -> Result | None:
    """Why this name cannot be stored with this overwrite choice, checked against secrets.yaml now."""
    if not _SECRET_NAME_RE.match(name):
        return _tool_refused_before_write(_BAD_NAME), "invalid_request", _resource("invalid")
    names = await hass.async_add_executor_job(_defined_names, hass)
    if names is None:
        return None  # The Builder decides; overwrite false still never replaces a value.
    if name in names and not overwrite:
        return _tool_refused_before_write(_EXISTS.format(name=name)), "invalid_request", _resource(name)
    if name not in names and overwrite:
        return _tool_refused_before_write(_MISSING.format(name=name)), "invalid_request", _resource(name)
    return None


def _secret_diff(name: str, overwrite: bool) -> dict:
    key = "esphome_secret.replace" if overwrite else "esphome_secret.add"
    return {
        "kind": "system_action",
        **_summary(key, name=name),
        SECRET_INPUT_KEY: {"name": name},
        "target": {"type": "esphome_secret", "id": name, "label": name},
    }


async def _tool_set_esphome_secret(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: queue one secret for a person to type and approve; never runs without them."""
    tool = SET_ESPHOME_SECRET
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    args, error = handler_arguments(tool, args)
    if error:
        return _tool_error(error), "invalid_request", tool
    if esphome_tools._esphome_builder_url(hass) is None:
        return _tool_refused_before_write(_NO_BUILDER), "invalid_request", tool
    name, overwrite = args["name"], bool(args.get("overwrite", False))
    args = {"name": name, "overwrite": overwrite}
    if refusal := await _name_refusal(hass, name, overwrite):
        return refusal
    # Only a person can type the value, so an Allow goes to Review too.
    blocked = await _gate(
        CAP_ESPHOME_WRITE, access_key, hass, data, tool_name=tool, args=args, request_id=request_id,
        client_ip=client_ip, diff=lambda: _secret_diff(name, overwrite), review=True,
    )
    if blocked is not None:
        return blocked
    # Review always holds this request, so _gate returning None is not expected; the executor still
    # refuses, as no approver has typed a value in this context.
    return await _execute_set_esphome_secret(args, access_key, hass, data)


@write_boundary
async def _execute_set_esphome_secret(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck the key and the name, then send the approver's value to the Builder once."""
    tool = SET_ESPHOME_SECRET
    if esphome_write_denied(access_key):
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    name, overwrite = args.get("name"), args.get("overwrite")
    if not isinstance(name, str) or not isinstance(overwrite, bool):
        return _tool_error("The approved request is malformed; nothing was stored."), "invalid_request", tool
    value = approval_secret_value()
    if value is None:
        return _tool_refused_before_write(_NO_VALUE), "invalid_request", _resource(name)
    url = esphome_tools._esphome_builder_url(hass)
    if url is None:
        return _tool_refused_before_write(_NO_BUILDER), "invalid_request", _resource(name)
    if refusal := await _name_refusal(hass, name, overwrite):
        return refusal
    check_request_authority()
    try:
        reply = await esphome_tools.async_builder_command(
            hass, url, "config/set_secret", {"key": name, "value": value, "overwrite": overwrite},
            timeout_seconds=ESPHOME_BUILDER_REQUEST_TIMEOUT_SECONDS)
    except BuilderCommandError as err:
        # The Builder's message can quote the file it failed to parse; only its code is passed on.
        if err.error_code in _REFUSED_CODES:
            return _tool_refused_before_write(
                f"The ESPHome Device Builder refused to store the secret ({err.error_code}); nothing was stored. "
                "Check that secrets.yaml parses in the Device Builder."), "invalid_request", _resource(name)
        return _uncertain(name, err.error_code)
    except BuilderAuthRequired as err:
        return esphome_tools._builder_refusal(err, _resource(name))
    except BuilderError:
        return _uncertain(name, None)
    created = isinstance(reply.result, dict) and reply.result.get("created") is True
    if not overwrite and not created:
        # Create-if-absent found the name after all: the Builder left the old value in place.
        return _tool_refused_before_write(_EXISTS.format(name=name)), "invalid_request", _resource(name)
    return _tool_success(json.dumps({
        "name": name, "stored": True, "replaced": not created, "note": _STORED_NOTE.format(name=name),
    })), "allowed", _resource(name)


def _uncertain(name: str, code: str | None) -> Result:
    """A store whose outcome the Builder did not report. The value is never repeated, here or in the log."""
    reason = f"answered {code}" if code else "did not answer"
    _LOGGER.warning("ESPHome Device Builder %s while storing secret %s", reason, name)
    return _tool_uncertain({
        "status": "unknown", "retry_safe": False,
        "message": (f"The ESPHome Device Builder {reason} while storing the secret, so the outcome is unknown. "
                    "Ask the operator to check secrets.yaml in the Device Builder; do not retry blindly."),
    }), "invalid_request", _resource(name)
