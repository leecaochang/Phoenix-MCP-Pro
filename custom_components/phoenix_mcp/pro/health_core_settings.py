"""Health repairs for Home Assistant's own core configuration repairs: country, currency, unit system.

Home Assistant raises country_not_configured, historic_currency and imperial_unit_system and leaves
them to Settings. Pro offers each a repair with the one value the home points to: the country of the
time zone, the country's one current currency, and US customary units. Where the value is not
certain (no country for the time zone, a country with more than one currency), nothing is offered.
Configuration written in YAML is changed there, under the homeassistant key, and Home Assistant
reloads its core configuration; otherwise the change goes through Core's own update path, as
set_core_config's does. The imperial unit system is a YAML value only: Home Assistant converts it on
load and raises the repair from YAML alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..catalog_text import diff_summary_fields as _summary
from ..data import PhoenixData
from ..edition_types import HealthRepairFailed
from ..helpers import log_internal_failure
from ..request_authority import check_request_authority
from ..tool_common import _tool_error, _tool_uncertain
from ..tools.config_files import _file_change_hash
from .core_config import _core_api, _unit_system_name
from .health_repair_yaml import Edit, RepairRefused, check_repair_edit, locate_domain, parse_repair_yaml, patch_repair_text

# Home Assistant's repair, by translation key, and the repair that fixes it.
_LOGGER = logging.getLogger(__name__)

ISSUE_ACTIONS = {
    "country_not_configured": "core_country",
    "historic_currency": "core_currency",
    "imperial_unit_system": "core_unit_system",
}
ACTION_FIELDS = {"core_country": "country", "core_currency": "currency", "core_unit_system": "unit_system"}
_US_CUSTOMARY = "us_customary"
_COUNTRY = re.compile(r"[A-Z]{2}")
_CURRENCY = re.compile(r"[A-Z]{3}")


def proposed(hass: HomeAssistant, action: str) -> str | None:
    """The one value this repair would set, or None when the home does not point to exactly one."""
    if action == "core_country":
        # Local: Babel is a requirement of Phoenix MCP, loaded only when a repair is planned.
        from babel.core import get_global

        code = get_global("zone_territories").get(str(hass.config.time_zone or ""))
        return code if isinstance(code, str) and _COUNTRY.fullmatch(code) and code != "ZZ" else None
    if action == "core_currency":
        # Local: Babel and Core's currency table load only when a repair is planned.
        from babel.numbers import get_territory_currencies
        from homeassistant.generated.currencies import ACTIVE_CURRENCIES

        country = hass.config.country
        if not isinstance(country, str) or not _COUNTRY.fullmatch(country):
            return None
        found = [code for code in get_territory_currencies(country, date.today(), tender=True, non_tender=False)
                 if code in ACTIVE_CURRENCIES]
        return found[0] if len(found) == 1 and found[0] != hass.config.currency else None
    if action == "core_unit_system":
        return _US_CUSTOMARY
    return None


def _current(hass: HomeAssistant, field: str) -> Any:
    if field == "unit_system":
        return _unit_system_name(hass)
    return getattr(hass.config, field, None)


@dataclass
class CoreChange:
    """One core setting changed through Core's update path: what Review shows, its binding, the write."""

    action: str
    field: str
    value: str
    before: Any

    @property
    def binding(self) -> str:
        """The keyed hash of the setting as Review showed it."""
        return _file_change_hash(json.dumps({self.field: self.before}, sort_keys=True))

    def diff(self) -> dict[str, Any]:
        return {
            "kind": "config_diff", **_summary(f"health_repair.{self.action}", value=self.value),
            "target": {"type": "core_config", "id": self.field, "label": self.field},
            "before": json.dumps({self.field: self.before}, ensure_ascii=False),
            "after": json.dumps({self.field: self.value}, ensure_ascii=False),
            "preview": {"field": self.field, "value": self.value},
        }

    async def apply(self, hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord) -> dict[str, Any]:
        api = _core_api()
        if api is None:
            raise HealthRepairFailed((_tool_error("This Home Assistant has no core configuration update."),
                                      "invalid_request", self.action))
        check_request_authority()
        try:
            await api[0](hass, {self.field: self.value})
        except Exception as exc:  # Core's refusal or a failed save; its text can quote values
            if _current(hass, self.field) == self.before:
                raise HealthRepairFailed((_tool_error("Home Assistant refused the change; nothing was changed."),
                                          "invalid_request", self.action)) from None
            # Home Assistant applies a setting before it saves it.
            log_internal_failure(_LOGGER, self.action, exc)
            raise HealthRepairFailed((_tool_uncertain({
                "status": "unknown", "retry_safe": False,
                "message": "Home Assistant uses the new value but could not save it, so a restart brings the old one "
                           "back. Check the free space where Home Assistant keeps its configuration."}),
                "invalid_request", self.action)) from None
        if _current(hass, self.field) != self.value:
            raise HealthRepairFailed((_tool_error("Home Assistant reports a different value after the change."),
                                      "invalid_request", self.action))
        return {"field": self.field, "value": self.value}


