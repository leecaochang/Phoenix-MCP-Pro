"""Warn when the Marketplace still records the Marketplace edition as the owner of this folder.

The Marketplace tracks installs in its own store and only checks that the folder exists, so Pro
copied over the Marketplace edition would be replaced by that edition's next update. Its update
entity is the public signal: the picture names the domain and the release URL names the repository.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from ..const import DOMAIN, PRO_GITHUB_URL

ISSUE_MARKETPLACE_OWNS_FOLDER = "marketplace_owns_folder"
_PICTURE = f"/api/brands/integration/{DOMAIN}/icon.png"


def _is_pro_repository(release_url: str) -> bool:
    url, pro = release_url.lower().rstrip("/"), PRO_GITHUB_URL.lower()
    return url == pro or url.startswith(pro + "/")


@callback
def marketplace_edition_owns_folder(hass: HomeAssistant) -> bool:
    """Whether a Marketplace update entity for this domain belongs to a repository other than Pro's."""
    for entry in er.async_get(hass).entities.values():
        if entry.platform != "marketplace" or entry.domain != "update":
            continue
        state = hass.states.get(entry.entity_id)
        if state is None or state.attributes.get("entity_picture") != _PICTURE:
            continue
        if not _is_pro_repository(str(state.attributes.get("release_url") or "")):
            return True
    return False


@callback
def _async_check(hass: HomeAssistant) -> None:
    if marketplace_edition_owns_folder(hass):
        ir.async_create_issue(
            hass, DOMAIN, ISSUE_MARKETPLACE_OWNS_FOLDER, is_fixable=False, is_persistent=False,
            severity=ir.IssueSeverity.WARNING, translation_key=ISSUE_MARKETPLACE_OWNS_FOLDER,
            learn_more_url=PRO_GITHUB_URL,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_MARKETPLACE_OWNS_FOLDER)


async def async_setup_ownership_check(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Check once Home Assistant has started, when the Marketplace's update entities exist."""
    if hass.state is CoreState.running:
        _async_check(hass)
        return
    remove: list = []

    @callback
    def _started(_event: Event) -> None:
        # async_listen_once removes itself on firing; unload must not remove it again.
        remove.clear()
        _async_check(hass)

    remove.append(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _started))
    entry.async_on_unload(lambda: remove.pop()() if remove else None)
