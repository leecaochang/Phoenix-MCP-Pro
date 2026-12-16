"""Pro's Health repairs: YAML edits the checkup could only describe, made after an administrator approves.

Each action joins the Health-only tool fix_security_finding (health/security_fix.py), so only a
Health grant reaches it, always through Review. ``current`` plans the edit from the live home and the
files as they are now, and refuses when the finding no longer holds or the spot cannot be edited
exactly; inside an approved run it also refuses a file that differs from what Review showed. The
scan hook offers a repair as a finding's fix only where that plan succeeds, and leaves every other
finding with its manual step.

reinstall_integration is no YAML edit: for an integration that cannot set up because its files are
missing or unreadable, the Marketplace downloads the installed version again (integration_reinstall),
and Home Assistant loads it at the next restart.

integration_remove deletes the folder of a custom integration nothing uses and no store installed
(integration_remove).

recorder_exclude, group_prune, customize_prune, notify_group_prune, alert_prune, helper_source_prune,
trusted_networks_remove and remote_code_remove edit one file (health_repair_plans); secret_move writes the file and secrets.yaml (health_secret_move).
resource_remove takes out a dashboard resource whose file is gone or that loads a card another one
loads: from YAML through health_repair_plans, or a stored one through the core's recoverable resource
write. The core's own resource tool changes only resources Phoenix created (a Marketplace rule), so
only this Pro repair, bound to the finding, removes any other. The
http_bans repair is not offered: Home Assistant moved its web server settings out of YAML, which
it reads only once and then ignores.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import contextlib
from dataclasses import dataclass
from difflib import SequenceMatcher
import json
import logging
import os
from typing import Any

from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar, device_registry as dr, entity_registry as er, floor_registry as fr, label_registry as lr,
)

from ..access_key_store import AccessKeyRecord
from ..catalog_text import diff_summary_fields
from ..config_recovery import ConfigurationRecoveryError
from ..data import PhoenixData
from ..device_semantics import device_entry_value
from ..edition import register_health_finding_fixer, register_health_repair
from ..edition_types import HealthRepair, HealthRepairFailed
from ..health.custom_code import UNUSED_INTEGRATION
from ..health.findings import Finding
from ..health.fixes import security_fix
from ..health.reference_checks import resource_file, resource_key
from ..health.frontend_code import OBJECT_KIND as FRONTEND_CODE, PROBLEM as REMOTE_CODE
from ..health.frontend_code import _module_urls, _own_hosts, _panel_urls, remote_address
from ..health.setting_references import HELPER_DOMAINS, HELPER_SOURCES
from ..request_authority import AuthorityChangedError, check_request_authority, request_authority
from ..rules_gate import fire_rule_blocked_event
from ..helpers import content_hash
from ..tool_common import _tool_refused_before_write
from ..tools.dashboard_resources import ResourcePlan, _recoverable_resource_write, _row, resource_snapshot
from ..ws_dispatch import WsCommandNotDispatchedError, async_lovelace_resources, validate_ws_payload
from .health_repair_plans import (
    RECORDER_DEFAULT_KEEP_DAYS, plan_alert_prune, plan_customize_prune, plan_group_prune, plan_helper_source_prune,
    plan_alert_entity_replace, plan_helper_source_replace, plan_notify_group_prune, plan_template_reference_replace, plan_recorder_exclude,
    plan_template_spots, replacement_choices,
    plan_recorder_keep_days, plan_remote_code_remove,
    plan_resource_remove_yaml, plan_trusted_networks_remove,
)
from .health_core_settings import ACTION_FIELDS, ISSUE_ACTIONS, can_change_core, plan_core_setting, proposed
from .health_repair_yaml import RepairBlocked, RepairRefused
from .health_secret_move import plan_secret_move
from .integration_remove import plan_integration_remove
from .integration_reinstall import Reinstall, ReinstallRefused, guardrail_blocked, guardrail_refusal, plan_reinstall

_LOGGER = logging.getLogger(__name__)

# fix_security_finding's own bound on a target; a longer one could never be called.
_TARGET_MAX = 128

Plan = Callable[[str, HomeAssistant, Any, "Finding | None"], Awaitable[Any]]


async def _recorder_exclude(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    return await hass.async_add_executor_job(plan_recorder_exclude, hass, target)


def _named_missing(data: Any, group_id: str, finding: Finding | None) -> list[str]:
    """The missing members the group's open finding names: from the scan, or the stored report."""
    if finding is not None:
        return list(finding.evidence.get("missing_entities") or [])
    scan = getattr(getattr(data, "health_store", None), "last_scan", None) or {}
    for item in scan.get("findings", []):
        if (item.get("section") == "references" and item.get("object_kind") == "group"
                and item.get("object_id") == group_id):
            return list((item.get("evidence") or {}).get("missing_entities") or [])
    raise RepairRefused("No open finding names this group.")


