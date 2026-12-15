"""Health repairs that edit one YAML file: plan the exact edit, or refuse.

recorder_exclude adds an entity to ``recorder: exclude: entities:``; recorder_keep_days shortens a
longer ``recorder: purge_keep_days`` to Home Assistant's default; group_prune removes the members
of a YAML group that no longer exist; trusted_networks_remove removes one trusted_networks entry
from ``homeassistant: auth_providers:`` and never leaves no password sign-in; resource_remove takes
out one dashboard resource entry by its exact address; remote_code_remove
removes one address on another site from ``frontend: extra_module_url`` (or its ES5 sibling),
``lovelace: resources`` or ``panel_custom``; customize_prune removes ``homeassistant: customize:``
entries for entities that are gone; notify_group_prune removes the members of a legacy notify group
whose notify action is gone; alert_prune removes an alert's notifiers whose notify action is gone;
helper_source_prune removes the gone sources of a YAML helper that reads a list of them;
alert_entity_replace, helper_source_replace and template_reference_replace write what an administrator
picked in place of one that is gone. Each planner runs in the executor over the files as they are now and is given what it
needs from the running Home Assistant.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from difflib import SequenceMatcher
import json
import re
from typing import Any

from homeassistant.core import HomeAssistant, valid_entity_id
from homeassistant.util import slugify
from homeassistant.helpers.entityfilter import INCLUDE_EXCLUDE_BASE_FILTER_SCHEMA, convert_include_exclude_filter

from ..health.frontend_code import remote_address
from ..health.reference_checks import entity_references, id_references
from ..health.setting_references import HELPER_DOMAINS, HELPER_ENTITY_DOMAIN, HELPER_SOURCES, source_spots
from ..yaml_includes import CONFIGURATION_YAML
from .health_repair_yaml import (
    Edit, Mount, RepairRefused, block_list, check_repair_edit, locate_domain, packages_may_define, parse_repair_yaml,
    patch_repair_text, remove_item,
)

_RESTART = "Restart Home Assistant for this to take effect."
_PROTECTED_AUTH = frozenset({"homeassistant.auth_providers"})
# Where each source of a remote-code finding is written, and the protected key that list is.
_MODULE_KEYS = ("extra_module_url", "extra_js_url_es5")


# recorder_exclude ------------------------------------------------------------------------------

def _excluded(conf: dict, entity_id: str) -> bool:
    """Whether a recorder configuration's include and exclude filters leave the entity out."""
    filters: dict[str, Any] = {}
    for key in ("include", "exclude"):
        value = conf.get(key)
        if value is None:
            continue
        if not isinstance(value, dict):
            raise RepairRefused(f"recorder {key} is not a mapping, so a repair cannot read it exactly.")
        filters[key] = {name: item for name, item in value.items() if name != "event_types"}
    try:
        entity_filter = convert_include_exclude_filter(INCLUDE_EXCLUDE_BASE_FILTER_SCHEMA(filters))
    except Exception:  # an invalid or tagged filter: Home Assistant would refuse it too
        raise RepairRefused("The recorder include or exclude settings cannot be read exactly; edit them by hand.") from None
    return not entity_filter(entity_id)


def plan_recorder_exclude(hass: HomeAssistant, entity_id: str) -> Edit:
    """Add an entity to the Recorder's excluded entities, creating the keys it needs."""
    if not valid_entity_id(entity_id):
        raise RepairRefused("The target is not an entity ID.")
    mount = locate_domain(hass, "recorder")
    prefix = list(mount.prefix)
    conf = mount.value()
    line = f"entities:\n  - {entity_id}"
    nested = f"exclude:\n  entities:\n    - {entity_id}"
    if not mount.present:
        if packages_may_define(mount.root):
            raise RepairRefused("configuration.yaml has no recorder key and a package may define one; edit it by hand.")
        after, subject, op = patch_repair_text(mount.text, "set", prefix, nested), "recorder", "set"
    elif conf is None:
        if prefix:
            after, subject, op = patch_repair_text(mount.text, "set", prefix, nested), "recorder", "set"
        else:
            after, subject, op = patch_repair_text(mount.text, "set", ["exclude"], line), "recorder.exclude", "set"
    elif not isinstance(conf, dict):
        raise RepairRefused("The recorder configuration is not a mapping of keys.")
    else:
        if _excluded(conf, entity_id):
            raise RepairRefused("The Recorder already leaves this entity out.")
        after, subject, op = _add_exclusion(mount, conf, prefix, entity_id, line)
    new_conf = parse_repair_yaml(after, mount.rel)
    new_conf = new_conf.get("recorder") if mount.prefix else new_conf
    if not isinstance(new_conf, dict) or not _excluded(new_conf, entity_id):
        raise RepairRefused("The recorder include list names this entity, so excluding it would change nothing.")
    check_repair_edit(mount, after)
    return Edit("recorder_exclude", entity_id, mount.path, mount.rel, mount.text, after,
                summary_params={"entity_id": entity_id, "file": mount.rel},
                preview={"entity_id": entity_id, "restart_required": True},
                result={"excluded_entity": entity_id, "restart_required": True, "stored_rows_kept": True,
                        "note": "Home Assistant must restart before the Recorder stops recording this entity. Rows "
                                "already stored stay until they are purged."},
                version_op=op, version_subject=subject)


