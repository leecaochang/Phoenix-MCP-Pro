"""Pro's tool definitions and capabilities: declarative data, read by the core tables at import."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from ..edition_types import EditionCapability

CAP_FILE_WRITE = "cap_file_write"
CAP_YAML_WRITE = "cap_yaml_write"
CAP_ESPHOME_WRITE = "cap_esphome_write"
CAP_CORE_CONFIG = "cap_core_config"
CAP_DEBUG_READ = "cap_debug_read"

CAPABILITIES = (
    # Files under www/ are served to every browser at /local/, and a theme or a custom template
    # changes what every dashboard shows, so writing them is a system change.
    EditionCapability(CAP_FILE_WRITE, "system"),
    # configuration.yaml and the files it includes configure every integration, and a file that does
    # not parse stops Home Assistant from starting, so writing them is a system change.
    EditionCapability(CAP_YAML_WRITE, "system"),
    # A device file decides what the device's next build flashes, and a rename compiles and flashes
    # it at once, so changing, creating, restoring, archiving or renaming one is a system change.
    EditionCapability(CAP_ESPHOME_WRITE, "system"),
    # The home's location, time zone and unit system decide when time and sun triggers fire, which
    # units sensors show and what numeric comparisons mean. Confirm only: an administrator reviews
    # every change, whatever the key allows.
    EditionCapability(CAP_CORE_CONFIG, "system", confirm_only=True),
    # Every integration's INFO and DEBUG records, which an administrator turns on in Settings, hold other
    # clients' requests and devices the scrub cannot remove, so reading them sits with the integration
    # log levels. Only Allow reads them: a log read cannot wait for approval, so Confirm counts as Deny.
    EditionCapability(CAP_DEBUG_READ, "system"),
)

WRITE_FILE = "write_file"
SET_YAML_CONFIG = "set_yaml_config"
PATCH_YAML_CONFIG = "patch_yaml_config"
SET_ESPHOME_YAML = "set_esphome_yaml"
DELETE_ESPHOME_YAML = "delete_esphome_yaml"
RENAME_ESPHOME_DEVICE = "rename_esphome_device"
ADD_ESPHOME_COMPONENT = "add_esphome_component"
SET_ESPHOME_AUTOMATION = "set_esphome_automation"
DELETE_ESPHOME_AUTOMATION = "delete_esphome_automation"
CREATE_ESPHOME_DEVICE = "create_esphome_device"
RESTORE_ESPHOME_VERSION = "restore_esphome_version"
SET_ESPHOME_SECRET = "set_esphome_secret"
SET_CORE_CONFIG = "set_core_config"
REINSTALL_INTEGRATION = "reinstall_integration"

_YAML_FILE = {
    "type": "string",
    "description": (
        "Optional. Path relative to the configuration directory, e.g. 'templates.yaml'. Defaults to "
        "configuration.yaml. Must be a .yaml or .yml file that configuration.yaml loads."
    ),
}
_PROTECTED_KEYS = (
    "homeassistant: auth_providers, auth_mfa_modules, packages, allowlist_external_dirs and media_dirs; "
    "http: trusted_proxies, use_x_forwarded_for, cors_allowed_origins, ip_ban_enabled and "
    "login_attempts_threshold; frontend: extra_module_url, extra_js_url_es5, development_repo and development_pr; lovelace: resources and dashboards"
)

_AUTOMATION_LOCATION = {
    "type": "object",
    "description": (
        "Where the automation is, as get_esphome_automations with existing true lists it. kind is "
        "script {id}, interval {index}, component_on {component_id, trigger, index?}, component_action "
        "{component_id, field}, device_on {trigger, index?}, light_effect {component_id, index} or "
        "api_action {action_name}."
    ),
    "properties": {
        "kind": {"type": "string", "description": "Location kind.", "enum": [
            "script", "interval", "component_on", "component_action", "device_on", "light_effect", "api_action",
        ]},
        "id": {"type": "string", "description": "For script: the script's id."},
        "index": {
            "type": "integer", "minimum": 0,
            "description": (
                "For interval and light_effect, the list position. For component_on and device_on, which "
                "handler when the trigger has several."
            ),
        },
        "component_id": {"type": "string", "description": "The component's id, for component_on, component_action and light_effect."},
        "trigger": {"type": "string", "description": "The trigger, e.g. on_press or on_boot."},
        "field": {"type": "string", "description": "For component_action: the action option, e.g. open_action."},
        "action_name": {"type": "string", "description": "For api_action: the action's name."},
    },
    "required": ["kind"],
    "additionalProperties": False,
}

TOOL_DEFS = (
    {
        "name": WRITE_FILE,
        "description": (
            "Create or replace a UTF-8 text file under www/, themes/ or custom_templates/ in the Home "
            "Assistant configuration directory. Read the file first with read_file and pass its "
            "content_hash as expected_hash; pass an empty expected_hash to create a file that does not "
            "exist yet. Files under www/ are served to every browser at /local/. Writing a theme "
            "reloads themes. A write is refused when the file or the new content holds what looks like a "
            "credential: keep secrets in secrets.yaml. A YAML file must parse, and a write may not add "
            "!secret, !include, !env_var or another tag Home Assistant resolves from the host. A file "
            "configuration.yaml loads as anything but a theme is refused here: change it with "
            "set_yaml_config or patch_yaml_config. The previous content is kept in Changes and can be restored."
        ),
        "cap": CAP_FILE_WRITE,
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path relative to the configuration directory, such as www/cards/clock.js.",
                },
                "content": {"type": "string", "description": "The whole new content of the file."},
                "expected_hash": {
                    "type": "string",
                    "description": "content_hash from read_file, or an empty string to create a new file.",
                },
            },
            "required": ["path", "content", "expected_hash"],
        },
    },
    {
        "name": SET_YAML_CONFIG,
        "description": (
            "Replace the whole of a YAML configuration file. With no file argument this writes "
            "configuration.yaml; pass file to write a file configuration.yaml loads with any include tag "
            "(!include or a directory include), such as templates.yaml, using the path get_yaml_config reads. A file is writable only when "
            "configuration.yaml loads it, and not under homeassistant:, http:, frontend: or lovelace:, "
            "so a packages file is refused. Prefer patch_yaml_config for a change to one key or entry. "
            "Read the file with get_yaml_config first and pass its content_hash as expected_hash; pass "
            "an empty expected_hash to create a file that does not exist yet. get_yaml_config shows "
            "credentials as <redacted>, and content holding <redacted> is refused because writing it "
            "would replace the real values: change such a file with patch_yaml_config instead. Keep every "
            "line you are not changing, including !include and !secret lines. These keys cannot be added, "
            f"removed or changed: {_PROTECTED_KEYS}. A write that drops a top-level key is refused unless "
            "remove_keys names it, and a write that drops entries from a list file is refused unless "
            "remove_entries gives their number. A write is refused when the file or the new content holds "
            "what looks like a credential: keep secrets in secrets.yaml. Content with a YAML anchor or "
            "alias is refused as not valid YAML. A change to automation, script or scene entries also needs "
            "those capabilities, and anything else that runs an action needs the automation one. Every entity "
            "other configuration names, templates included, must exist and be one this key can write. A write "
            "waits for a person, whatever the mode, when it adds or changes shell_command, rest_command, "
            "command_line, python_script, pyscript, hassio or panel_custom entries or the home's name, location, "
            "radius, time zone, country, currency, language, units or addresses under homeassistant:, an integration "
            "that shares the home with another system, such as homekit, google_assistant, prometheus, mqtt_statestream "
            "or emulated_hue, or the recorder's db_url, or names "
            "entities only by a pattern, a query or a template that cannot be read. !env_var, a tag on a key, and "
            "a customization of entity_id, group_entities or id are refused. A file "
            "that does not parse stops Home Assistant from starting, so run "
            "check_ha_config before restarting or reloading. The previous content is kept in Changes and the "
            "result's recovery_id restores it with restore_configuration."
        ),
        "caps": [CAP_YAML_WRITE, "cap_yaml_edit"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": _YAML_FILE,
                "content": {"type": "string", "description": "The whole new content of the file."},
                "expected_hash": {
                    "type": "string",
                    "description": "content_hash from get_yaml_config, or an empty string to create a new file.",
                },
                "remove_keys": {
                    "type": "array", "items": {"type": "string"},
                    "description": "Optional. Top-level keys this write removes on purpose, e.g. ['recorder'].",
                },
                "remove_entries": {
                    "type": "integer", "minimum": 0,
                    "description": (
                        "Optional. For a file whose top level is a list: the exact number of entries this "
                        "write removes on purpose."
                    ),
                },
            },
            "required": ["content", "expected_hash"],
        },
    },
    {
        "name": PATCH_YAML_CONFIG,
        "description": (
            "Change one key or list entry in a YAML configuration file without resending the file. "
            "Everything you do not address stays as written, comments and order included. With no file "
            "argument this edits configuration.yaml; pass file to edit a file configuration.yaml loads, "
            "under the same rules as set_yaml_config. address kind key is a dotted path of mapping keys, "
            "e.g. 'recorder.purge_keep_days'; kind path is a list of mapping keys and list indexes, e.g. "
            "[0, 'binary_sensor', 0, 'state'], and is the only way to reach an entry of a file whose top "
            "level is a list. Indexes count from 0; one past the last entry adds an entry. change kind set "
            "replaces the value or adds a missing key, append adds one value to an existing list, and "
            "remove deletes the value. content is the YAML of the new value only, not the key. The parent "
            "must exist: nothing is created along the way. Address the narrowest key you change, as "
            "content is written as given. Flow-style values written on one line, such as {a: 1} or "
            "[1, 2], cannot be addressed inside. Read the file with get_yaml_config first and pass its content_hash as "
            "expected_hash; the result returns the new content_hash for the next patch. The keys "
            "set_yaml_config protects cannot be changed here either. Run check_ha_config before "
            "restarting or reloading. The previous content is kept in Changes and the result's "
            "recovery_id restores it with restore_configuration."
        ),
        "caps": [CAP_YAML_WRITE, "cap_yaml_edit"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": _YAML_FILE,
                "address": {
                    "type": "object",
                    "description": "The key or path this patch changes.",
                    "additionalProperties": False,
                    "properties": {
                        "kind": {"type": "string", "enum": ["key", "path"], "description": "Address kind."},
                        "value": {
                            "oneOf": [
                                {"type": "string"},
                                {"type": "array", "minItems": 1, "items": {"type": ["string", "integer"]}},
                            ],
                            "description": "A dotted key, or a list of mapping keys and list indexes.",
                        },
                    },
                    "required": ["kind", "value"],
                },
                "change": {
                    "type": "object",
                    "description": "What to do at the address.",
                    "additionalProperties": False,
                    "properties": {
                        "kind": {"type": "string", "enum": ["set", "append", "remove"], "description": "Change kind."},
                        "content": {"type": "string", "description": "The new value as YAML, for set or append."},
                    },
                    "required": ["kind"],
                },
                "expected_hash": {"type": "string", "description": "content_hash from get_yaml_config."},
            },
            "required": ["address", "change", "expected_hash"],
        },
    },
    {
        "name": SET_ESPHOME_YAML,
        "requires": "esphome_builder",
        "description": (
            "Replace the whole of one existing ESPHome device YAML file, saved through the ESPHome "
            "Device Builder, which keeps the previous version in its history. Read the file with "
            "get_esphome_yaml first and pass its content_hash as expected_hash; a file changed since is "
            "refused. Write back the content get_esphome_yaml returned with your change made: every line "
            "you keep exactly as shown gets its masked values (__PHOENIX_REDACTED__ placeholders, "
            "<redacted>, <redacted-entity> and masked comments) restored from the file, and a "
            "__PHOENIX_REDACTED__ placeholder you keep under the same key is restored too. A line you "
            "change may not hold any other masked text. A credential cannot be written inline or "
            "changed to a new value: use a !secret reference to a name in defined_secrets and set the "
            "value in the ESPHome secrets.yaml. For an API or OTA credential the file does not have yet, "
            "write !phoenix_generate as the value and a strong random one is created as the file is "
            "written; you are never shown it. No other credential is generated: a Wi-Fi, MQTT or other "
            "password must match what something else expects, so it is refused there. If API and OTA "
            "both set encryption keys, ESPHome requires them to match: use one shared !secret. An include "
            "outside the ESPHome folder and !env_var are refused. Home Assistant entities the device reads must be "
            "ones this key can read, and ones it controls ones it can write. external_components, remote "
            "packages, libraries, includes, a framework source, homeassistant.action and an option set through an "
            "undefined substitution always wait for a person, whatever the mode. This "
            "does NOT flash the device: it keeps running its current firmware until a build is "
            "installed. Needs the Device Builder add-on; new device files are created in the Device "
            "Builder. The result's content_hash is the new expected_hash."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "Device YAML filename as get_esphome_yaml lists it, e.g. living-room.yaml."},
                "content": {"type": "string", "description": "The whole new file, written from what get_esphome_yaml returned."},
                "expected_hash": {"type": "string", "description": "content_hash from get_esphome_yaml for this file."},
            },
            "required": ["file", "content", "expected_hash"],
        },
    },
    {
        "name": DELETE_ESPHOME_YAML,
        "requires": "esphome_builder",
        "description": (
            "Move one ESPHome device YAML file to the Device Builder's archive. The device itself is not "
            "touched: it keeps running its current firmware and keeps its Home Assistant entities, and "
            "nothing is unadopted. The Device Builder also discards the file's build files. The operator "
            "can bring the file back with Unarchive in the Device Builder. Refused while a firmware job "
            "for the file is running. Needs the Device Builder add-on."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "Device YAML filename as get_esphome_yaml lists it, e.g. old-plug.yaml."},
            },
            "required": ["file"],
        },
    },
    {
        "name": RENAME_ESPHOME_DEVICE,
        "requires": "esphome_builder",
        "description": (
            "Rename an ESPHome device: its configuration file, its esphome name and, optionally, its "
            "friendly name, and the firmware on the device. This COMPILES AND FLASHES, so it carries the "
            "same risk as install_esphome_firmware, and it also needs ESPHome YAML write. When the new name "
            "maps to the same configuration file, only the configuration is rewritten and nothing is "
            "compiled or flashed. Entities, entity IDs, "
            "areas and history survive, because Home Assistant keys ESPHome entities on the device MAC. "
            "The device's user-defined actions do not: esphome.<old_name>_<action> becomes "
            "esphome.<new_name>_<action>, so any automation calling one must be updated, and the new "
            "names work only once the ESPHome config entry reconnects (reload it or restart Home "
            "Assistant). The device "
            "must be reachable: the Device Builder writes the renamed file, compiles it and flashes over "
            "the air, and if that fails it removes the new file, so nothing is renamed. Returns a job_id "
            "to follow with wait_for_esphome_job. Needs the Device Builder add-on."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_flash", "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "Device YAML filename, e.g. living-room.yaml."},
                "new_name": {
                    "type": "string",
                    "description": (
                        "New device name: lowercase letters, digits and hyphens, not starting or ending "
                        "with a hyphen, 31 characters or fewer."
                    ),
                },
                "new_friendly_name": {
                    "type": "string",
                    "description": "Optional. New friendly name shown in Home Assistant, up to 120 bytes.",
                },
            },
            "required": ["file", "new_name"],
        },
    },
    {
        "name": ADD_ESPHOME_COMPONENT,
        "requires": "esphome_builder",
        "description": (
            "Add one component block to an existing ESPHome device YAML file, the way the Device "
            "Builder's Add component dialog does: it merges the block into the right place (under an "
            "existing sensor: list, for example). Look the component up with get_esphome_component first: component_id is its id "
            "(e.g. sensor.dht, i2c, or a featured id) and fields holds its options by key. A "
            "credential cannot be written inline: give such an option as \"!secret <name>\" for a name "
            "in defined_secrets. A component the file already has, or a block whose id is already "
            "used, adds nothing and is refused. The file is saved only while it still holds what was "
            "previewed, so a change made meanwhile refuses the write. This does NOT flash the device: "
            "it keeps running its current firmware until a build is installed. Needs the Device "
            "Builder add-on, version 1.25.0 or later; an older one is refused. The result's content_hash is get_esphome_yaml's for the saved file."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "Device YAML filename as get_esphome_yaml lists it, e.g. living-room.yaml."},
                "component_id": {"type": "string", "description": "Component id from get_esphome_component, e.g. sensor.dht."},
                "fields": {
                    "type": "object",
                    "description": "Optional. The component's options by key, e.g. {\"pin\": \"GPIO4\", \"model\": \"DHT22\"}.",
                },
            },
            "required": ["file", "component_id"],
        },
    },
    {
        "name": SET_ESPHOME_AUTOMATION,
        "requires": "esphome_builder",
        "description": (
            "Add or replace one automation in an ESPHome device YAML file: a script, an interval, a "
            "component trigger such as a button's on_press, a component action option such as a cover's "
            "open_action, a device trigger such as on_boot, a light effect or an API action. location says where; get_esphome_automations with existing true "
            "lists each automation's location, and a location that holds none adds a new one there. "
            "automation is the structured form {trigger_id, trigger_params, actions}, built from the "
            "building blocks get_esphome_automations describes; the Device Builder writes the YAML. "
            "Whatever is at the location when the call arrives is replaced: nothing from your listing is "
            "checked, so list again if the file might have changed. The write is refused if the file "
            "changes while the request waits for approval. A credential written inline is refused: keep "
            "it in the ESPHome secrets.yaml. This does NOT flash the device: it keeps running its current "
            "firmware until a build is installed. Needs the Device Builder add-on, version 1.25.0 or later; "
            "an older one is refused."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "Device YAML filename as get_esphome_yaml lists it."},
                "location": _AUTOMATION_LOCATION,
                "automation": {
                    "type": "object",
                    "description": (
                        "The automation's structured form: trigger_id (omit for script and interval), "
                        "trigger_params and actions, each action {action_id, params, children}."
                    ),
                    "properties": {
                        "trigger_id": {"type": "string", "description": "The trigger's id; omitted for script and interval."},
                        "trigger_params": {"type": "object", "description": "The trigger's options by key."},
                        "actions": {
                            "type": "array", "items": {"type": "object"},
                            "description": "The actions in order, each {action_id, params, children}.",
                        },
                    },
                    "additionalProperties": False,
                },
            },
            "required": ["file", "location", "automation"],
        },
    },
    {
        "name": DELETE_ESPHOME_AUTOMATION,
        "requires": "esphome_builder",
        "description": (
            "Remove one automation from an ESPHome device YAML file. location is as get_esphome_automations "
            "with existing true lists it. Whatever is at the location when the call arrives is removed: "
            "nothing from your listing is checked, so list again if the file might have changed. The "
            "removal is refused if no automation is at the location, or if the file changes while the "
            "request waits for approval. This does NOT flash the device: it keeps running its current "
            "firmware until a build is installed. Needs the Device Builder add-on, version 1.25.0 or "
            "later; an older one is refused."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "Device YAML filename as get_esphome_yaml lists it."},
                "location": _AUTOMATION_LOCATION,
            },
            "required": ["file", "location"],
        },
    },
    {
        "name": CREATE_ESPHOME_DEVICE,
        "requires": "esphome_builder",
        "description": (
            "Create a new ESPHome device YAML file with the Device Builder's new-device wizard, named "
            "<name>.yaml. Give board_id (from get_esphome_board) to start from that board's template; "
            "without it the wizard writes a minimal ESP32 configuration. The wizard generates a new API "
            "encryption key (never shown to you) and takes Wi-Fi from the ESPHome secrets.yaml; Wi-Fi "
            "credentials are never passed here. A name already in use is refused. If an adopted "
            "device already goes by that name, this needs write access to it. Nothing is flashed: "
            "the first install onto new hardware is done from the Device Builder over USB. Needs the "
            "Device Builder add-on."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": (
                        "Device name and file name: lowercase letters, digits and hyphens, not starting or "
                        "ending with a hyphen, 31 characters or fewer."
                    ),
                },
                "friendly_name": {"type": "string", "description": "Optional. Name shown in Home Assistant, up to 120 bytes."},
                "board_id": {"type": "string", "description": "Optional. Board id from get_esphome_board."},
            },
            "required": ["name"],
        },
    },
    {
        "name": RESTORE_ESPHOME_VERSION,
        "requires": "esphome_builder",
        "description": (
            "Put an ESPHome device YAML file back to a version from the Device Builder's history. sha is "
            "a commit id get_esphome_history lists for the file; read the version or its diff there "
            "first. A "
            "file that no longer exists is created again, which needs write access to the device the "
            "file belongs to, or to every adopted ESPHome device when that cannot be told. The Device Builder takes no guard for a restore, so Phoenix compares the file just "
            "before sending it: a change made meanwhile refuses the restore, and one landing in the "
            "moment after that check is overwritten but stays in the Device Builder's history. This "
            "does NOT flash the device: it keeps running its current firmware until a build is "
            "installed. Needs the Device Builder add-on."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "Device YAML filename, as get_esphome_history names it."},
                "sha": {"type": "string", "description": "Commit id from get_esphome_history's version list."},
            },
            "required": ["file", "sha"],
        },
    },
    {
        "name": SET_ESPHOME_SECRET,
        "requires": "esphome_builder",
        "description": (
            "Ask the operator to store one value in the ESPHome secrets.yaml, such as a Wi-Fi password or an "
            "API key, so device files can refer to it as !secret <name>. You give only the name: the operator "
            "types the value when approving, so every call waits for a person, and you never see the value. "
            "By default only a new name is added; set overwrite true to replace the value of a name already "
            "in defined_secrets, which cannot be undone; overwrite with a name that does not exist is "
            "refused. A device gets a new value only once its firmware is built and installed again. "
            "Needs the Device Builder add-on."
        ),
        "caps": [CAP_ESPHOME_WRITE, "cap_esphome_yaml"],
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Secret name: a letter or underscore, then letters, digits or underscores, at most 64 characters, e.g. wifi_password."},
                "overwrite": {"type": "boolean", "description": "Optional. True replaces the value of an existing name. Defaults to false."},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": SET_CORE_CONFIG,
        "description": (
            "Ask an administrator to change Home Assistant's core configuration: the home location "
            "(latitude, longitude, elevation and the radius of the home zone), location_name, time_zone, "
            "country, currency, language and unit_system. Give only the fields to change. Every change "
            "waits for an administrator to approve it in Review. You never see the stored coordinates, "
            "and you can set new ones without reading them. A call that would leave every given field "
            "as it is changes nothing and is refused, and every call is refused while configuration.yaml "
            "sets the core configuration under homeassistant:. Phoenix keeps no earlier version, so Changes "
            "cannot put it back. Once applied, time triggers, sun and zone "
            "automations, displayed units and numeric comparisons follow the new values. The addresses "
            "Home Assistant is reached at cannot be changed here."
        ),
        "cap": CAP_CORE_CONFIG,
        "inputSchema": {
            "type": "object",
            "properties": {
                "latitude": {"type": "number", "minimum": -90, "maximum": 90, "description": "Latitude of the home in degrees."},
                "longitude": {"type": "number", "minimum": -180, "maximum": 180, "description": "Longitude of the home in degrees."},
                "elevation": {"type": "integer", "description": "Elevation of the home in meters above sea level."},
                "radius": {"type": "integer", "minimum": 0, "description": "Radius of the home zone in meters."},
                "location_name": {"type": "string", "description": "Name of the home, e.g. Home."},
                "time_zone": {"type": "string", "description": "IANA time zone, e.g. Europe/Amsterdam."},
                "country": {"type": "string", "description": "ISO 3166-1 alpha-2 country code, e.g. NL."},
                "currency": {"type": "string", "description": "ISO 4217 currency code, e.g. EUR."},
                "language": {"type": "string", "description": "Language code, e.g. en or en-GB."},
                "unit_system": {"type": "string", "enum": ["metric", "us_customary"], "description": "Unit system."},
                "update_units": {
                    "type": "boolean",
                    "description": (
                        "Optional, with a unit_system change only. True also switches sensors to the "
                        "new system's suggested units. Defaults to false."
                    ),
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": REINSTALL_INTEGRATION,
        "description": (
            "Ask an administrator to reinstall an integration from the Home Assistant Marketplace: the Marketplace "
            "downloads the version already installed again and replaces its files. Use it when an integration "
            "cannot set up because Home Assistant can't find or read its files; reloading cannot help then. Only "
            "the installed version, never an upgrade (install an update through its update entity). Only an "
            "integration the Marketplace installed; a built-in or hand-copied integration, and Phoenix MCP "
            "itself, are refused. Every call waits for an administrator to approve it in Review. Home Assistant "
            "loads the new files at its next restart, which this tool does not start."
        ),
        "cap": "cap_restart",
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "minLength": 1, "maxLength": 128,
                           "description": "The integration's domain, as list_integrations gives it, e.g. uix."},
            },
            "required": ["domain"],
            "additionalProperties": False,
        },
    },
)

_WRITE_HINTS = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False}

TOOL_ANNOTATIONS = MappingProxyType({
    WRITE_FILE: _WRITE_HINTS,
    SET_YAML_CONFIG: _WRITE_HINTS,
    PATCH_YAML_CONFIG: _WRITE_HINTS,
    SET_ESPHOME_YAML: _WRITE_HINTS,
    DELETE_ESPHOME_YAML: _WRITE_HINTS,
    RENAME_ESPHOME_DEVICE: {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    # A second identical add finds the block present and is refused.
    ADD_ESPHOME_COMPONENT: {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    SET_ESPHOME_AUTOMATION: _WRITE_HINTS,
    DELETE_ESPHOME_AUTOMATION: _WRITE_HINTS,
    # Creating never replaces anything: a name in use is refused.
    CREATE_ESPHOME_DEVICE: {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    RESTORE_ESPHOME_VERSION: _WRITE_HINTS,
    # Adding a name that exists is refused, and a replacement cannot be undone.
    SET_ESPHOME_SECRET: {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    # The old values are not kept anywhere Phoenix can restore them from.
    SET_CORE_CONFIG: _WRITE_HINTS,
    # Downloading the same version again leaves the same files; its reply carries nothing written outside the home.
    REINSTALL_INTEGRATION: _WRITE_HINTS,
})

TOOL_EXAMPLES: Mapping[str, Mapping[str, Any]] = MappingProxyType({
    WRITE_FILE: {"path": "www/cards/clock.js", "content": "customElements.define('clock-card', class extends HTMLElement {});\n",
                 "expected_hash": ""},
    SET_YAML_CONFIG: {"content": "default_config:\n\nrecorder:\n  purge_keep_days: 30\n\ntemplate: !include templates.yaml\n",
                      "expected_hash": "5e2a9c4f1b7d0836"},
    PATCH_YAML_CONFIG: {"address": {"kind": "key", "value": "recorder.purge_keep_days"},
                        "change": {"kind": "set", "content": "30"}, "expected_hash": "a7d03c5e9f2b1846"},
    SET_ESPHOME_YAML: {
        "file": "living-room.yaml",
        "content": (
            "esphome:\n  name: living-room\n\napi:\n  encryption:\n    key: __PHOENIX_REDACTED__api.encryption.key__\n"
            "\nwifi:\n  ssid: !secret wifi_ssid\n  password: !secret wifi_password\n\nlogger:\n  level: DEBUG\n"
        ),
        "expected_hash": "9c41e07b2d5a8f36",
    },
    DELETE_ESPHOME_YAML: {"file": "old-plug.yaml"},
    RENAME_ESPHOME_DEVICE: {"file": "living-room.yaml", "new_name": "lounge", "new_friendly_name": "Lounge"},
    ADD_ESPHOME_COMPONENT: {"file": "living-room.yaml", "component_id": "sensor.dht",
                            "fields": {"pin": "GPIO4", "model": "DHT22"}},
    SET_ESPHOME_AUTOMATION: {
        "file": "living-room.yaml", "location": {"kind": "component_on", "component_id": "button1", "trigger": "on_press"},
        "automation": {"trigger_id": "on_press", "trigger_params": {},
                       "actions": [{"action_id": "light.toggle", "params": {"id": "ceiling"}}]},
    },
    DELETE_ESPHOME_AUTOMATION: {"file": "living-room.yaml", "location": {"kind": "script", "id": "blink"}},
    CREATE_ESPHOME_DEVICE: {"name": "garage-sensor", "friendly_name": "Garage sensor", "board_id": "esp32-c3-devkitm-1"},
    RESTORE_ESPHOME_VERSION: {"file": "living-room.yaml", "sha": "3f9c2e1a7b4d"},
    SET_ESPHOME_SECRET: {"name": "garage_api_key"},
    SET_CORE_CONFIG: {"time_zone": "Europe/Amsterdam", "unit_system": "metric"},
    REINSTALL_INTEGRATION: {"domain": "uix"},
})