async def _reload_core_config(hass: HomeAssistant) -> dict[str, Any]:
    check_request_authority()
    await hass.services.async_call("homeassistant", "reload_core_config", blocking=True)
    return {"core_config_reloaded": True}


def _yaml_edit(hass: HomeAssistant, action: str, field: str, value: str) -> Edit:
    """Set the field under configuration.yaml's homeassistant key. Executor only."""
    mount = locate_domain(hass, "homeassistant")
    if not mount.present or not isinstance(mount.value(), dict):
        raise RepairRefused("Home Assistant's core settings are not written under the homeassistant key here.")
    after = patch_repair_text(mount.text, "set", [*mount.prefix, field], value)
    new_conf = parse_repair_yaml(after, mount.rel)
    new_conf = new_conf.get("homeassistant") if mount.prefix else new_conf
    if not isinstance(new_conf, dict) or new_conf.get(field) != value:
        raise RepairRefused("The change cannot be made exactly; change it in configuration.yaml by hand.")
    check_repair_edit(mount, after)
    return Edit(action, value, mount.path, mount.rel, mount.text, after,
                summary_params={"value": value},
                preview={"field": field, "value": value, "reloads_core_config": True},
                result={"field": field, "value": value},
                version_op="set", version_subject=f"homeassistant.{field}", after_write=_reload_core_config)


def can_change_core(hass: HomeAssistant) -> bool:
    """Whether a core setting can be changed here: in YAML, or through an update Core has from 2026.12."""
    return hass.config.config_source == "yaml" or _core_api() is not None


async def plan_core_setting(hass: HomeAssistant, action: str, target: str) -> Edit | CoreChange:
    """The change a core settings repair makes now, or RepairRefused when it no longer applies."""
    field = ACTION_FIELDS[action]
    if proposed(hass, action) != target:
        raise RepairRefused("The home no longer points to this value; change it in Settings by hand.")
    pattern = _COUNTRY if field == "country" else _CURRENCY if field == "currency" else None
    if pattern is not None and not pattern.fullmatch(target):
        raise RepairRefused("The target is not a code this setting takes.")
    # Core's ConfigSource is a StrEnum; YAML is "yaml".
    if hass.config.config_source == "yaml":
        return await hass.async_add_executor_job(_yaml_edit, hass, action, field, target)
    if field == "unit_system":
        raise RepairRefused("Home Assistant already stores US customary units; nothing to change.")
    if _core_api() is None:
        raise RepairRefused("This Home Assistant has no way to change this setting; change it in Settings by hand.")
    before = _current(hass, field)
    if before == target:
        raise RepairRefused("Home Assistant already uses this value.")
    return CoreChange(action, field, target, before)