def _add_exclusion(mount: Mount, conf: dict, prefix: list, entity_id: str, line: str) -> tuple[str, str, str]:
    """(text, changed key, op) adding the entity under an existing recorder mapping."""
    exclude = conf.get("exclude")
    if exclude is None:
        return patch_repair_text(mount.text, "set", [*prefix, "exclude"], line), "recorder.exclude", "set"
    if not isinstance(exclude, dict):
        raise RepairRefused("recorder exclude is not a mapping of keys.")
    entities = exclude.get("entities")
    path = [*prefix, "exclude", "entities"]
    subject = "recorder.exclude.entities"
    if entities is None:
        return patch_repair_text(mount.text, "set", path, f"- {entity_id}"), subject, "set"
    if isinstance(entities, str):
        members = [item.strip() for item in entities.split(",") if item.strip()]
        return patch_repair_text(mount.text, "set", path, block_list([*members, entity_id])), subject, "set"
    if not isinstance(entities, list) or not all(isinstance(item, str) for item in entities):
        raise RepairRefused("recorder exclude entities is not a list of entity IDs.")
    try:
        return patch_repair_text(mount.text, "append", path, entity_id), subject, "append"
    except RepairRefused:  # a list written in flow style: rewrite that one key as a block list
        return patch_repair_text(mount.text, "set", path, block_list([*entities, entity_id])), subject, "set"


# recorder_keep_days ----------------------------------------------------------------------------

# Home Assistant's own purge_keep_days default, the length a repair shortens a longer one to.
RECORDER_DEFAULT_KEEP_DAYS = 10


def plan_recorder_keep_days(hass: HomeAssistant, target: str) -> Edit:
    """Set a ``recorder: purge_keep_days`` written longer than Home Assistant's default back to it."""
    if target != str(RECORDER_DEFAULT_KEEP_DAYS):
        raise RepairRefused(f"The Recorder's history can only be set back to {RECORDER_DEFAULT_KEEP_DAYS} days.")
    mount = locate_domain(hass, "recorder")
    conf = mount.value()
    if not mount.present or not isinstance(conf, dict) or "purge_keep_days" not in conf:
        raise RepairRefused("The Recorder's history length is not written in YAML, so there is nothing to shorten.")
    current = conf["purge_keep_days"]
    if not isinstance(current, int) or isinstance(current, bool):
        raise RepairRefused("recorder purge_keep_days is not a plain number of days; edit it by hand.")
    if current <= RECORDER_DEFAULT_KEEP_DAYS:
        raise RepairRefused("The Recorder already keeps no more than the default history.")
    after = patch_repair_text(mount.text, "set", [*mount.prefix, "purge_keep_days"], str(RECORDER_DEFAULT_KEEP_DAYS))
    new_conf = parse_repair_yaml(after, mount.rel)
    new_conf = new_conf.get("recorder") if mount.prefix else new_conf
    if not isinstance(new_conf, dict) or new_conf.get("purge_keep_days") != RECORDER_DEFAULT_KEEP_DAYS:
        raise RepairRefused("The change cannot be made exactly; edit purge_keep_days by hand.")
    check_repair_edit(mount, after)
    days = RECORDER_DEFAULT_KEEP_DAYS
    return Edit("recorder_keep_days", target, mount.path, mount.rel, mount.text, after,
                summary_params={"days": days, "previous_days": current, "file": mount.rel},
                preview={"days": days, "previous_days": current, "restart_required": True},
                result={"purge_keep_days": days, "previous_days": current, "restart_required": True,
                        "note": "Home Assistant must restart before the Recorder keeps the shorter history. The "
                                "next nightly purge then removes the older state rows; long-term statistics stay."},
                version_op="set", version_subject="recorder.purge_keep_days")


# group_prune -----------------------------------------------------------------------------------

def _members(value: Any) -> list[str] | None:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    return None


def _prune_list(mount: Mount, path: list, raw: Any, gone: list[int], kept: list[str]) -> tuple[str, str]:
    """The file with the items at ``gone`` taken out of the list at ``path``, and the change's version op.
    A comma-separated string or a flow-style list is written again whole."""
    after = mount.text
    if isinstance(raw, list):
        try:
            for index in reversed(gone):
                after = patch_repair_text(after, "remove", [*path, index])
            return after, "remove"
        except RepairRefused:  # flow style: rewrite that one key
            return patch_repair_text(mount.text, "set", path, block_list(kept)), "set"
    return patch_repair_text(mount.text, "set", path, ", ".join(kept)), "set"


