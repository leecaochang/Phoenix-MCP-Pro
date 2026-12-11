"""set_core_config: change Home Assistant's core configuration through Core's own update path.

The home location (latitude, longitude, elevation, radius), location name, time zone, country,
currency, language and unit system; never the addresses Home Assistant is reached at. Every call
goes to an administrator: the capability is confirm-only and the gate sends an Allow to Review too.
Values are validated with Core's UPDATE_CONFIG_SCHEMA before queuing and again before the write,
which goes only through config.core.async_update_config. Review shows each given field's old and
new value; nothing the agent receives (the pending reply's summary, the result, the audit resource,
the log) repeats a stored value, so stored coordinates stay hidden as get_config hides them. No
version history is kept.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import logging
import math
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util, unit_system as unit_system_util

from ..access_key_store import AccessKeyRecord
from ..capability import effective_cap
from ..catalog_text import diff_summary_fields as _summary
from ..const import APPROVAL_REVIEWED_HASH_KEY, CAP_DENY
from ..data import PhoenixData
from ..request_authority import _approved_exec_ctx, check_request_authority, write_boundary
from ..schema_compat import schema_engine
from ..tool_common import (
    _CAP_FORBIDDEN_MESSAGE, _bind_reviewed, _gate, _reviewed_conflict, _tool_error, _tool_refused_before_write,
    _tool_success, _tool_uncertain,
)
from ..tool_contracts import handler_arguments
from .tool_defs import CAP_CORE_CONFIG, SET_CORE_CONFIG

_LOGGER = logging.getLogger(__name__)

# The fields this tool changes, in the order Review and the result list them. Each is also the
# name of the hass.config attribute holding it, except unit_system (read from hass.config.units).
FIELDS = (
    "location_name", "latitude", "longitude", "elevation", "radius", "time_zone", "country", "currency",
    "language", "unit_system",
)
UPDATE_UNITS = "update_units"
RESOURCE = "core_config"
_NUMBERS = frozenset({"latitude", "longitude", "elevation", "radius"})
# Home Assistant's own names for its two unit systems.
_UNIT_SYSTEMS = ("metric", "us_customary")

_NO_API = (
    "This Home Assistant version has no core configuration update that Phoenix MCP can call; "
    "nothing was changed. Change it in Settings > System > General."
)
_NONE_GIVEN = "Give at least one field to change: " + ", ".join(FIELDS) + "."
_UNITS_ALONE = "update_units applies only together with unit_system."
_NOTHING = "Every field given already has that value, so there is nothing to change."
_YAML = (
    "Home Assistant's core configuration is set under homeassistant: in configuration.yaml, which "
    "overrides stored values at every start, so it cannot be changed here. Nothing was changed."
)
_MALFORMED = "The approved request is malformed; nothing was changed."
_NEEDS_REVIEW = "This change runs only after an administrator approves it in Review; nothing was changed."
_APPLIED_NOTE = (
    "Applied. Time triggers, sun and zone automations, displayed units and numeric comparisons now "
    "follow the new values."
)

Result = tuple[dict, str, str]
CoreApi = tuple[Callable[..., Any], Callable[[dict], dict], type[Exception]]


def _core_api() -> CoreApi | None:
    """Core's update function, its schema and that schema's error, or None when Core has none."""
    try:
        # Local: a Core internal that older releases lack; this tool refuses instead of failing the import.
        from homeassistant.components.config import core as config_core
    except ImportError:
        return None
    update = getattr(config_core, "async_update_config", None)
    fields = getattr(config_core, "UPDATE_CONFIG_SCHEMA", None)
    if not callable(update) or not isinstance(fields, Mapping):
        return None
    try:
        engine = schema_engine()
        return update, engine.Schema(dict(fields)), engine.Invalid
    except (AttributeError, TypeError):
        return None


def _shape_error(args: dict) -> str | None:
    """Why these arguments are not a change this tool makes, before Core's schema sees them."""
    if UPDATE_UNITS in args and "unit_system" not in args:
        return _UNITS_ALONE
    given = [name for name in FIELDS if name in args]
    if not given:
        return _NONE_GIVEN
    for name in given:
        value = args[name]
        if name in _NUMBERS:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                return f"{name} must be a number."
        elif not isinstance(value, str):
            return f"{name} must be a string."
    if isinstance(args.get("location_name"), str) and not args["location_name"].strip():
        return "location_name cannot be empty."
    if UPDATE_UNITS in args and not isinstance(args[UPDATE_UNITS], bool):
        return "update_units must be true or false."
    return None


async def _validated(hass: HomeAssistant, args: dict, api: CoreApi) -> tuple[dict, str | None]:
    """The change as Core's schema returns it, or the reason Home Assistant would refuse it."""
    if error := _shape_error(args):
        return {}, error
    _update, schema, invalid = api
    data = {name: args[name] for name in (*FIELDS, UPDATE_UNITS) if name in args}
    try:
        clean = schema(data)
    except (invalid, ValueError, TypeError) as err:
        return {}, f"Home Assistant does not accept this value: {err}. Nothing was changed."
    # Core's schema takes any text as a time zone and validates it only while writing.
    if "time_zone" in clean and not await _known_time_zone(clean["time_zone"]):
        return {}, "time_zone is not an IANA time zone, such as Europe/Amsterdam. Nothing was changed."
    return clean, None


