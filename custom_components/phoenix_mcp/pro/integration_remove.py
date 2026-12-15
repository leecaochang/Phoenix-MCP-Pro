"""integration_remove: delete the folder of a custom integration nothing uses, for the Health checkup.

Only one installed by hand: the Marketplace, or HACS before it, keeps its own record of what it installed,
so one of those is uninstalled there. Before Review and again in the approved run, the folder must still be
unused as the finding says (health/custom_code.py: not loaded, no config entry, named in no YAML file, not
changed for two weeks), must be a real folder directly in custom_components, and no other custom
integration may depend on it or link into it. The integration is not loaded, so nothing needs a restart.

Phoenix keeps no copy: the folder can hold any files of any size, which the configuration recovery records
do not. Review says so and lists what goes.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
import shutil
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util.dt import utcnow

from ..access_key_store import AccessKeyRecord
from ..catalog_text import diff_summary_fields
from ..const import DOMAIN, RULE_HIDE, RULE_READ_ONLY
from ..data import PhoenixData
from ..edition_types import HealthRepairFailed
from ..health.custom_code import async_unused_integration
from ..health.notices import STORE_DOMAINS
from ..helpers import content_hash
from ..request_authority import check_request_authority
from ..rules import rules_of
from ..tool_common import _tool_uncertain
from ..ws_dispatch import WsDispatchError, async_ws_command
from .health_repair_yaml import RepairRefused

_LOGGER = logging.getLogger(__name__)
_MANIFEST = "manifest.json"
_FILES_SHOWN = 50


@dataclass(frozen=True)
class IntegrationRemoval:
    """One custom integration's folder and every file in it, as Review shows them."""

    domain: str
    name: str
    version: str
    path: str
    files: tuple[tuple[str, int, int], ...]  # (path in the folder, size, change time in nanoseconds)

    @property
    def folder(self) -> str:
        return f"custom_components/{os.path.basename(self.path)}"

    @property
    def binding(self) -> str:
        """The keyed hash of the file list, so a folder changed since Review refuses the approved run."""
        return content_hash([self.folder, [list(item) for item in self.files]])

    def diff(self) -> dict[str, Any]:
        shown = [name for name, _size, _changed in self.files[:_FILES_SHOWN]]
        return {
            "kind": "config_diff",
            **diff_summary_fields("health_repair.integration_remove", name=self.name, folder=self.folder),
            "target": {"type": "integration", "id": self.domain, "label": self.name},
            "before": json.dumps({"folder": self.folder, "version": self.version, "files": shown}, indent=2), "after": None,
            "preview": {"folder": self.folder, "version": self.version, "files": len(self.files),
                        "bytes": sum(size for _name, size, _changed in self.files), "restorable": False},
        }

    async def apply(self, hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord) -> dict[str, Any]:
        check_request_authority()
        try:
            await hass.async_add_executor_job(remove_folder, self.path)
        except OSError as err:
            _LOGGER.warning("Phoenix could not delete all of %s: %s", self.folder, err)
            raise HealthRepairFailed((_tool_uncertain({
                "status": "unknown", "retry_safe": False,
                "message": f"Not every file in {self.folder} could be deleted. Delete what is left of the folder by hand.",
            }), "invalid_request", self.domain)) from None
        return {"domain": self.domain, "folder": self.folder, "removed_files": len(self.files), "restart_required": False}


def remove_folder(path: str) -> None:
    """Delete the folder, its manifest first: whatever a failure leaves is no longer an integration. Executor only."""
    manifest = os.path.join(path, _MANIFEST)
    if os.path.lexists(manifest):
        os.unlink(manifest)
    shutil.rmtree(path)


def _files(path: str) -> tuple[tuple[str, int, int], ...]:
    """Every file in the folder, links not followed. Executor only."""
    found = []
    for root, dirs, names in os.walk(path):
        for name in [*names, *(item for item in dirs if os.path.islink(os.path.join(root, item)))]:
            full = os.path.join(root, name)
            stat = os.lstat(full)
            found.append((os.path.relpath(full, path), stat.st_size, stat.st_mtime_ns))
    return tuple(sorted(found))


def _removable_folder(config_dir: str, folder: str, others: list[str]) -> tuple[str, tuple[tuple[str, int, int], ...]]:
    """The folder's real path and files; refused unless it is a real folder directly in custom_components
    that no other integration's folder links into. Executor only."""
    base = os.path.join(os.path.realpath(config_dir), "custom_components")
    path = os.path.join(base, os.path.basename(folder))
    if os.path.islink(folder) or os.path.realpath(folder) != path or not os.path.isdir(path):
        raise RepairRefused("This integration's folder is a link or is not directly in custom_components; remove it by hand.")
    if any(os.path.realpath(other).startswith(path + os.sep) for other in others):
        raise RepairRefused("Another custom integration links into this folder, so it cannot be removed alone.")
    try:
        return path, _files(path)
    except OSError:
        raise RepairRefused("This integration's folder could not be read completely.") from None


async def _store_installed(hass: HomeAssistant, domain: str) -> bool:
    """Whether the Marketplace or HACS installed it, or is set up but cannot say."""
    for store in STORE_DOMAINS:
        if store not in hass.config.components and not hass.config_entries.async_entries(store):
            continue
        try:
            rows = await async_ws_command(hass, f"{store}/repositories/list", {"categories": ["integration"]})
        except WsDispatchError:
            return True
        if any(isinstance(row, dict) and row.get("installed") and row.get("domain") == domain for row in rows or ()):
            return True
    return False


async def plan_integration_remove(hass: HomeAssistant, domain: str) -> IntegrationRemoval:
    """The unused custom integration's folder to delete, or RepairRefused."""
    # Local: read through the loader module, so its own custom integration cache answers.
    from homeassistant.loader import async_get_custom_components

    if domain == DOMAIN:
        raise RepairRefused("Phoenix MCP cannot remove itself.")
    rules = rules_of(hass)
    if rules is not None and (rules.unreadable is not None
                              or rules.own_rule("integrations", domain) in (RULE_HIDE, RULE_READ_ONLY)):
        raise RepairRefused("A guardrail keeps this integration from being changed.")
    custom = dict(await async_get_custom_components(hass))
    if (integration := await async_unused_integration(hass, custom, domain, utcnow())) is None:
        raise RepairRefused("Something uses this integration now, or its folder is gone or changed recently.")
    others = {name: item for name, item in custom.items() if name != domain}
    if any(domain in (item.manifest.get("dependencies") or ()) for item in others.values()):
        raise RepairRefused("Another custom integration depends on this one.")
    if await _store_installed(hass, domain):
        raise RepairRefused("The Marketplace or HACS installed this integration, or could not say; uninstall it there.")
    path, files = await hass.async_add_executor_job(
        _removable_folder, hass.config.config_dir, str(integration.file_path), [str(item.file_path) for item in others.values()])
    return IntegrationRemoval(domain, str(integration.manifest.get("name") or domain),
                              str(integration.manifest.get("version") or ""), path, files)
