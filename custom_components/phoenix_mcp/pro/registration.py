"""Bind Pro's handlers, executors, restore adapters and split-file authoring hook. Imported once by tool_registration."""

from __future__ import annotations

from ..edition import register_recovery_adapter, register_version_restorer
from ..tool_catalog import _register_executor, _register_tool
from . import esphome_rename, esphome_write, file_restore, split_authoring, yaml_files, yaml_restore
from .split_hook import SPLIT_FILE_AUTHORING
from .files import RESOURCE_TYPE, SNAPSHOT_TYPE, _execute_write_file, _tool_write_file
from .tool_defs import (
    DELETE_ESPHOME_YAML, PATCH_YAML_CONFIG, RENAME_ESPHOME_DEVICE, SET_ESPHOME_YAML, SET_YAML_CONFIG, WRITE_FILE,
)

_register_tool(WRITE_FILE, _tool_write_file)
_register_executor(WRITE_FILE, _execute_write_file)
register_recovery_adapter(SNAPSHOT_TYPE, file_restore.ADAPTER)
register_version_restorer(RESOURCE_TYPE, file_restore.restore_version)

_register_tool(SET_YAML_CONFIG, yaml_files._tool_set_yaml_config)
_register_executor(SET_YAML_CONFIG, yaml_files._execute_set_yaml_config)
_register_tool(PATCH_YAML_CONFIG, yaml_files._tool_patch_yaml_config)
_register_executor(PATCH_YAML_CONFIG, yaml_files._execute_patch_yaml_config)
register_recovery_adapter(yaml_files.SNAPSHOT_TYPE, yaml_restore.ADAPTER)
register_version_restorer(yaml_files.RESOURCE_TYPE, yaml_restore.restore_version)

_register_tool(SET_ESPHOME_YAML, esphome_write._tool_set_esphome_yaml)
_register_executor(SET_ESPHOME_YAML, esphome_write._execute_set_esphome_yaml)
_register_tool(DELETE_ESPHOME_YAML, esphome_write._tool_delete_esphome_yaml)
_register_executor(DELETE_ESPHOME_YAML, esphome_write._execute_delete_esphome_yaml)
_register_tool(RENAME_ESPHOME_DEVICE, esphome_rename._tool_rename_esphome_device)
_register_executor(RENAME_ESPHOME_DEVICE, esphome_rename._execute_rename_esphome_device)
# Device files keep their history in the Device Builder too, so there is no recovery record to restore.
register_version_restorer(esphome_write.RESOURCE_TYPE, esphome_write.restore_esphome_version)

# The edition spec's authoring hook forwards here; edition_active cannot import this module itself.
SPLIT_FILE_AUTHORING.implementation = split_authoring
