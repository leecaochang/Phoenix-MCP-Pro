"""Pro warns when the Marketplace still records the Marketplace edition as the folder's owner."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.phoenix_mcp.const import DOMAIN, GITHUB_URL, PRO_GITHUB_URL
from custom_components.phoenix_mcp.edition import EDITION, EDITION_NAME
from custom_components.phoenix_mcp.pro.ownership import (
    ISSUE_MARKETPLACE_OWNS_FOLDER, _async_check, async_setup_ownership_check, marketplace_edition_owns_folder,
)

_PICTURE = f"/api/brands/integration/{DOMAIN}/icon.png"


def _update(hass: HomeAssistant, unique_id: str, picture: str | None, release_url: str,
            platform: str = "marketplace") -> str:
    entry = er.async_get(hass).async_get_or_create("update", platform, unique_id)
    hass.states.async_set(entry.entity_id, "off", {"entity_picture": picture, "release_url": release_url})
    return entry.entity_id


def test_this_build_is_the_pro_edition():
    assert EDITION_NAME == "pro"
    assert EDITION.async_setup is async_setup_ownership_check


async def test_nothing_to_warn_about_without_the_marketplace(hass: HomeAssistant):
    assert not marketplace_edition_owns_folder(hass)


@pytest.mark.parametrize("release_url", [f"{GITHUB_URL}/releases/tag/v2.3.0", GITHUB_URL])
async def test_the_marketplace_edition_owning_the_folder_is_found(hass: HomeAssistant, release_url):
    _update(hass, "1", _PICTURE, release_url)
    assert marketplace_edition_owns_folder(hass)


@pytest.mark.parametrize("release_url", [
    f"{PRO_GITHUB_URL}/releases/tag/v2.3.0", PRO_GITHUB_URL, f"{PRO_GITHUB_URL.upper()}/releases/tag/v2.3.0",
])
async def test_pro_owning_the_folder_is_not_a_problem(hass: HomeAssistant, release_url):
    _update(hass, "1", _PICTURE, release_url)
    assert not marketplace_edition_owns_folder(hass)


async def test_other_integrations_and_platforms_are_ignored(hass: HomeAssistant):
    _update(hass, "1", "/api/brands/integration/other/icon.png", f"{GITHUB_URL}/releases/tag/v1")
    _update(hass, "2", _PICTURE, f"{GITHUB_URL}/releases/tag/v1", platform="hacs")
    _update(hass, "3", None, f"{GITHUB_URL}/releases/tag/v1")
    assert not marketplace_edition_owns_folder(hass)


async def test_a_repository_whose_name_only_starts_like_pros_is_not_pro(hass: HomeAssistant):
    _update(hass, "1", _PICTURE, f"{PRO_GITHUB_URL}-fork/releases/tag/v1")
    assert marketplace_edition_owns_folder(hass)


async def test_the_repair_is_raised_and_withdrawn(hass: HomeAssistant):
    registry = ir.async_get(hass)
    entity_id = _update(hass, "1", _PICTURE, f"{GITHUB_URL}/releases/tag/v2.3.0")
    _async_check(hass)
    issue = registry.async_get_issue(DOMAIN, ISSUE_MARKETPLACE_OWNS_FOLDER)
    assert issue is not None and issue.translation_key == ISSUE_MARKETPLACE_OWNS_FOLDER
    assert issue.severity == ir.IssueSeverity.WARNING and not issue.is_fixable
    hass.states.async_set(entity_id, "off",
                          {"entity_picture": _PICTURE, "release_url": f"{PRO_GITHUB_URL}/releases/tag/v2.3.0"})
    _async_check(hass)
    assert registry.async_get_issue(DOMAIN, ISSUE_MARKETPLACE_OWNS_FOLDER) is None


class _Entry:
    """Records the unload callbacks a setup hook registers."""

    def __init__(self) -> None:
        self.unloads: list = []

    def async_on_unload(self, fn) -> None:
        self.unloads.append(fn)


async def test_the_check_waits_for_start_and_unload_removes_only_an_unfired_listener(hass: HomeAssistant):
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
    from homeassistant.core import CoreState

    _update(hass, "1", _PICTURE, f"{GITHUB_URL}/releases/tag/v2.3.0")
    hass.set_state(CoreState.starting)
    entry = _Entry()
    await async_setup_ownership_check(hass, entry)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_MARKETPLACE_OWNS_FOLDER) is None
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_MARKETPLACE_OWNS_FOLDER) is not None
    for fn in entry.unloads:
        fn()  # already fired: must not remove the listener a second time

    unfired = _Entry()
    await async_setup_ownership_check(hass, unfired)
    for fn in unfired.unloads:
        fn()
    hass.set_state(CoreState.running)


async def test_a_running_home_assistant_is_checked_at_once(hass: HomeAssistant):
    _update(hass, "1", _PICTURE, f"{GITHUB_URL}/releases/tag/v2.3.0")
    await async_setup_ownership_check(hass, _Entry())
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_MARKETPLACE_OWNS_FOLDER) is not None
