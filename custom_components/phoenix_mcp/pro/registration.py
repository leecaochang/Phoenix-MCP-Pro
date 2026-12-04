"""Bind Pro's handlers, executors and restore adapters. Imported once by tool_registration."""

from __future__ import annotations

from ..edition import register_recovery_adapter, register_version_restorer
from ..tool_catalog import _register_executor, _register_tool
from . import file_restore, yaml_files, yaml_restore
from .files import RESOURCE_TYPE, SNAPSHOT_TYPE, _execute_write_file, _tool_write_file
from .tool_defs import PATCH_YAML_CONFIG, SET_YAML_CONFIG, WRITE_FILE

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