def plan_group_prune(hass: HomeAssistant, group_id: str, named: Collection[str], known: Collection[str],
                     after_write: Callable[..., Any] | None = None) -> Edit:
    """Remove the members a finding names that still name no entity; never every member."""
    mount = locate_domain(hass, "group")
    groups = mount.value()
    if not mount.present or not isinstance(groups, dict) or group_id not in groups:
        raise RepairRefused("This group is not defined in configuration.yaml or the one file group loads.")
    conf = groups[group_id]
    base = [*mount.prefix, group_id]
    path = [*base, "entities"] if isinstance(conf, dict) else base
    raw = conf.get("entities") if isinstance(conf, dict) else conf
    members = _members(raw)
    if members is None:
        raise RepairRefused("This group's members are not a list of entity IDs.")
    wanted = {item.lower() for item in named}
    gone = [index for index, member in enumerate(members)
            if member.lower() in wanted and member.lower() not in known]
    if not gone:
        raise RepairRefused("None of the members this finding names is missing any more.")
    if len(gone) == len(members):
        raise RepairRefused("Every member of this group is missing; remove the group by hand.")
    kept = [member for index, member in enumerate(members) if index not in gone]
    after, op = _prune_list(mount, path, raw, gone, kept)
    check_repair_edit(mount, after)
    removed = [members[index] for index in gone]
    return Edit("group_prune", group_id, mount.path, mount.rel, mount.text, after,
                summary_params={"group": group_id, "count": len(removed), "file": mount.rel},
                preview={"group": group_id, "removed": removed, "kept": len(kept)},
                result={"group": group_id, "removed_members": removed},
                version_op=op, version_subject=f"group.{group_id}", after_write=after_write)


# customize_prune -------------------------------------------------------------------------------

def plan_customize_prune(hass: HomeAssistant, named: Collection[str], known: Collection[str],
                         after_write: Callable[..., Any] | None = None) -> Edit:
    """Remove the customize entries a finding names that still name no entity; the whole key when none is left."""
    mount = locate_domain(hass, "homeassistant")
    core = mount.value()
    customize = core.get("customize") if mount.present and isinstance(core, dict) else None
    if not isinstance(customize, dict):
        raise RepairRefused("customize is not written in configuration.yaml or the file homeassistant loads.")
    wanted = {item.lower() for item in named}
    gone = [key for key in customize if isinstance(key, str) and key.lower() in wanted and key.lower() not in known]
    if not gone:
        raise RepairRefused("None of the entries this finding names is gone any more.")
    path = [*mount.prefix, "customize"]
    after = mount.text
    if len(gone) == len(customize):
        after = patch_repair_text(after, "remove", path)
    else:
        for key in gone:
            after = patch_repair_text(after, "remove", [*path, key])
    check_repair_edit(mount, after)
    return Edit("customize_prune", "customize", mount.path, mount.rel, mount.text, after,
                summary_params={"count": len(gone), "file": mount.rel}, preview={"removed": gone},
                result={"removed_entries": gone}, version_op="remove", version_subject="homeassistant.customize",
                after_write=after_write)


# notify_group_prune ----------------------------------------------------------------------------

def _member_action(member: Any) -> str | None:
    """The notify action a group member names: ``action``, or ``service`` as older files write it."""
    if not isinstance(member, dict):
        return None
    value = member.get("action", member.get("service"))
    return value if isinstance(value, str) and value else None


def plan_notify_group_prune(hass: HomeAssistant, name: str, named: Collection[str], actions: Collection[str],
                            after_write: Callable[..., Any] | None = None) -> Edit:
    """Remove the members of legacy notify group ``notify.<name>`` whose notify action the finding names and
    that is still gone; never every member."""
    mount = locate_domain(hass, "notify")
    entries = mount.value()
    if not mount.present or not isinstance(entries, list):
        raise RepairRefused("notify is not written as a list in configuration.yaml or the file notify loads.")
    matches = [index for index, entry in enumerate(entries) if isinstance(entry, dict)
               and entry.get("platform") == "group" and slugify(str(entry.get("name") or "")) == name]
    if len(matches) != 1:
        raise RepairRefused("This notify group is not written exactly once in configuration.yaml or the file notify loads.")
    index = matches[0]
    members = entries[index].get("services")
    if not isinstance(members, list):
        raise RepairRefused("This notify group's members are not a list.")
    wanted = {item.removeprefix("notify.") for item in named}
    gone = [position for position, member in enumerate(members)
            if (action := _member_action(member)) in wanted and action not in actions]
    if not gone:
        raise RepairRefused("None of the members this finding names is gone any more.")
    if len(gone) == len(members):
        raise RepairRefused("Every member of this group is gone; remove the group by hand.")
    after = mount.text
    for position in reversed(gone):
        after = patch_repair_text(after, "remove", [*mount.prefix, index, "services", position])
    check_repair_edit(mount, after)
    removed = [f"notify.{_member_action(members[position])}" for position in gone]
    return Edit("notify_group_prune", name, mount.path, mount.rel, mount.text, after,
                summary_params={"group": f"notify.{name}", "count": len(removed), "file": mount.rel},
                preview={"group": f"notify.{name}", "removed": removed, "kept": len(members) - len(removed)},
                result={"group": f"notify.{name}", "removed_members": removed},
                version_op="remove", version_subject=f"notify.{name}", after_write=after_write)


# alert_prune -----------------------------------------------------------------------------------

