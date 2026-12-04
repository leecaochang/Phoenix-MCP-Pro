"""Pro's tool definitions and capabilities: declarative data, read by the core tables at import."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from ..edition_types import EditionCapability

CAP_FILE_WRITE = "cap_file_write"
CAP_YAML_WRITE = "cap_yaml_write"
CAP_ESPHOME_WRITE = "cap_esphome_write"

CAPABILITIES = (
    # Files under www/ are served to every browser at /local/, and a theme or a custom template
    # changes what every dashboard shows, so writing them is a system change.
    EditionCapability(CAP_FILE_WRITE, "system"),
    # configuration.yaml and the files it includes configure every integration, and a file that does
    # not parse stops Home Assistant from starting, so writing them is a system change.
    EditionCapability(CAP_YAML_WRITE, "system"),
    # A device file decides what the device's next build flashes, and a rename compiles and flashes
    # it at once, so changing, archiving or renaming one is a system change.
    EditionCapability(CAP_ESPHOME_WRITE, "system"),
)

WRITE_FILE = "write_file"
SET_YAML_CONFIG = "set_yaml_config"
PATCH_YAML_CONFIG = "patch_yaml_config"
SET_ESPHOME_YAML = "set_esphome_yaml"
DELETE_ESPHOME_YAML = "delete_esphome_yaml"
RENAME_ESPHOME_DEVICE = "rename_esphome_device"

_YAML_FILE = {
    "type": "string",
    "description": (
        "Optional. Path relative to the configuration directory, e.g. 'templates.yaml'. Defaults to "
        "configuration.yaml. Must be a .yaml or .yml file that configuration.yaml loads."
    ),
}
_PROTECTED_KEYS = (
    "homeassistant: auth_providers, auth_mfa_modules and packages; http: trusted_proxies, "
    "use_x_forwarded_for, cors_allowed_origins, ip_ban_enabled and login_attempts_threshold; "
    "frontend: extra_module_url; lovelace: resources"
)

TOOL_DEFS = (
    {
        "name": WRITE_FILE,
        "description": (
            "Create or replace a UTF-8 text file under www/, themes/ or custom_templates/ in the Home "
            "Assistant configuration directory. Read the file first with read_file and pass its "
            "content_hash as expected_hash; pass an empty expected_hash to create a file that does not "
            "exist yet. Files under www/ are served to every browser at /local/. Writing a theme "
            "reloads themes. Content that looks like a credential is refused: keep secrets in "
            "secrets.yaml. The previous content is kept in Changes and can be restored."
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
            "configuration.yaml; pass file to write a file configuration.yaml loads with !include, such "
            "as templates.yaml, using the path get_yaml_config reads. A file is writable only when "
            "configuration.yaml loads it, and not under homeassistant:, http:, frontend: or lovelace:, "
            "so a packages file is refused. Prefer patch_yaml_config for a change to one key or entry. "
            "Read the file with get_yaml_config first and pass its content_hash as expected_hash; pass "
            "an empty expected_hash to create a file that does not exist yet. get_yaml_config shows "
            "credentials as <redacted>, and content holding <redacted> is refused because writing it "
            "would replace the real values: change such a file with patch_yaml_config instead. Keep every "
            "line you are not changing, including !include and !secret lines. These keys cannot be added, "
            f"removed or changed: {_PROTECTED_KEYS}. A write that drops a top-level key is refused unless "
            "remove_keys names it, and a write that drops entries from a list file is refused unless "
            "remove_entries gives their number. Content that looks like a credential is refused: keep "
            "secrets in secrets.yaml. A file that does not parse stops Home Assistant from starting, so run "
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
            "content is written as given. Flow-style values such as {a: 1} on one line cannot be "
            "addressed inside. Read the file with get_yaml_config first and pass its content_hash as "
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
            "written; you are never shown it, and Wi-Fi credentials are never generated. If API and OTA "
            "both set encryption keys, ESPHome requires them to match: use one shared !secret. This "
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
            "same risk as install_esphome_firmware and needs the same permissions. Entities, entity IDs, "
            "areas and history survive, because Home Assistant keys ESPHome entities on the device MAC. "
            "The device's user-defined actions do not: esphome.<old_name>_<action> becomes "
            "esphome.<new_name>_<action>, so any automation calling one must be updated. The device "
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
)

_WRITE_HINTS = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False}

TOOL_ANNOTATIONS = MappingProxyType({
    WRITE_FILE: _WRITE_HINTS,
    SET_YAML_CONFIG: _WRITE_HINTS,
    PATCH_YAML_CONFIG: _WRITE_HINTS,
    SET_ESPHOME_YAML: _WRITE_HINTS,
    DELETE_ESPHOME_YAML: _WRITE_HINTS,
    RENAME_ESPHOME_DEVICE: {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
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
})
