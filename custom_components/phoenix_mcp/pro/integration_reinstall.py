"""reinstall_integration: put an integration's files back from the Marketplace, at the version installed.

An integration whose files are missing or unreadable cannot start, and reloading it cannot help. The
Marketplace can download the same release again: its install command with the installed version
rewrites the files and asks for a restart. Phoenix sends that command through Home Assistant's own
WebSocket handler (ws_dispatch), never the Marketplace's internals.

Only the version already installed, so no code arrives that the owner had not accepted; an upgrade
stays with update.install. Only an integration the Marketplace installed and still tracks; a built-in
or hand-copied one is refused, and so is Phoenix MCP itself, since the Marketplace holds the other
edition. The key needs write scope over every config entry of the integration, no guardrail on them
may refuse it, and every call waits for an administrator in Review, as an update install does.
The agent tool and the Health repair (health_repairs) share the plan and the install.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from typing import Any

from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.core import HomeAssistant

from ..access_key_store import AccessKeyRecord
from ..capability import effective_cap
from ..catalog_text import diff_summary_fields as _summary
from ..const import CAP_DENY, DOMAIN, RULE_HIDE, RULE_READ_ONLY
from ..data import PhoenixData
from ..edition_types import HealthRepairFailed
from ..policy_engine import config_entry_registry_context
from ..request_authority import _approved_exec_ctx, check_request_authority, write_boundary
from ..tool_common import (
    _CAP_FORBIDDEN_MESSAGE, _bind_reviewed, _gate, _reviewed_conflict, _tool_error, _tool_refused_before_write,
    _tool_success, _tool_uncertain,
)
from ..rules import rules_of
from ..rules_gate import fire_rule_blocked_event
from ..tool_contracts import handler_arguments
from ..tools.integrations import _config_entry_action_decision, _config_entry_rule_error, _config_entry_write_error
from ..ws_dispatch import WsCommandNotDispatchedError, WsDispatchError, async_ws_command
from .tool_defs import REINSTALL_INTEGRATION

_LOGGER = logging.getLogger(__name__)

CAP_RESTART = "cap_restart"
LIST_COMMAND = "marketplace/repositories/list"
INSTALL_COMMAND = "marketplace/repository/install"
# The Marketplace's status for a repository whose new files wait for a restart.
_PENDING_RESTART = "pending-restart"

Result = tuple[dict, str, str]


class ReinstallRefused(Exception):
    """Why an integration cannot be reinstalled now; its text is shown to the agent or in Health."""


@dataclass(frozen=True)
class Reinstall:
    """One integration's Marketplace repository at the version installed: what Review shows, and the install."""

    domain: str
    repository: str
    name: str
    full_name: str
    version: str

    @property
    def binding(self) -> dict[str, str]:
        """What Review showed; an approved run refuses a repository or version that changed since."""
        return {"domain": self.domain, "repository": self.repository, "version": self.version}

    def diff(self, action_key: str = "integration.reinstall") -> dict[str, Any]:
        return {
            "kind": "config_diff", **_summary(action_key, label=self.name, version=self.version),
            "target": {"type": "integration", "id": self.domain, "label": self.name},
            "before": json.dumps({"repository": self.full_name, "installed": self.version}, ensure_ascii=False),
            "after": json.dumps({"repository": self.full_name, "installed": self.version, "files": "downloaded again",
                                 "restart_required": True}, ensure_ascii=False),
            "preview": {"domain": self.domain, "repository": self.full_name, "version": self.version},
        }

    async def install(self, hass: HomeAssistant) -> dict[str, Any]:
        """Send the Marketplace's install command for the installed version. Raises ReinstallRefused before
        anything was sent, or HealthRepairFailed with the tool result when the outcome is not clean."""
        check_request_authority()
        try:
            await async_ws_command(hass, INSTALL_COMMAND, {"repository": self.repository, "version": self.version},
                                   timeout=600)
        except WsCommandNotDispatchedError:
            raise ReinstallRefused("Home Assistant refused the Marketplace install before it ran; nothing was changed.") from None
        except WsDispatchError as err:
            # The Marketplace's own message: a refused GitHub download, the warning not accepted, a failed write.
            _LOGGER.warning("The Marketplace did not reinstall %s: %s", self.domain, err)
            raise HealthRepairFailed((_tool_uncertain({
                "status": "unknown", "retry_safe": True,
                "message": (f"The Marketplace reported an error while reinstalling {self.name}: {err}. Its files may "
                            "be partly replaced. Check the integration's page in the Marketplace, then try again."),
            }), "invalid_request", self.domain)) from None
        return {"domain": self.domain, "repository": self.full_name, "version": self.version,
                "reinstalled": True, "restart_required": True,
                "note": "Home Assistant loads the reinstalled files at its next restart."}