def plan_alert_prune(hass: HomeAssistant, object_id: str, named: Collection[str], actions: Collection[str],
                     known: Collection[str]) -> Edit:
    """Remove the notifiers of ``alert.<object_id>`` whose notify action the finding names and that is still
    gone; never every notifier. An alert whose watched entity is gone needs a new one chosen by hand.
    Home Assistant has no alert reload, so the change waits for a restart."""
    mount = locate_domain(hass, "alert")
    alerts = mount.value()
    if not mount.present or not isinstance(alerts, dict) or not isinstance(alerts.get(object_id), dict):
        raise RepairRefused("This alert is not written in configuration.yaml or the one file alert loads.")
    conf = alerts[object_id]
    watched = conf.get("entity_id")
    if isinstance(watched, str) and watched.lower() not in known:
        raise RepairRefused("The entity this alert watches is gone too; choose a new one by hand.")
    notifiers = conf.get("notifiers")
    if not isinstance(notifiers, list) or not all(isinstance(item, str) for item in notifiers):
        raise RepairRefused("This alert's notifiers are not a list of notify action names.")
    wanted = {item.removeprefix("notify.") for item in named}
    gone = [index for index, name in enumerate(notifiers) if name in wanted and name not in actions]
    if not gone:
        raise RepairRefused("None of the notifiers this finding names is gone any more.")
    if len(gone) == len(notifiers):
        raise RepairRefused("Every notifier of this alert is gone; choose a new one by hand.")
    kept = [name for index, name in enumerate(notifiers) if index not in gone]
    after, op = _prune_list(mount, [*mount.prefix, object_id, "notifiers"], notifiers, gone, kept)
    check_repair_edit(mount, after)
    removed = [f"notify.{notifiers[index]}" for index in gone]
    return Edit("alert_prune", object_id, mount.path, mount.rel, mount.text, after,
                summary_params={"alert": f"alert.{object_id}", "count": len(removed), "file": mount.rel},
                preview={"alert": f"alert.{object_id}", "removed": removed, "kept": len(kept), "restart_required": True},
                result={"alert": f"alert.{object_id}", "removed_notifiers": removed, "restart_required": True},
                version_op=op, version_subject=f"alert.{object_id}", restart=True)


# helper_source_prune ---------------------------------------------------------------------------

# YAML helper platforms whose sources are a list that still works with fewer members, and that key.
HELPER_SOURCE_LISTS = {"min_max": "entity_ids", "group": "entities"}


def plan_helper_source_prune(hass: HomeAssistant, entity_id: str, registered: tuple[str, str | None] | None,
                             named: Collection[str], known: Collection[str],
                             after_write: Callable[..., Any] | None = None) -> Edit:
    """Remove the sources of the YAML helper behind ``entity_id`` that the finding names and that are still
    gone; never every source. ``registered`` is the entity's (platform, unique id) when the entity registry
    has it; else the entry is the one whose name Core derives the entity ID from. Only platforms whose
    sources are a list (HELPER_SOURCE_LISTS) are repaired: a helper with one source needs a new one chosen
    by hand."""
    domain, _, object_id = entity_id.partition(".")
    if not object_id or (registered is not None and registered[0] not in HELPER_SOURCE_LISTS):
        raise RepairRefused("This helper reads one source, so a new one has to be chosen by hand.")
    mount = locate_domain(hass, domain)
    entries = mount.value()
    if not mount.present or not isinstance(entries, list):
        raise RepairRefused(f"{domain} is not written as a list in configuration.yaml or the file {domain} loads.")

    def written(entry: dict) -> bool:
        if registered is not None:
            platform, unique_id = registered
            return entry.get("platform") == platform and (
                entry.get("unique_id") == unique_id if unique_id is not None
                else slugify(str(entry.get("name") or "")) == object_id)
        return entry.get("platform") in HELPER_SOURCE_LISTS and slugify(str(entry.get("name") or "")) == object_id

    matches = [index for index, entry in enumerate(entries) if isinstance(entry, dict) and written(entry)]
    if len(matches) != 1:
        raise RepairRefused("This helper is not written exactly once in configuration.yaml or the file "
                            f"{domain} loads.")
    index = matches[0]
    platform = str(entries[index]["platform"])
    key = HELPER_SOURCE_LISTS.get(platform)
    if key is None:
        raise RepairRefused("This helper reads one source, so a new one has to be chosen by hand.")
    raw = entries[index].get(key)
    members = _members(raw)
    if members is None:
        raise RepairRefused("This helper's sources are not a list of entity IDs.")
    wanted = {item.lower() for item in named}
    gone = [position for position, member in enumerate(members)
            if member.lower() in wanted and member.lower() not in known]
    if not gone:
        raise RepairRefused("None of the sources this finding names is gone any more.")
    if len(gone) == len(members):
        raise RepairRefused("Every source of this helper is gone; choose new ones by hand.")
    kept = [member for position, member in enumerate(members) if position not in gone]
    after, op = _prune_list(mount, [*mount.prefix, index, key], raw, gone, kept)
    check_repair_edit(mount, after)
    removed = [members[position] for position in gone]
    return Edit("helper_source_prune", entity_id, mount.path, mount.rel, mount.text, after,
                summary_params={"helper": entity_id, "count": len(removed), "file": mount.rel},
                preview={"helper": entity_id, "removed": removed, "kept": len(kept)},
                result={"helper": entity_id, "removed_sources": removed},
                version_op=op, version_subject=entity_id,
                after_write=None if after_write is None else (lambda hass: after_write(hass, platform)))