async def _reload_domain(hass: HomeAssistant, domain: str) -> dict[str, Any]:
    """Reload one integration's YAML so the pruned members drop out now; a failed reload is reported, not undone."""
    if not hass.services.has_service(domain, "reload"):
        return {"reloaded": False}
    check_request_authority()
    try:
        await hass.services.async_call(domain, "reload", blocking=True)
    except AuthorityChangedError:
        raise
    except Exception:  # the file is written; Home Assistant applies it at the next reload
        _LOGGER.warning("%s did not reload after a Health repair", domain, exc_info=True)
        return {"reloaded": False, "reload_failed": True}
    return {"reloaded": True}


async def _reload_groups(hass: HomeAssistant) -> dict[str, Any]:
    return await _reload_domain(hass, "group")


async def _group_prune(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    named = _named_missing(data, target, finding)
    known = frozenset(hass.states.async_entity_ids()) | frozenset(er.async_get(hass).entities)
    return await hass.async_add_executor_job(plan_group_prune, hass, target, named, known, _reload_groups)


def _named_parts(data: Any, problem: str, object_id: str, finding: Finding | None) -> list[str]:
    """The missing values the open finding of this problem and object names: from the scan, or the stored report."""
    if finding is not None:
        return [str(part.get("value")) for part in finding.evidence.get("missing_parts") or [] if isinstance(part, dict)]
    scan = getattr(getattr(data, "health_store", None), "last_scan", None) or {}
    for item in scan.get("findings", []):
        if item.get("problem") == problem and item.get("object_id") == object_id:
            return [str(part.get("value")) for part in (item.get("evidence") or {}).get("missing_parts") or []
                    if isinstance(part, dict)]
    raise RepairRefused("No open finding names this.")


async def _reload_core_config(hass: HomeAssistant) -> dict[str, Any]:
    """Reload the core configuration so customize applies now; a failed reload is reported, not undone."""
    check_request_authority()
    try:
        await hass.services.async_call("homeassistant", "reload_core_config", blocking=True)
    except AuthorityChangedError:
        raise
    except Exception:  # the file is written; Home Assistant applies it at the next reload
        _LOGGER.warning("The core configuration did not reload after a Health repair", exc_info=True)
        return {"reloaded": False, "reload_failed": True}
    return {"reloaded": True}


async def _customize_prune(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    named = _named_parts(data, "customize_entity_missing", target, finding)
    known = frozenset(hass.states.async_entity_ids()) | frozenset(er.async_get(hass).entities)
    return await hass.async_add_executor_job(plan_customize_prune, hass, named, known, _reload_core_config)


async def _notify_group_prune(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    named = _named_parts(data, "notify_group_member_missing", f"notify.{target}", finding)
    actions = frozenset(hass.services.async_services_for_domain("notify"))
    # Legacy notify groups are a group platform, so reloading groups reloads them.
    return await hass.async_add_executor_job(plan_notify_group_prune, hass, target, named, actions, _reload_groups)


def _known_entities(hass: HomeAssistant) -> frozenset[str]:
    return frozenset(hass.states.async_entity_ids()) | frozenset(er.async_get(hass).entities)


async def _alert_prune(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    named = _named_parts(data, "alert_reference_missing", f"alert.{target}", finding)
    actions = frozenset(hass.services.async_services_for_domain("notify"))
    return await hass.async_add_executor_job(plan_alert_prune, hass, target, named, actions, _known_entities(hass))


async def _helper_source_prune(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    named = _named_parts(data, "helper_source_missing", target, finding)
    entry = er.async_get(hass).async_get(target)
    registered = (entry.platform, entry.unique_id) if entry is not None else None
    return await hass.async_add_executor_job(plan_helper_source_prune, hass, target, registered, named,
                                             _known_entities(hass), _reload_domain)


# Repairs that write a value the administrator picks in the Health panel from the fix's choices.
CHOICE_ACTIONS = ("alert_entity_replace", "helper_source_replace", "template_reference_replace")
# The most areas, floors, labels or devices a list offers.
_REGISTRY_CHOICES = 200
# Findings of a template entry that name something by its ID, which the administrator replaces.
_TEMPLATE_IDS = frozenset({"references_broken", "references_missing_ids", "references_split_device"})


def _gone_part(finding: Finding | None, data: Any, problem: str, object_id: str, field: str | None) -> str | None:
    """The gone entity a finding names in ``field`` (any field when None): from the scan, or the stored report."""
    if finding is not None:
        parts = finding.evidence.get("missing_parts") or []
    else:
        scan = getattr(getattr(data, "health_store", None), "last_scan", None) or {}
        item = next((item for item in scan.get("findings", [])
                     if item.get("problem") == problem and item.get("object_id") == object_id), None)
        parts = ((item or {}).get("evidence") or {}).get("missing_parts") or []
    for part in parts:
        if isinstance(part, dict) and (field is None or part.get("field") == field) and isinstance(part.get("value"), str):
            return str(part["value"])
    return None


def _picked(data: Any, action: str, target: str) -> str:
    """The replacement the administrator picked for this repair's finding, through the Health panel only."""
    scan = getattr(getattr(data, "health_store", None), "last_scan", None) or {}
    fix_target = f"{action}:{target}"
    ref = next((str(item.get("ref")) for item in scan.get("findings", [])
                if (item.get("fix") or {}).get("target") == fix_target), None)
    choices = getattr(getattr(data, "health", None), "fix_choices", None) or {}
    choice = choices.get(ref) if ref else None
    if not isinstance(choice, str) or not choice:
        raise RepairRefused("Choose the replacement in the Health panel; the agent cannot choose it.")
    return choice


def _choices(hass: HomeAssistant, missing: str | None, exclude: set[str]) -> tuple[list[str], int]:
    """The listed replacements, most alike first, and how many entities of that domain there are in all."""
    if missing is None:
        raise RepairRefused("This finding names no gone entity to replace.")
    found = replacement_choices(missing, hass.states.async_entity_ids(), exclude)
    return found["choices"], found["total"]


async def _alert_entity_replace(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    missing = _gone_part(finding, data, "alert_reference_missing", f"alert.{target}", "entity_id")
    if finding is not None:  # offered: check the edit can be made with the first choice
        choices, _total = _choices(hass, missing, {f"alert.{target}"})
        if not choices:
            raise RepairRefused("No entity could replace it.")
        choice = choices[0]
    else:
        choice = _picked(data, "alert_entity_replace", target)
    return await hass.async_add_executor_job(plan_alert_entity_replace, hass, target, choice, _known_entities(hass))


async def _helper_source_replace(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    entry = er.async_get(hass).async_get(target)
    registered = (entry.platform, entry.unique_id) if entry is not None else None
    missing = _gone_part(finding, data, "helper_source_missing", target, None)
    if missing is None:
        raise RepairRefused("This finding names no gone entity to replace.")
    if finding is not None:
        choices, _total = _choices(hass, missing, {target})
        if not choices:
            raise RepairRefused("No entity could replace it.")
        choice = choices[0]
    else:
        choice = _picked(data, "helper_source_replace", target)
    platforms = {platform for _domain, platform in HELPER_SOURCES} | set(HELPER_DOMAINS)
    reloadable = frozenset(platform for platform in platforms if hass.services.has_service(platform, "reload"))
    return await hass.async_add_executor_job(plan_helper_source_replace, hass, target, registered, missing, choice,
                                             _known_entities(hass), reloadable, _reload_domain)


def _registry_items(hass: HomeAssistant, kind: str) -> dict[str, str]:
    """Each area, floor, label or usable device by its ID, with the name the panel shows; a device's area follows
    its name, since several devices can share one."""
    if kind == "area":
        return {area.id: area.name for area in ar.async_get(hass).async_list_areas()}
    if kind == "floor":
        return {floor.floor_id: floor.name for floor in fr.async_get(hass).async_list_floors()}
    if kind == "label":
        return {label.label_id: label.name for label in lr.async_get(hass).async_list_labels()}
    registry = dr.async_get(hass)
    used = {entry.device_id for entry in er.async_get(hass).entities.values() if entry.device_id and not entry.disabled_by}
    areas = {area.id: area.name for area in ar.async_get(hass).async_list_areas()}
    return {device.id: name + (f" ({areas[device.area_id]})" if device.area_id in areas else "")
            for device in registry.devices
            if device.id in used and device.disabled_by is None and (name := device.name_by_user or device.name)}


def _reference_choices(hass: HomeAssistant, kind: str, missing: str, exclude: str) -> tuple[list[str], int, dict[str, str]]:
    """The IDs that could stand in for a missing one, how many there are, and the name of each that has one."""
    if kind == "entity":
        choices, total = _choices(hass, missing, {exclude})
        return choices, total, {}
    items = _registry_items(hass, kind)
    if kind == "device":
        # A device Home Assistant split is replaced by one of its parts; a deleted one left no name to compare.
        registry = dr.async_get(hass)
        parts = {device.id for device in registry.devices
                 if device_entry_value(device, "composite_device_id") == missing}
        items = {ident: name for ident, name in items.items() if not parts or ident in parts}
        ranked = sorted(items, key=lambda ident: (items[ident].casefold(), ident))
    else:
        ranked = sorted(items, key=lambda ident: (-SequenceMatcher(None, missing, ident).ratio(), items[ident].casefold()))
    shown = ranked[:_REGISTRY_CHOICES]
    return shown, len(ranked), {ident: items[ident] for ident in shown}


async def _template_reference_replace(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    entity_id, _, named = target.partition(":")
    kind, _, missing = named.partition(":")
    if kind not in ("entity", "device", "area", "floor", "label") or not missing:
        raise RepairRefused("This finding names nothing that can be replaced.")
    entry = er.async_get(hass).async_get(entity_id)
    unique_id = entry.unique_id if entry is not None and entry.platform == "template" else None
    if finding is not None:
        choices, _total, _names = _reference_choices(hass, kind, missing, entity_id)
        if not choices:
            raise RepairRefused("Nothing could replace it.")
        choice = choices[0]
    else:
        choice = _picked(data, "template_reference_replace", target)
    names = {} if kind == "entity" else _registry_items(hass, kind)
    known = _known_entities(hass) if kind == "entity" else frozenset(names)
    return await hass.async_add_executor_job(
        plan_template_reference_replace, hass, entity_id, unique_id, kind, missing, choice, names.get(choice, choice),
        known, _reload_templates)


async def _reload_templates(hass: HomeAssistant) -> dict[str, Any]:
    return await _reload_domain(hass, "template")


async def _trusted_networks_remove(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    _, _, provider_id = target.partition(":")
    if not any(provider.type == "trusted_networks" and (provider.id or "") == provider_id
               for provider in hass.auth.auth_providers):
        raise RepairRefused("Home Assistant no longer runs this trusted networks provider.")
    return await hass.async_add_executor_job(plan_trusted_networks_remove, hass, target)


async def _secret_move(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    return await hass.async_add_executor_job(plan_secret_move, hass, target)


async def _loaded(hass: HomeAssistant, source: str, url: str, own: set[str]) -> bool:
    """Whether Home Assistant's pages still load code from this address, from where the finding saw it."""
    if source == "resource":
        resources = await async_lovelace_resources(hass)
        if resources is None or resources.mode != "yaml":
            return False
        urls = [item["url"] for item in resources.items if item.get("type") != "css"]
    else:
        urls = _module_urls(hass) if source == "module" else _panel_urls(hass)
    return any((address := remote_address(item, own)) is not None and address["url"] == url for item in urls)


async def _recorder_keep_days(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    return await hass.async_add_executor_job(plan_recorder_keep_days, hass, target)


def _core_setting(action: str) -> Plan:
    async def plan(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
        return await plan_core_setting(hass, action, target)
    return plan


async def _remote_code_remove(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    source, _, url = target.partition(":")
    own = _own_hosts(hass)
    if not await _loaded(hass, source, url, own):
        raise RepairRefused("Home Assistant's pages no longer load code from this address here.")
    return await hass.async_add_executor_job(plan_remote_code_remove, hass, target, own)


def _still_broken(config_dir: str, urls: list[str], url: str) -> bool:
    """Whether the resource at ``url`` still loads a file that is gone, or a card another resource loads
    too. Executor only: it looks at the file."""
    path = resource_file(config_dir, url)
    if path is not None and not os.path.isfile(path):
        return True
    return sum(resource_key(other) == resource_key(url) for other in urls) > 1


@dataclass(frozen=True)
class _StoredResourceRemoval:
    """One stored dashboard resource deleted through the core's recoverable resource write. Core's own
    resource tool changes only resources Phoenix created; this repair, bound to a finding that names this
    resource, may remove any stored one."""

    plan: ResourcePlan
    url: str

    @property
    def binding(self) -> str:
        """The keyed hash of the whole resource list as Review showed it."""
        return self.plan.binding

    def diff(self) -> dict[str, Any]:
        return {
            "kind": "config_diff", **diff_summary_fields("health_repair.resource_remove", url=self.url),
            "target": {"type": "dashboard_resource", "id": self.plan.key, "label": self.url},
            "before": json.dumps(self.plan.current, indent=2), "after": None,
            "preview": {"url": self.url, "restart_required": False},
        }

    async def apply(self, hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord) -> dict[str, Any]:
        result = await _recoverable_resource_write(self.plan, access_key, hass, data)
        if result[1] != "allowed":
            raise HealthRepairFailed(result)
        return {"url": self.url, "restart_required": False}


async def _resource_remove(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    """A missing or duplicate dashboard resource, by its address: stored (``storage:<url>``, an address
    Home Assistant keeps once) or in YAML (``yaml:<url>``)."""
    kind, _, ref = target.partition(":")
    resources = await async_lovelace_resources(hass)
    if resources is None or resources.mode != kind:
        raise RepairRefused("Home Assistant keeps its dashboard resources somewhere else now.")
    items = [item for item in resources.items if isinstance(item.get("url"), str)]
    found = [item for item in items if item.get("url") == ref]
    if len(found) != 1:
        raise RepairRefused("No dashboard resource is that one any more.")
    url = str(found[0]["url"])
    urls = [str(item["url"]) for item in items]
    if not await hass.async_add_executor_job(_still_broken, hass.config.config_dir, urls, url):
        raise RepairRefused("Its file is there and no other resource loads the same card, so there is nothing to remove.")
    if kind == "yaml":
        return await hass.async_add_executor_job(plan_resource_remove_yaml, hass, url)
    resource_id = found[0].get("id")
    if not isinstance(resource_id, str) or not resource_id:
        raise RepairRefused("Home Assistant gave this resource no ID to remove it by.")
    payload = {"resource_id": resource_id}
    try:
        validate_ws_payload(hass, "lovelace/resources/delete", payload)
        before = resource_snapshot(items, "id", resource_id)
    except (WsCommandNotDispatchedError, ConfigurationRecoveryError) as err:
        raise RepairRefused(str(err)) from None
    plan = ResourcePlan("delete", "lovelace/resources/delete", payload, "id", resource_id, before, _row(found[0]), None,
                        content_hash([_row(item) for item in items]))
    return _StoredResourceRemoval(plan, url)


# Where the Marketplace serves the cards it installs, the address it keeps up to date first.
_STORE_PREFIXES = ("/local/community/", "/hacsfiles/")


def _duplicate_to_remove(urls: list[str]) -> str | None:
    """Of two addresses loading one card, the one to remove: never the copy the Marketplace keeps up to date.

    That is the first one under ``/local/community/``, which every update of the card rewrites and adds
    back when it is gone. One still under the older ``/hacsfiles/`` address comes next, since a start
    moves it there, and otherwise the first stays. Two installed cards that share a file name, in folders
    of their own, and three or more addresses are left to the administrator.
    """
    if len(urls) != 2:
        return None
    installed = [url for prefix in _STORE_PREFIXES for url in urls if url.startswith(prefix)]
    if len(installed) == 2 and len({_store_folder(url) for url in installed}) == 2:
        return None
    kept = installed[0] if installed else urls[0]
    return next(url for url in urls if url != kept)


def _store_folder(url: str) -> str:
    """The folder under www/community a store address loads from: one per installed card."""
    prefix = next(prefix for prefix in _STORE_PREFIXES if url.startswith(prefix))
    return url.removeprefix(prefix).split("/", 1)[0].lower()


@dataclass(frozen=True)
class _HealthReinstall:
    """A reinstall as a Health repair: Review shows the repository and version, approval runs the install."""

    subject: Reinstall

    @property
    def binding(self) -> dict[str, str]:
        return self.subject.binding

    def diff(self) -> dict:
        return self.subject.diff("health_repair.reinstall_integration")

    async def apply(self, hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord) -> dict[str, Any]:
        try:
            done = await self.subject.install(hass)
        except ReinstallRefused as err:
            raise HealthRepairFailed((_tool_refused_before_write(str(err)), "invalid_request",
                                      self.subject.domain)) from None
        # The files load only at a restart: Health may now queue one, which the panel offers at once, and
        # re-checks the finding once Home Assistant has started again.
        if (health := getattr(data, "health", None)) is not None:
            target = f"reinstall_integration:{self.subject.domain}"
            refs = [str(item.get("ref")) for item in (getattr(health.store, "last_scan", None) or {}).get("findings", [])
                    if (item.get("fix") or {}).get("target") == target]
            await health.async_restart_needed(access_key, refs)
        return done


def _report_held(hass: HomeAssistant, domain: str) -> None:
    """Tell the owner's automations that a guardrail refused a requested reinstall.

    A scan that only checks whether to offer the fix has a finding and reports nothing.
    """
    if (authority := request_authority.get()) is None:
        return
    with contextlib.suppress(AuthorityChangedError):  # the request is refused either way
        fire_rule_blocked_event(hass, authority.current_access_key(), guardrail_blocked(hass, domain))


async def _reinstall(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    # The owner's guardrails bind a Health fix as they bind every agent: checked when the fix is offered and
    # again before the approved run, so a guardrail set while it waited still refuses it.
    if (refusal := guardrail_refusal(hass, target)) is not None:
        if finding is None:
            _report_held(hass, target)
        raise RepairRefused(refusal)
    # The finding no longer holds once every entry of the integration runs again, as after a reinstall and restart.
    entries = [entry for entry in hass.config_entries.async_entries(target) if entry.source != SOURCE_IGNORE]
    if entries and all(entry.state is ConfigEntryState.LOADED for entry in entries):
        raise RepairRefused("This integration is running again, so there is nothing to reinstall. Select Check Again "
                            "to clear the finding.")
    try:
        return _HealthReinstall(await plan_reinstall(hass, target))
    except ReinstallRefused as err:
        raise RepairRefused(str(err)) from None


async def _integration_remove(target: str, hass: HomeAssistant, data: Any, finding: Finding | None) -> Any:
    return await plan_integration_remove(hass, target)


PLANS: dict[str, Plan] = {
    "recorder_exclude": _recorder_exclude,
    "recorder_keep_days": _recorder_keep_days,
    "group_prune": _group_prune,
    "customize_prune": _customize_prune,
    "notify_group_prune": _notify_group_prune,
    "alert_prune": _alert_prune,
    "helper_source_prune": _helper_source_prune,
    "alert_entity_replace": _alert_entity_replace,
    "helper_source_replace": _helper_source_replace,
    "template_reference_replace": _template_reference_replace,
    "trusted_networks_remove": _trusted_networks_remove,
    "secret_move": _secret_move,
    "remote_code_remove": _remote_code_remove,
    "resource_remove": _resource_remove,
    "reinstall_integration": _reinstall,
    "integration_remove": _integration_remove,
    **{action: _core_setting(action) for action in ACTION_FIELDS},
}


def _repair(action: str) -> HealthRepair:
    """The handlers fix_security_finding calls for one action."""
    plan = PLANS[action]

    async def current(target: str, hass: HomeAssistant, data: Any) -> tuple[Any, str | None]:
        try:
            subject = await plan(target, hass, data, None)
        except RepairRefused as err:
            return None, str(err)
        return subject, None

    def diff(subject: Any) -> dict:
        return subject.diff()

    async def execute(subject: Any, target: str, access_key: AccessKeyRecord, hass: HomeAssistant,
                      data: PhoenixData) -> dict:
        return {"action": action, **await subject.apply(hass, data, access_key)}

    # The file text Review showed; the core binds its hash into the approval and checks it again.
    return HealthRepair(current=current, diff=diff, execute=execute, reviewed=lambda subject: subject.binding)


def _offers(hass: HomeAssistant, finding: Finding) -> list[tuple[str, str]]:
    """Every (action, target) to try for a finding, best first."""
    if finding.fix is None and not finding.agent_hidden and finding.manual == "yaml_edit":
        if finding.object_kind == "template" and finding.problem in _TEMPLATE_IDS:
            named = [("entity", item) for item in finding.evidence.get("missing_entities") or []] + [
                (str(item.get("kind") or "device"), item.get("id")) for item in finding.evidence.get("refs") or []
                if isinstance(item, dict)]
            return [("template_reference_replace", f"{finding.object_id}:{kind}:{ident}")
                    for kind, ident in dict.fromkeys(named)]
        if finding.problem == "helper_source_missing":
            # A helper reading one source cannot lose it: the administrator picks a new one instead. One no single
            # entity stands for, such as a trend with several sensors, is found by the entity it lost.
            replace = ("helper_source_replace", finding.object_id)
            return [("helper_source_prune", finding.object_id), replace] if finding.object_kind == "entity" else [replace]
    offered = _offer(hass, finding)
    return [offered] if offered else []


def _offer(hass: HomeAssistant, finding: Finding) -> tuple[str, str] | None:
    """(action, target) a finding could be repaired with, before checking that the edit can be made."""
    if finding.fix is not None or finding.agent_hidden:
        return None
    if finding.problem == "repair_open" and finding.params.get("domain") == "homeassistant" \
            and (action := ISSUE_ACTIONS.get(str(finding.params.get("translation_key")))) is not None:
        value = proposed(hass, action) if can_change_core(hass) else None
        return (action, value) if value else None
    if finding.section == "database" and finding.problem in ("entity_chatty", "entity_heavy") \
            and finding.manual == "yaml_edit":
        return "recorder_exclude", finding.object_id
    if finding.problem == "database_large" and finding.manual == "yaml_edit" \
            and isinstance(days := finding.evidence.get("history_days"), int) and days > RECORDER_DEFAULT_KEEP_DAYS:
        return "recorder_keep_days", str(RECORDER_DEFAULT_KEEP_DAYS)
    if finding.section == "references" and finding.object_kind == "group" and finding.manual == "yaml_edit":
        return "group_prune", finding.object_id
    if finding.problem == "customize_entity_missing" and finding.manual == "yaml_edit":
        return "customize_prune", finding.object_id
    if finding.problem == "notify_group_member_missing" and finding.manual == "yaml_edit":
        return "notify_group_prune", finding.object_id.removeprefix("notify.")
    if finding.problem == "alert_reference_missing" and finding.manual == "yaml_edit" \
            and finding.object_id.startswith("alert."):
        watched_gone = any(isinstance(part, dict) and part.get("field") == "entity_id"
                           for part in finding.evidence.get("missing_parts") or [])
        return ("alert_entity_replace" if watched_gone else "alert_prune"), finding.object_id.removeprefix("alert.")
    if finding.problem == UNUSED_INTEGRATION and finding.manual == "remove_unused_integration":
        return "integration_remove", finding.object_id
    if finding.problem == "exposure_trusted_networks" and finding.manual == "yaml_edit":
        return "trusted_networks_remove", finding.object_id
    if finding.problem in ("secret_in_yaml", "secret_in_url") and finding.manual == "use_secrets":
        return "secret_move", finding.object_id
    if finding.object_kind == FRONTEND_CODE and finding.problem == REMOTE_CODE and finding.manual == "remote_code_yaml":
        return "remote_code_remove", finding.object_id
    if finding.section == "references" and finding.problem in ("resource_missing", "resource_duplicate") \
            and finding.manual in ("remove_resource", "yaml_edit"):
        url = finding.evidence.get("url") if finding.problem == "resource_missing" else \
            _duplicate_to_remove([str(item) for item in finding.evidence.get("urls") or []])
        if not isinstance(url, str) or not url:
            return None
        if finding.manual == "yaml_edit":
            return "resource_remove", f"yaml:{url}"
        return "resource_remove", f"storage:{url}"
    # Its files are missing or unreadable (health/sections.py): the Marketplace can download them again.
    if finding.problem == "integration_broken" and finding.manual == "reinstall_integration":
        return "reinstall_integration", str(finding.params.get("domain") or "")
    return None


def _template_spots(finding: Finding) -> list[str]:
    """Where in its YAML template entry a finding's broken reference or template text sits."""
    evidence = finding.evidence
    return [str(item.get("path")) for key in ("refs", "spots") for item in evidence.get(key) or []
            if isinstance(item, dict) and isinstance(item.get("path"), str)]


async def _offer_template_fix(hass: HomeAssistant, finding: Finding) -> None:
    """A YAML template entry's finding becomes an agent fix of exactly its spots, when they can be found."""
    spots = _template_spots(finding)
    if not spots or finding.object_kind != "template" or finding.manual != "yaml_edit" or finding.fix is not None:
        return
    entry = er.async_get(hass).async_get(finding.object_id)
    unique_id = entry.unique_id if entry is not None and entry.platform == "template" else None
    try:
        rel, paths = await hass.async_add_executor_job(plan_template_spots, hass, finding.object_id, unique_id, spots)
    except RepairBlocked as exc:
        finding.evidence["repair_blocked"] = {"file": exc.rel, **({"line": exc.line} if exc.line else {})}
        return
    except RepairRefused:
        return
    finding.fix = {"kind": "edit_yaml_template", "tool": "patch_yaml_config", "target": rel, "paths": paths,
                   "manual": "yaml_edit"}
    finding.manual = None


async def _plan_offer(hass: HomeAssistant, data: Any, finding: Finding) -> tuple[str, str, Any] | None:
    """The first repair of a finding whose edit can be made, as (action, target, plan). A file that itself blocks
    the edit is named in the finding, so the administrator can clear it."""
    for action, target in _offers(hass, finding):
        if not target or len(target) > _TARGET_MAX:
            continue
        try:
            return action, target, await PLANS[action](target, hass, data, finding)
        except RepairBlocked as exc:
            finding.evidence["repair_blocked"] = {"file": exc.rel, **({"line": exc.line} if exc.line else {})}
            return None
        except RepairRefused:
            continue
        except Exception:  # one finding's failure leaves it manual and the others still offered
            _LOGGER.warning("Could not check the %s repair for a Health finding", action, exc_info=True)
            return None
    return None


def _choose(hass: HomeAssistant, finding: Finding, data: Any, action: str, target: str, plan: Any) -> dict[str, Any]:
    """What a fix the administrator chooses carries: the list, what it replaces, and whether it waits for a restart."""
    names: dict[str, str] = {}
    missing: str | None
    if action == "template_reference_replace":
        _entity, kind, ident = target.split(":", 2)
        missing = ident
        choices, total, names = _reference_choices(hass, kind, ident, finding.object_id)
    else:
        missing = _gone_part(finding, data, finding.problem, finding.object_id,
                             "entity_id" if action == "alert_entity_replace" else None)
        choices, total = _choices(hass, missing, {finding.object_id})
    return {"choose": True, "choices": choices, "choices_total": total, "replaces": missing, "restart": plan.restart,
            **({"choice_names": names} if names else {})}


async def offer_health_repairs(hass: HomeAssistant, data: Any, findings: list[Finding]) -> None:
    """Give each finding a repair can fix exactly its fix; the rest keep their manual step. Changes nothing."""
    for finding in findings:
        if (offer := await _plan_offer(hass, data, finding)) is not None:
            action, target, plan = offer
            finding.fix = {**security_fix(action, target),
                           **(_choose(hass, finding, data, action, target, plan) if action in CHOICE_ACTIONS else {})}
            finding.manual = None
        elif finding.object_kind == "template" and not finding.agent_hidden and finding.problem not in _TEMPLATE_IDS:
            try:
                await _offer_template_fix(hass, finding)
            except Exception:  # one finding's failure leaves it manual and the others still offered
                _LOGGER.warning("Could not check the template fix for a Health finding", exc_info=True)


def register_health_repairs() -> None:
    """Bind every Pro Health repair action and the scan hook that offers them."""
    for action in PLANS:
        register_health_repair(action, _repair(action))
    register_health_finding_fixer(offer_health_repairs)