async def plan_reinstall(hass: HomeAssistant, domain: str) -> Reinstall:
    """The Marketplace repository that installed ``domain``, at its installed version, or ReinstallRefused."""
    if domain == DOMAIN:
        raise ReinstallRefused("Phoenix MCP cannot reinstall itself; the Marketplace holds the other edition.")
    try:
        rows = await async_ws_command(hass, LIST_COMMAND, {"categories": ["integration"]})
    except WsDispatchError:
        raise ReinstallRefused("The Marketplace is not set up in this Home Assistant, so nothing can be reinstalled.") from None
    row = next((row for row in rows or () if isinstance(row, dict) and row.get("domain") == domain
                and row.get("installed")), None)
    if row is None:
        raise ReinstallRefused(
            "This integration was not installed from the Marketplace, so Phoenix cannot download it again. A built-in "
            "integration comes with Home Assistant; reinstall a hand-copied one the way it was installed.")
    version = str(row.get("installed_version") or "")
    if not version:
        raise ReinstallRefused("The Marketplace does not know which version of this integration is installed.")
    if row.get("status") == _PENDING_RESTART:
        raise ReinstallRefused("The Marketplace has already replaced this integration's files; restart Home Assistant first.")
    return Reinstall(domain=domain, repository=str(row["id"]), name=str(row.get("name") or domain),
                     full_name=str(row.get("full_name") or row.get("name") or domain), version=version)


def _entries(hass: HomeAssistant, domain: str) -> list[Any]:
    return [entry for entry in hass.config_entries.async_entries(domain) if entry.source != SOURCE_IGNORE]


GUARDRAIL_REFUSAL = ("A guardrail keeps this integration from being changed, so it cannot be reinstalled. "
                     "Change its guardrail in Guardrails first.")


def guardrail_blocked(hass: HomeAssistant, domain: str) -> list[tuple[str, str, str]]:
    """(entity or config entry, rule, reason) for each part of an integration that Hide or Read-only holds."""
    rules = rules_of(hass)
    if rules is None or not rules.has_rules():
        return []
    blocked: list[tuple[str, str, str]] = []
    for entry in _entries(hass, domain):
        context = config_entry_registry_context(entry.entry_id, hass)
        entity_ids = sorted(context.entity_ids) if context is not None else []
        if not entity_ids and rules.own_rule("integrations", entry.domain) in (RULE_HIDE, RULE_READ_ONLY):
            blocked.append((entry.entry_id, "rule:unresolved_config_entry", GUARDRAIL_REFUSAL))
        blocked += [(entity_id, f"rule:{mode}", GUARDRAIL_REFUSAL) for entity_id in entity_ids
                    if (mode := rules.effective(hass, entity_id).mode) in (RULE_HIDE, RULE_READ_ONLY)]
    return blocked


def guardrail_refusal(hass: HomeAssistant, domain: str) -> str | None:
    """Why the owner's guardrails refuse reinstalling ``domain``, without a key: the Health repair's check.

    The same verdict the agent tool's scope check reaches: Hide or Read-only refuses, on any entity of the
    integration or, for an entry without entities, on the integration itself. Confirm does not: every
    reinstall waits for an administrator in Review, which is the approval Confirm asks for. An unreadable
    rules file refuses.
    """
    rules = rules_of(hass)
    if rules is None:
        return None
    return GUARDRAIL_REFUSAL if rules.unreadable is not None or guardrail_blocked(hass, domain) else None