async def _known_time_zone(name: str) -> bool:
    try:
        return await dt_util.async_get_time_zone(name) is not None
    except (ValueError, OSError):  # a malformed or overlong name, on a Core that lets them through
        return False


def _unit_system_name(hass: HomeAssistant) -> str | None:
    return next((name for name in _UNIT_SYSTEMS if unit_system_util.get_unit_system(name) is hass.config.units), None)


def _current(hass: HomeAssistant, names: list[str]) -> dict[str, Any]:
    """The stored value of each named field. Never returned to the agent."""
    return {name: _unit_system_name(hass) if name == "unit_system" else getattr(hass.config, name) for name in names}


def _given(clean: dict) -> list[str]:
    return [name for name in FIELDS if name in clean]


def _diff(clean: dict, before: dict) -> dict:
    """What the administrator reviews: each given field's stored value and its new one.

    The summary, which the agent is shown too, names fields only.
    """
    names = _given(clean)
    after = {name: clean[name] for name in names}
    if clean.get(UPDATE_UNITS):
        after[UPDATE_UNITS] = True
    return {
        "kind": "config_diff",
        **_summary("core_config.set", fields=", ".join(names)),
        "before": json.dumps(before, indent=2, ensure_ascii=False),
        "after": json.dumps(after, indent=2, ensure_ascii=False),
    }


def _yaml_refusal(hass: HomeAssistant) -> Result | None:
    """The refusal when configuration.yaml owns the core configuration, else None."""
    # Core's ConfigSource is a StrEnum; YAML is "yaml".
    if hass.config.config_source == "yaml":
        return _tool_refused_before_write(_YAML), "invalid_request", RESOURCE
    return None


async def _tool_set_core_config(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: queue a core configuration change for an administrator; never runs without one."""
    tool = SET_CORE_CONFIG
    if effective_cap(access_key, CAP_CORE_CONFIG) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    args, error = handler_arguments(tool, args)
    if error:
        return _tool_error(error), "invalid_request", tool
    api = _core_api()
    if api is None:
        return _tool_refused_before_write(_NO_API), "invalid_request", tool
    clean, error = await _validated(hass, args, api)
    if error:
        return _tool_refused_before_write(error), "invalid_request", tool
    if refusal := _yaml_refusal(hass):
        return refusal
    # A value that is already stored is queued like any other: saying so here would confirm a guess of the
    # home's location to an agent that may not read it.
    before = _current(hass, _given(clean))
    args = _bind_reviewed(clean, before)
    # Confirm-only, and review sends an Allow to an administrator as well.
    blocked = await _gate(
        CAP_CORE_CONFIG, access_key, hass, data, tool_name=tool, args=args, request_id=request_id,
        client_ip=client_ip, diff=lambda: _diff(clean, before), review=True,
    )
    if blocked is not None:
        return blocked
    # Review always holds this request; were the gate ever to let it through, the executor refuses
    # outside an approved run.
    return await _execute_set_core_config(args, access_key, hass, data)


@write_boundary
async def _execute_set_core_config(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck the key, the values and the reviewed old values, then write through Core once.

    Runs only as an approved request: a call reaching it any other way changes nothing.
    """
    if effective_cap(access_key, CAP_CORE_CONFIG) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", SET_CORE_CONFIG
    if not _approved_exec_ctx.get():
        return _tool_refused_before_write(_NEEDS_REVIEW), "invalid_request", RESOURCE
    if set(args) - {*FIELDS, UPDATE_UNITS, APPROVAL_REVIEWED_HASH_KEY}:
        return _tool_error(_MALFORMED), "invalid_request", RESOURCE
    api = _core_api()
    if api is None:
        return _tool_refused_before_write(_NO_API), "invalid_request", RESOURCE
    clean, error = await _validated(hass, args, api)
    if error:
        return _tool_refused_before_write(error), "invalid_request", RESOURCE
    names = _given(clean)
    before = _current(hass, names)
    if stale := _reviewed_conflict(args, before, SET_CORE_CONFIG):
        return stale[0], stale[1], RESOURCE
    if refusal := _yaml_refusal(hass):
        return refusal
    if all(before[name] == clean[name] for name in before):
        return _tool_refused_before_write(_NOTHING), "invalid_request", RESOURCE
    check_request_authority()
    update = api[0]
    try:
        await update(hass, dict(clean))
    except Exception as err:  # Core's ValueError or a failed save; its text can quote values
        _LOGGER.warning("Home Assistant did not apply a core configuration change (%s): %s",
                        ", ".join(names), type(err).__name__)
        if _current(hass, names) == before:
            return _tool_error(
                "Home Assistant refused the change; nothing was changed."), "invalid_request", RESOURCE
        return _uncertain("Home Assistant failed part way through the change")
    if _current(hass, names) != {name: clean[name] for name in names}:
        return _uncertain("Home Assistant reports different values after the change")
    return _tool_success(json.dumps({
        "updated": names, "units_updated": bool(clean.get(UPDATE_UNITS)), "note": _APPLIED_NOTE,
    })), "allowed", RESOURCE


def _uncertain(reason: str) -> Result:
    """A write that may have landed in part. Names no value."""
    return _tool_uncertain({
        "status": "unknown", "retry_safe": False,
        "message": (f"{reason}, so the outcome is unknown. Ask the operator to check Settings > System > "
                    "General; do not retry blindly."),
    }), "invalid_request", RESOURCE
