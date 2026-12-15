"""The active edition: Phoenix MCP Pro.

The Pro build puts this file in place of the Marketplace edition's. Keep it import-light: tool
definitions and capability tables read it at import, so it names Pro's registration module
rather than importing it.
"""

from __future__ import annotations

from .edition_types import EDITION_PRO, EditionSpec
from .pro.ownership import async_setup_ownership_check
from .pro.split_hook import SPLIT_FILE_AUTHORING
from .pro.tool_defs import (
    ADD_ESPHOME_COMPONENT, CAP_CORE_CONFIG, CAP_DEBUG_READ, CAP_ESPHOME_WRITE, CAP_FILE_WRITE, CAP_YAML_WRITE,
    CAPABILITIES, CREATE_ESPHOME_DEVICE, DELETE_ESPHOME_AUTOMATION,
    DELETE_ESPHOME_YAML, PATCH_YAML_CONFIG, REINSTALL_INTEGRATION, RENAME_ESPHOME_DEVICE, RESTORE_ESPHOME_VERSION, SET_CORE_CONFIG,
    SET_ESPHOME_AUTOMATION, SET_ESPHOME_SECRET, SET_ESPHOME_YAML, SET_YAML_CONFIG, TOOL_ANNOTATIONS, TOOL_DEFS,
    TOOL_EXAMPLES, WRITE_FILE,
)

_NEEDS_BUILDER = "needs a running Device Builder; Pro's own tests approve it against a fake one"
_DEVICE_FILE = (
    "an ESPHome device file; the device runs its old firmware until an install, which the guardrails judge, and "
    "esphome_draft.esphome_reach_refusal judges the Home Assistant entities it names and the code it brings in"
)
_YAML_CONFIG = (
    "configuration text, actuating nothing until it runs; yaml_files.authoring_checks judges what the steps it "
    "adds reach, every entity its other configuration names and the guardrail on each automation, script or scene "
    "it changes, before the approval and again when the approved write or restore runs"
)