# alert_entity_replace and helper_source_replace: a value the administrator picked ------------------

def _write_pick(text: str, entry: Any, at: list, steps: Sequence[str | int], choice: str) -> str:
    """The file with ``choice`` at one spot of ``entry``, which is written at ``at``. One item of a list written on
    one line has no line of its own to change, so that list is written again with the pick in its place."""
    try:
        return patch_repair_text(text, "set", [*at, *steps], choice)
    except RepairRefused:
        held: Any = entry
        for step in steps[:-1]:
            held = held[step]
        if not isinstance(held, list) or not all(isinstance(item, str) for item in held):
            raise
        items = [choice if index == steps[-1] else item for index, item in enumerate(held)]
        return patch_repair_text(text, "set", [*at, *steps[:-1]], json.dumps(items, ensure_ascii=False))


def plan_alert_entity_replace(hass: HomeAssistant, object_id: str, choice: str, known: Collection[str]) -> Edit:
    """Point ``alert.<object_id>`` at the entity the administrator picked, in place of a watched entity that is
    gone. Home Assistant has no alert reload, so the change waits for a restart."""
    mount = locate_domain(hass, "alert")
    alerts = mount.value()
    if not mount.present or not isinstance(alerts, dict) or not isinstance(alerts.get(object_id), dict):
        raise RepairRefused("This alert is not written in configuration.yaml or the one file alert loads.")
    watched = alerts[object_id].get("entity_id")
    if not isinstance(watched, str):
        raise RepairRefused("This alert's watched entity is not written as one entity ID.")
    if watched.lower() in known:
        raise RepairRefused("The entity this alert watches exists again.")
    if choice not in known or choice.lower() == watched.lower():
        raise RepairRefused("The chosen entity does not exist.")
    after = patch_repair_text(mount.text, "set", [*mount.prefix, object_id, "entity_id"], choice)
    check_repair_edit(mount, after)
    return Edit("alert_entity_replace", object_id, mount.path, mount.rel, mount.text, after,
                summary_params={"alert": f"alert.{object_id}", "entity_id": choice, "file": mount.rel},
                preview={"alert": f"alert.{object_id}", "replaced": watched, "with": choice, "restart_required": True},
                result={"alert": f"alert.{object_id}", "replaced": watched, "with": choice, "restart_required": True},
                version_op="set", version_subject=f"alert.{object_id}.entity_id", restart=True, chosen=choice)


def _yaml_helpers(mount: Mount) -> list[tuple[str, int | str, dict]]:
    """(platform, index or key, entry) for each helper Health reads that this file writes under its domain."""
    value = mount.value() if mount.present else None
    items: list[tuple[int | str, Any]] = (
        list(value.items()) if isinstance(value, dict) and mount.domain in HELPER_DOMAINS
        else list(enumerate(value)) if isinstance(value, list) else [])
    helpers = [(mount.domain if mount.domain in HELPER_DOMAINS else str(entry.get("platform")), key, entry)
               for key, entry in items if isinstance(entry, dict)]
    return [item for item in helpers if item[0] in HELPER_DOMAINS or (mount.domain, item[0]) in HELPER_SOURCES]