def _scope(hass: HomeAssistant, data: PhoenixData, access_key: AccessKeyRecord, domain: str
           ) -> tuple[dict[str, str], Result | None]:
    """Each config entry's guardrail fingerprint, or why the key may not reinstall the integration.

    Write scope over every entry of the integration, as remove_integration needs for one, and no guardrail
    on them that refuses; an entry a guardrail sends to approval is covered by the review every call gets.
    """
    entries = _entries(hass, domain)
    if not entries:
        return {}, (_tool_error("Integration not found."), "not_found", domain)
    fingerprints: dict[str, str] = {}
    for entry in entries:
        if (error := _config_entry_write_error(entry.entry_id, access_key, hass)) is not None:
            return {}, (error[0], error[1], domain)
        context = config_entry_registry_context(entry.entry_id, hass)
        if context is not None and not context.entity_ids:
            # No entity to judge: the integration's own guardrail decides, and Confirm is met by the review
            # every reinstall gets (core's generic check refuses any rule but Allow here).
            if (refusal := guardrail_refusal(hass, domain)) is not None:
                fire_rule_blocked_event(hass, access_key, guardrail_blocked(hass, domain))
                return {}, (_tool_error(refusal), "denied", domain)
            rules = rules_of(hass)
            fingerprints[entry.entry_id] = f"integration:{(rules.own_rule('integrations', entry.domain) if rules else None) or 'inherit'}"
            continue
        resolved = _config_entry_action_decision(data, access_key, hass, entry, actions=["reinstall"])
        if isinstance(resolved, tuple):
            return {}, resolved
        if resolved.decision == "deny":
            fire_rule_blocked_event(hass, access_key, resolved.blocked)
            return {}, _config_entry_rule_error(entry.entry_id, resolved)
        fingerprints[entry.entry_id] = resolved.fingerprint
    return fingerprints, None


def _reviewed(subject: Reinstall, fingerprints: dict[str, str]) -> dict[str, Any]:
    return {**subject.binding, "entries": fingerprints}


async def _tool_reinstall_integration(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
    request_id: str = "", client_ip: str | None = None,
) -> Result:
    """MCP tool: queue a reinstall of one Marketplace integration for an administrator; never runs without one."""
    tool = REINSTALL_INTEGRATION
    if effective_cap(access_key, CAP_RESTART) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    args, error = handler_arguments(tool, args)
    if error:
        return _tool_error(error), "invalid_request", tool
    domain = str(args.get("domain") or "").strip()
    if not domain:
        return _tool_error("domain is required."), "invalid_request", tool
    fingerprints, refusal = _scope(hass, data, access_key, domain)
    if refusal is not None:
        return refusal
    try:
        subject = await plan_reinstall(hass, domain)
    except ReinstallRefused as err:
        return _tool_refused_before_write(str(err)), "invalid_request", domain
    bound = _bind_reviewed({"domain": domain}, _reviewed(subject, fingerprints))
    # Every reinstall goes to an administrator, as every update install does.
    blocked = await _gate(
        CAP_RESTART, access_key, hass, data, tool_name=tool, args=bound, request_id=request_id,
        client_ip=client_ip, diff=lambda: subject.diff(), review=True,
    )
    if blocked is not None:
        return blocked
    return await _execute_reinstall_integration(bound, access_key, hass, data)


@write_boundary
async def _execute_reinstall_integration(
    args: dict, access_key: AccessKeyRecord, hass: HomeAssistant, data: PhoenixData,
) -> Result:
    """Recheck the key, its scope, the guardrails and the reviewed repository and version, then install once.

    Runs only as an approved request: a call reaching it any other way changes nothing.
    """
    tool = REINSTALL_INTEGRATION
    if effective_cap(access_key, CAP_RESTART) == CAP_DENY:
        return _tool_error(_CAP_FORBIDDEN_MESSAGE), "denied", tool
    if not _approved_exec_ctx.get():
        return _tool_refused_before_write("A reinstall runs only after an administrator approves it in Review."), \
            "invalid_request", tool
    domain = str(args.get("domain") or "").strip()
    fingerprints, refusal = _scope(hass, data, access_key, domain)
    if refusal is not None:
        return refusal
    try:
        subject = await plan_reinstall(hass, domain)
    except ReinstallRefused as err:
        return _tool_refused_before_write(str(err)), "invalid_request", domain
    if stale := _reviewed_conflict(args, _reviewed(subject, fingerprints), tool):
        return stale[0], stale[1], domain
    try:
        result = await subject.install(hass)
    except ReinstallRefused as err:
        return _tool_refused_before_write(str(err)), "invalid_request", domain
    except HealthRepairFailed as err:
        return err.result
    return _tool_success(json.dumps(result)), "allowed", f"integration:{domain}"