EDITION_SPEC = EditionSpec(
    name=EDITION_PRO,
    tool_defs=TOOL_DEFS,
    tool_annotations=TOOL_ANNOTATIONS,
    capabilities=CAPABILITIES,
    registration_module="pro.registration",
    async_setup=async_setup_ownership_check,
    versioned_resource_types=frozenset({"file", "yaml_config", "esphome_yaml"}),
    builder_commands=frozenset({
        "devices/update_config", "devices/archive", "devices/rename", "devices/add_component",
        "automations/upsert", "automations/delete", "devices/create", "version_history/restore",
        "config/set_secret",
    }),
    # The Marketplace's repository list and install, for reinstall_integration and its Health repair only.
    ws_commands=frozenset({"marketplace/repositories/list", "marketplace/repository/install"}),
    recovery_caps=(CAP_FILE_WRITE, CAP_YAML_WRITE),
    tool_examples=TOOL_EXAMPLES,
    approval_seeds={
        WRITE_FILE: {"path": "www/sweep.js", "content": "// sweep\n", "expected_hash": ""},
        SET_YAML_CONFIG: {"content": "logger:\n  default: info\n", "expected_hash": ""},
    },
    approval_sweep_exempt={
        PATCH_YAML_CONFIG: "needs the content_hash of a file read in the same Home Assistant run; Pro's own tests approve it",
        SET_ESPHOME_YAML: _NEEDS_BUILDER,
        DELETE_ESPHOME_YAML: _NEEDS_BUILDER,
        RENAME_ESPHOME_DEVICE: _NEEDS_BUILDER,
        ADD_ESPHOME_COMPONENT: _NEEDS_BUILDER,
        SET_ESPHOME_AUTOMATION: _NEEDS_BUILDER,
        DELETE_ESPHOME_AUTOMATION: _NEEDS_BUILDER,
        CREATE_ESPHOME_DEVICE: _NEEDS_BUILDER,
        RESTORE_ESPHOME_VERSION: _NEEDS_BUILDER,
        SET_ESPHOME_SECRET: "runs only with the value an approver types; Pro's own tests approve it",
        REINSTALL_INTEGRATION: "needs a Marketplace that installed the integration; Pro's own tests approve it",
        SET_CORE_CONFIG: "needs Core's config update, which Home Assistant before 2026.12 lacks; Pro's own tests approve it",
    },
    rule_exempt_tools={
        WRITE_FILE: "a text file under www/, themes/ or custom_templates/; it actuates nothing",
        SET_YAML_CONFIG: _YAML_CONFIG,
        PATCH_YAML_CONFIG: _YAML_CONFIG,
        SET_ESPHOME_YAML: _DEVICE_FILE,
        ADD_ESPHOME_COMPONENT: _DEVICE_FILE,
        SET_ESPHOME_AUTOMATION: _DEVICE_FILE,
        DELETE_ESPHOME_AUTOMATION: _DEVICE_FILE,
        RESTORE_ESPHOME_VERSION: _DEVICE_FILE,
        CREATE_ESPHOME_DEVICE: "a new ESPHome device file no device runs yet; the guardrails judge installing it",
        SET_ESPHOME_SECRET: "a value in the ESPHome secrets.yaml; a device uses it only after an install, which the guardrails judge",
        DELETE_ESPHOME_YAML: "archives an ESPHome device file; the device and its entities are untouched",
        SET_CORE_CONFIG: "Home Assistant's core configuration (location, time zone, units); it actuates no entity",
    },
    rule_exempt_actuators={
        "pro/files.py::_execute_write_file": "frontend.reload_themes after a theme file is written; no entity target",
        "pro/health_core_settings.py::_reload_core_config": "homeassistant.reload_core_config after a Health repair set a core setting; no entity target",
        "pro/yaml_files.py::_reload_health_templates": "template.reload after a Health grant's approved patch of a YAML template entry; no entity target",
        "pro/health_repairs.py::_reload_domain": "<integration>.reload (group, or a YAML helper's) after a Health repair removed or replaced missing members or sources; no entity target",
        "pro/health_repairs.py::_reload_core_config": "homeassistant.reload_core_config after a Health repair removed customize entries; no entity target",
    },
    file_writers={
        ("pro.files", "_write_text"): "writes a file under www/, themes/ or custom_templates/ for write_file",
        ("pro.files", "_remove_file"): "deletes a file write_file created, when its recovery restores the absence",
        ("pro.yaml_files", "_write_text"): "replaces configuration.yaml or a YAML file it includes, for the YAML write tools",
        ("pro.split_authoring", "rewrite_hand_written_file"):
            "replaces a hand-written automation, script or scene file that holds one entry or body",
        ("pro.split_authoring", "unlink_hand_written_file"):
            "removes an include-folder file that held one deleted automation, script or scene",
        ("pro.split_authoring", "create_hand_written_file"):
            "writes a new automation, script or scene file into a folder configuration.yaml includes",
        ("pro.integration_remove", "remove_folder"): "deletes an unused custom integration's folder for a Health repair",
        ("pro.health_secret_move", "_write_secrets"): "adds a Health repair's moved credentials to the main secrets.yaml",
        ("pro.health_secret_move", "_remove_secrets"):
            "removes a secrets.yaml a Health repair created, when the move's second write failed",
    },
    authoring=SPLIT_FILE_AUTHORING,
    hand_written_text=(
        "a key with Write YAML can also change one in a hand-written file that configuration.yaml includes for that "
        "type alone, and one in a package or written inline in configuration.yaml is refused"
    ),
    # A Health fix of a hand-written automation, script or scene file needs Write YAML; it waits for approval.
    health_caps={CAP_YAML_WRITE: "confirm"},
    # What each persona gains in Pro, all at Confirm so every change still waits for a person.
    persona_caps={
        "home_admin": {CAP_YAML_WRITE: "confirm", CAP_FILE_WRITE: "confirm", CAP_ESPHOME_WRITE: "confirm",
                       CAP_CORE_CONFIG: "confirm"},
        "automation_builder": {CAP_YAML_WRITE: "confirm"},
        "power_user": {CAP_YAML_WRITE: "confirm"},
        "dashboard_designer": {CAP_FILE_WRITE: "confirm"},
        "esphome": {CAP_ESPHOME_WRITE: "confirm"},
    },
    # get_logs reads every integration's captured debug records only for a key holding cap_debug_read.
    tool_call_caps={"get_logs": ("cap_debug_read",)},
    # Settings > Logs can keep every integration's debug records; this capability at Allow reads them.
    debug_wide_read_cap=CAP_DEBUG_READ,
    health_repair_actions=("recorder_exclude", "recorder_keep_days", "group_prune", "trusted_networks_remove", "secret_move",
                           "remote_code_remove", "resource_remove", "core_country", "core_currency", "core_unit_system",
                           "reinstall_integration", "customize_prune", "notify_group_prune", "alert_prune",
                           "helper_source_prune", "alert_entity_replace", "helper_source_replace", "integration_remove", "template_reference_replace"),
    health_repair_text=(
        "Phoenix MCP Pro adds recorder_exclude, which adds the entity to the Recorder's excluded entities; "
        "recorder_keep_days, which shortens a longer recorder purge_keep_days to the 10-day default; "
        "group_prune, which removes a YAML group's missing members and reloads groups; trusted_networks_remove, "
        "which removes one trusted networks sign-in provider; secret_move, which moves a file's written-in "
        "credentials into secrets.yaml; and remote_code_remove, which removes one address on another site that "
        "Home Assistant's pages load code from; and resource_remove, which removes one dashboard resource whose file "
        "is gone or that loads a card another resource loads. Each changes only what its finding names; all but "
        "group_prune and a stored resource_remove take "
        "effect after a restart. core_country, core_currency and core_unit_system answer Home Assistant's own repairs "
        "for an unset country, a historic currency and the imperial unit system with the one value the home points "
        "to (the time zone's country, the country's currency, US customary units) and take effect at once. "
        "reinstall_integration has the Marketplace download an integration's installed version again when its "
        "files are missing or unreadable; it takes effect after a restart. customize_prune removes customize "
        "entries for entities that are gone and reloads the core configuration; notify_group_prune removes a legacy "
        "notify group's members whose notify action is gone and reloads groups. alert_prune removes an alert's "
        "notifiers whose notify action is gone; it takes effect after a restart. helper_source_prune removes the "
        "gone source entities of a YAML min_max or group helper and reloads that integration. alert_entity_replace "
        "and helper_source_replace point an alert or a YAML helper at the entity an administrator picked in the Health "
        "panel, in place of one that is gone; you cannot choose it, so ask the person to pick it there. template_reference_replace does the same for an entity, device, area, floor "
        "or label that a YAML template entry names by its ID. "
        "integration_remove deletes the folder of a custom integration that nothing uses and that was installed by "
        "hand; it cannot be restored."
    ),
)