def plan_helper_source_replace(hass: HomeAssistant, object_id: str, registered: tuple[str, str | None] | None,
                               missing: str, choice: str, known: Collection[str], reloadable: Collection[str],
                               after_write: Callable[..., Any] | None = None) -> Edit:
    """Point one YAML helper at the entity the administrator picked, wherever it reads ``missing``, which is gone.

    ``object_id`` is the finding's: the helper's entity, with ``registered`` its (platform, unique id), or
    ``domain.platform:key`` for a helper no one entity stands for. The helper must be written exactly once.
    An integration in ``reloadable`` is reloaded; any other change waits for a restart."""
    place, _, written_key = object_id.partition(":")
    domain, _, name = place.partition(".")
    if written_key:
        domains = [domain]
    elif registered is not None:
        domains = [registered[0] if registered[0] in HELPER_DOMAINS else domain]
    else:
        domains = [domain, *(item for item, made in HELPER_ENTITY_DOMAIN.items() if made == domain)]

    def named(platform: str, key: int | str, entry: dict) -> bool:
        if written_key:  # a list position counts packages too, so the gone entity tells list entries apart
            return platform == name and (isinstance(key, int) or key == written_key)
        if registered is not None and registered[1] is not None:
            return platform == registered[0] and entry.get("unique_id") == registered[1]
        return slugify(str(entry.get("name") or (key if isinstance(key, str) else ""))) == name

    found: list[tuple[Mount, str, int | str, dict, list[tuple[str | int, ...]]]] = []
    refusal: RepairRefused | None = None
    for item in domains:
        try:
            mount = locate_domain(hass, item)
        except RepairRefused as exc:
            refusal = refusal or exc
            continue
        for platform, key, entry in _yaml_helpers(mount):
            sources = HELPER_DOMAINS.get(platform) if item in HELPER_DOMAINS else HELPER_SOURCES.get((item, platform))
            spots = [steps for source in sources or () for steps, value in source_spots(entry, source)
                     if value.lower() == missing.lower()]
            if spots and named(platform, key, entry):
                found.append((mount, platform, key, entry, spots))
    if len(found) != 1:
        raise refusal or RepairRefused("No helper written exactly once in configuration.yaml or the file its domain "
                                       "loads still reads the missing entity. Run the checkup again.")
    mount, platform, key, entry, spots = found[0]
    if missing.lower() in known:
        raise RepairRefused("This helper's source exists again.")
    if choice not in known or choice == object_id or choice.partition(".")[0] != missing.lower().partition(".")[0]:
        raise RepairRefused("The chosen entity does not exist, or is of another type.")
    after = mount.text
    for steps in spots:
        after = _write_pick(after, entry, [*mount.prefix, key], steps, choice)
    check_repair_edit(mount, after)
    restart = platform not in reloadable
    waits = {"restart_required": True} if restart else {}
    return Edit("helper_source_replace", object_id, mount.path, mount.rel, mount.text, after,
                summary_params={"helper": object_id, "entity_id": choice, "file": mount.rel},
                preview={"helper": object_id, "replaced": missing, "with": choice, **waits},
                result={"helper": object_id, "replaced": missing, "with": choice, **waits},
                version_op="set", version_subject=object_id, chosen=choice, restart=restart,
                summary="helper_source_replace_restart" if restart else "",
                after_write=None if restart or after_write is None else (lambda hass: after_write(hass, platform)))


def replacement_choices(missing: str, entity_ids: Collection[str], exclude: Collection[str],
                        limit: int = 12) -> dict[str, Any]:
    """Entities of the missing one's domain, most alike first, for the administrator to pick from (``choices``),
    and how many there are in all (``total``), so a caller can tell the list was cut to ``limit``."""
    domain, _, name = missing.lower().partition(".")
    pool = [item for item in entity_ids if item.partition(".")[0] == domain and item not in exclude]
    scored = sorted(pool, key=lambda item: (-SequenceMatcher(None, name, item.partition(".")[2]).ratio(), item))
    return {"choices": scored[:limit], "total": len(scored)}


# YAML template entries -------------------------------------------------------------------------

# Keys of a template entry that hold its trigger and actions, not the entities it makes. A spot under one
# is never the agent's to change: what an action names it can drive, which needs every such entity in the key's
# write scope, wider than a Health grant reaches. An ID there is replaced by the administrator's pick
# (plan_template_reference_replace).
_TEMPLATE_LOGIC_KEYS = frozenset({"trigger", "triggers", "condition", "conditions", "action", "actions", "variables"})
_SPOT_STEP = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def _spot_steps(spot: str) -> list[str | int] | None:
    """A finding's ``config.a[0].b`` spot as YAML path steps inside the entry, or None."""
    if not spot.startswith("config."):
        return None
    rest = spot.removeprefix("config.")
    steps: list[str | int] = []
    position = 0
    for match in _SPOT_STEP.finditer(rest):
        if match.start() != position and rest[position:match.start()] != ".":
            return None
        steps.append(match.group(1) if match.group(1) is not None else int(match.group(2)))
        position = match.end()
    return steps if steps and position == len(rest) else None


def _entry_makes(entry: dict, entity_id: str, unique_id: str | None) -> bool:
    """Whether a template entry makes ``entity_id``: by the unique id the registry holds, else by name."""
    domain, _, object_id = entity_id.partition(".")
    items = entry.get(domain)
    top = entry.get("unique_id")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        own = item.get("unique_id")
        if unique_id is not None and isinstance(own, str) and unique_id in (own, f"{top}-{own}"):
            return True
        if unique_id is None and slugify(str(item.get("name") or "")) == object_id:
            return True
    return False


def _template_entry(hass: HomeAssistant, entity_id: str, unique_id: str | None) -> tuple[Mount, int, dict]:
    """The file, position and text of the one template entry that makes ``entity_id``; refused unless it is
    written exactly once in configuration.yaml or the one file template loads."""
    mount = locate_domain(hass, "template")
    entries = mount.value()
    if not mount.present or not isinstance(entries, list):
        raise RepairRefused("template is not written as a list in configuration.yaml or the file template loads.")
    matches = [index for index, entry in enumerate(entries) if isinstance(entry, dict)
               and _entry_makes(entry, entity_id, unique_id)]
    if len(matches) != 1:
        raise RepairRefused("This template entity is not written exactly once in configuration.yaml or the file "
                            "template loads.")
    return mount, matches[0], entries[matches[0]]


