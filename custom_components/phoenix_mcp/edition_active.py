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
    CAP_FILE_WRITE, CAP_YAML_WRITE, CAPABILITIES, DELETE_ESPHOME_YAML, PATCH_YAML_CONFIG, RENAME_ESPHOME_DEVICE,
    SET_ESPHOME_YAML, SET_YAML_CONFIG, TOOL_ANNOTATIONS, TOOL_DEFS, TOOL_EXAMPLES, WRITE_FILE,
)

EDITION_SPEC = EditionSpec(
    name=EDITION_PRO,
    tool_defs=TOOL_DEFS,
    tool_annotations=TOOL_ANNOTATIONS,
    capabilities=CAPABILITIES,
    registration_module="pro.registration",
    async_setup=async_setup_ownership_check,
    versioned_resource_types=frozenset({"file", "yaml_config", "esphome_yaml"}),
    builder_commands=frozenset({"devices/update_config", "devices/archive", "devices/rename"}),
    recovery_caps=(CAP_FILE_WRITE, CAP_YAML_WRITE),
    tool_examples=TOOL_EXAMPLES,
    approval_seeds={
        WRITE_FILE: {"path": "www/sweep.js", "content": "// sweep\n", "expected_hash": ""},
        SET_YAML_CONFIG: {"content": "logger:\n  default: info\n", "expected_hash": ""},
    },
    approval_sweep_exempt={
        PATCH_YAML_CONFIG: "needs the content_hash of a file read in the same Home Assistant run; Pro's own tests approve it",
        SET_ESPHOME_YAML: "needs a running Device Builder; Pro's own tests approve it against a fake one",
        DELETE_ESPHOME_YAML: "needs a running Device Builder; Pro's own tests approve it against a fake one",
        RENAME_ESPHOME_DEVICE: "needs a running Device Builder; Pro's own tests approve it against a fake one",
    },
    mesa_exempt_tools={
        WRITE_FILE: "a text file under www/, themes/ or custom_templates/; it actuates nothing",
        SET_YAML_CONFIG: "configuration.yaml or a file it includes; it actuates nothing",
        PATCH_YAML_CONFIG: "configuration.yaml or a file it includes; it actuates nothing",
        SET_ESPHOME_YAML: "an ESPHome device file; the device runs its old firmware until an install, which MESA judges",
        DELETE_ESPHOME_YAML: "archives an ESPHome device file; the device and its entities are untouched",
    },
    mesa_exempt_actuators={
        "pro/files.py::_execute_write_file": "frontend.reload_themes after a theme file is written; no entity target",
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
    },
    authoring=SPLIT_FILE_AUTHORING,
)