def _device_automation(node: Any) -> bool:
    """Whether a step is a device trigger, condition or action, whose type belongs to the device it names."""
    return isinstance(node, dict) and ("device" in (node.get("trigger"), node.get("platform"), node.get("condition"))
                                       or all(key in node for key in ("device_id", "domain", "type")))


def plan_template_reference_replace(hass: HomeAssistant, entity_id: str, unique_id: str | None, kind: str, missing: str,
                                    choice: str, label: str, known: Collection[str],
                                    after_write: Callable[..., Any] | None = None) -> Edit:
    """Write the entity, device, area, floor or label (``kind``) the administrator picked wherever the template entry
    that makes ``entity_id`` names ``missing`` by its ID, then reload templates.

    ``label`` names the pick for Review, and ``known`` holds every ID of that kind there is now. A device
    trigger, condition or action is refused: its type and entity belong to the device it names."""
    mount, index, entry = _template_entry(hass, entity_id, unique_id)
    if missing in known:
        raise RepairRefused("What this finding names exists again.")
    if choice not in known:
        raise RepairRefused("The chosen replacement does not exist.")
    named = entity_references(entry) if kind == "entity" else id_references(entry)
    after, spots = mount.text, 0
    for path, found, ident in named:
        if found != kind or (ident.lower() if kind == "entity" else ident) != missing:
            continue
        if (steps := _spot_steps(path)) is None:
            raise RepairRefused("A spot this finding names cannot be located exactly; edit it by hand.")
        step: Any = entry
        for at in steps[:-2] if isinstance(steps[-1], int) else steps[:-1]:
            step = step[at]
        if _device_automation(step):
            raise RepairRefused("A device trigger, condition or action depends on its device; choose a new one by hand.")
        after, spots = _write_pick(after, entry, [*mount.prefix, index], steps, choice), spots + 1
    if not spots:
        raise RepairRefused("The template entry no longer names what is missing. Run the checkup again.")
    check_repair_edit(mount, after)
    return Edit("template_reference_replace", f"{entity_id}:{kind}:{missing}", mount.path, mount.rel, mount.text, after,
                summary_params={"entity": entity_id, "value": label, "file": mount.rel},
                preview={"entity": entity_id, "kind": kind, "replaced": missing, "with": label, "spots": spots},
                result={"entity": entity_id, "kind": kind, "replaced": missing, "with": choice, "spots": spots},
                version_op="set", version_subject=entity_id, chosen=choice, after_write=after_write)


def plan_template_spots(hass: HomeAssistant, entity_id: str, unique_id: str | None,
                        spots: Collection[str]) -> tuple[str, list[str]]:
    """The file and the YAML paths of a template entry's spots that hold text, for an agent fix of them.

    Refused unless the entry is written exactly once in configuration.yaml or the one file template loads,
    and every spot is a text value in the definition of an entity it makes, never under its triggers,
    conditions, actions or variables: a fix may only set text at these paths."""
    mount, index, entry = _template_entry(hass, entity_id, unique_id)
    paths: list[str] = []
    for spot in spots:
        steps = _spot_steps(spot)
        node: Any = entry
        for step in steps or []:
            if isinstance(step, int) and isinstance(node, list) and step < len(node):
                node = node[step]
            elif isinstance(step, str) and isinstance(node, dict) and step in node:
                node = node[step]
            else:
                node = None
        if steps is None or not isinstance(node, str):
            raise RepairRefused("A spot this finding names is not plain text in the file, so it needs a hand edit.")
        if steps[0] in _TEMPLATE_LOGIC_KEYS:
            raise RepairRefused("A spot this finding names is in the entry's triggers, conditions or actions, which "
                                "a Health fix does not change.")
        paths.append(json.dumps([*mount.prefix, index, *steps]))
    if not paths:
        raise RepairRefused("This finding names no spot in the entry.")
    return mount.rel, paths


# trusted_networks_remove -----------------------------------------------------------------------

def plan_trusted_networks_remove(hass: HomeAssistant, target: str) -> Edit:
    """Remove one trusted_networks provider; refused if no password provider would remain.

    When it is the only provider, auth_providers goes entirely, as Home Assistant then signs in
    with its own password provider (core_config); an empty list would leave no way to sign in.
    """
    kind, _, provider_id = target.partition(":")
    if kind != "trusted_networks":
        raise RepairRefused("The target does not name a trusted networks provider.")
    mount = locate_domain(hass, "homeassistant")
    core = mount.value()
    providers = core.get("auth_providers") if mount.present and isinstance(core, dict) else None
    if not isinstance(providers, list):
        raise RepairRefused("auth_providers is not a list in configuration.yaml or the file homeassistant loads.")
    matches = [index for index, item in enumerate(providers) if isinstance(item, dict)
               and item.get("type") == "trusted_networks" and str(item.get("id") or "") == provider_id]
    if len(matches) != 1:
        raise RepairRefused("This trusted networks provider is not written exactly once in auth_providers.")
    index = matches[0]
    remaining = [item for position, item in enumerate(providers) if position != index]
    if remaining and not any(isinstance(item, dict) and item.get("type") == "homeassistant" for item in remaining):
        raise RepairRefused("No Home Assistant password provider would remain, so nobody could sign in with a "
                            "password; edit auth_providers by hand.")
    after = remove_item(mount, mount.text, [*mount.prefix, "auth_providers"], index, len(providers))
    check_repair_edit(mount, after, _PROTECTED_AUTH)
    networks = providers[index].get("trusted_networks")
    shown = [str(item) for item in (networks if isinstance(networks, list) else [networks] if networks else [])]
    return Edit("trusted_networks_remove", target, mount.path, mount.rel, mount.text, after,
                summary_params={"file": mount.rel},
                preview={"networks": shown, "sign_in_asked": True, "auth_providers_removed": not remaining,
                         "restart_required": True},
                # Without the provider's ID, a name someone may have chosen.
                result={"removed_provider": kind, "restart_required": True,
                        "note": f"{_RESTART} Devices that signed in from these networks without a password will "
                                "be asked to sign in."},
                version_op="remove", version_subject="homeassistant.auth_providers")


# remote_code_remove ----------------------------------------------------------------------------

def _url_entries(mount: Mount, source: str) -> list[tuple[list, int, int, Any]]:
    """Each (list path, index, list length, value) where this source writes addresses."""
    conf = mount.value()
    prefix = list(mount.prefix)
    out: list[tuple[list, int, int, Any]] = []
    if source == "module" and isinstance(conf, dict):
        for key in _MODULE_KEYS:
            value = conf.get(key)
            items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
            # A single string is the key's whole value: removing it removes the key.
            out += [([*prefix, key], index, len(items), item) for index, item in enumerate(items)]
    elif source == "resource" and isinstance(conf, dict) and isinstance(conf.get("resources"), list):
        items = conf["resources"]
        out += [([*prefix, "resources"], index, len(items), item.get("url")) for index, item in enumerate(items)
                if isinstance(item, dict) and item.get("type") != "css"]
    elif source == "panel" and isinstance(conf, list):
        for index, item in enumerate(conf):
            if isinstance(item, dict):
                out += [(prefix, index, len(conf), item.get(key)) for key in ("module_url", "js_url")]
    return out


def plan_remote_code_remove(hass: HomeAssistant, target: str, own_hosts: set[str]) -> Edit:
    """Remove the one entry that loads this address; refused unless exactly one entry does."""
    source, _, url = target.partition(":")
    domain = {"module": "frontend", "resource": "lovelace", "panel": "panel_custom"}.get(source)
    if domain is None or not url:
        raise RepairRefused("The target does not name a frontend module, dashboard resource or panel address.")
    mount = locate_domain(hass, domain)
    if not mount.present:
        raise RepairRefused(f"{domain} is not in configuration.yaml, so this address is set somewhere a repair "
                            "cannot edit.")
    hits = [(path, index, length) for path, index, length, value in _url_entries(mount, source)
            if isinstance(value, str) and (address := remote_address(value, own_hosts)) and address["url"] == url]
    if len(hits) != 1:
        raise RepairRefused("This address is not written exactly once where a repair can remove it.")
    path, index, length = hits[0]
    after = remove_item(mount, mount.text, path, index, length)
    allowed = frozenset({"frontend.extra_module_url"} if source == "module" else
                        {"lovelace.resources"} if source == "resource" else set())
    check_repair_edit(mount, after, allowed)
    subject = ".".join(str(step) for step in ([domain] if mount.rel != CONFIGURATION_YAML else []) + path)
    return Edit("remote_code_remove", target, mount.path, mount.rel, mount.text, after,
                summary_params={"url": url, "file": mount.rel},
                preview={"source": source, "url": url, "restart_required": True},
                # The agent reads the result and may run on a cloud model, whose finding masks a home address.
                result={"source": source, "restart_required": True, "note": _RESTART},
                version_op="remove", version_subject=subject or domain)


# resource_remove (the YAML half) ----------------------------------------------------------------

def plan_resource_remove_yaml(hass: HomeAssistant, url: str) -> Edit:
    """Remove the one dashboard resource entry in YAML whose address is exactly this one; refused unless
    exactly one entry has it."""
    mount = locate_domain(hass, "lovelace")
    if not mount.present:
        raise RepairRefused("lovelace is not in configuration.yaml, so this resource is set somewhere a repair "
                            "cannot edit.")
    hits = [(path, index, length) for path, index, length, value in _url_entries(mount, "resource") if value == url]
    if len(hits) != 1:
        raise RepairRefused("This resource is not written exactly once where a repair can remove it.")
    path, index, length = hits[0]
    after = remove_item(mount, mount.text, path, index, length)
    check_repair_edit(mount, after, frozenset({"lovelace.resources"}))
    subject = ".".join(str(step) for step in (["lovelace"] if mount.rel != CONFIGURATION_YAML else []) + path)
    return Edit("resource_remove", f"yaml:{url}", mount.path, mount.rel, mount.text, after,
                summary_params={"url": url, "file": mount.rel},
                preview={"url": url, "restart_required": True},
                result={"url": url, "restart_required": True, "note": _RESTART},
                version_op="remove", version_subject=subject or "lovelace")

