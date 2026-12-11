"""Personas in Phoenix MCP Pro: which Pro capabilities each grants, and keys adopting them on upgrade.

Pro gives five personas some of its capabilities, all at Confirm. A key still on one of them
when the store loads, coming from the Marketplace edition with every Pro capability at Deny,
takes them; a Custom key, Home Companion, a key whose persona label no longer matches its
settings and a key whose Pro capabilities were set by hand stay as they are.

The real access key store loads stored records; only the storage file is a stand-in.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest
from homeassistant.util.dt import utcnow

from custom_components.phoenix_mcp.access_key_store import AccessKeyRecord, AccessKeyStore, snapshot_preset
from custom_components.phoenix_mcp.const import CAP_ALLOW, CAP_CONFIRM, CAP_DENY, STORAGE_VERSION
from custom_components.phoenix_mcp.edition import EDITION, EDITION_CAPABILITY_NAMES
from custom_components.phoenix_mcp.personas import PERSONA_DEFINITIONS, detect_persona, persona_edition_caps

PRO_GRANTS = {
    "home_admin": {"cap_yaml_write", "cap_file_write", "cap_esphome_write", "cap_core_config"},
    "automation_builder": {"cap_yaml_write"},
    "power_user": {"cap_yaml_write"},
    "dashboard_designer": {"cap_file_write"},
    "esphome": {"cap_esphome_write"},
}


def _record(persona: str, **edition: str) -> AccessKeyRecord:
    """A key stored on a persona with that persona's core capabilities."""
    record = AccessKeyRecord(id=str(uuid.uuid4()), name=persona, access_key_hash=uuid.uuid4().hex,
                             created_at=utcnow(), created_by="u", persona=persona)
    for cap, mode in PERSONA_DEFINITIONS.get(persona, PERSONA_DEFINITIONS["read_only"]).items():
        record.set_cap_mode(cap, mode)
    for cap, mode in edition.items():
        record.set_cap_mode(cap, mode)
    return record


async def _load(hass, *records: AccessKeyRecord) -> tuple[AccessKeyStore, AsyncMock]:
    storage = AsyncMock()
    storage.async_load.return_value = {"version": STORAGE_VERSION,
                                       "access_keys": [r.to_storage_dict() for r in records]}
    store = AccessKeyStore(hass, storage)
    await store.async_load()
    return store, storage


def test_pro_grants_these_personas_its_capabilities_at_confirm():
    assert {persona: set(caps) for persona, caps in EDITION.persona_caps.items()} == PRO_GRANTS
    assert all(set(caps.values()) == {CAP_CONFIRM} for caps in EDITION.persona_caps.values())
    assert "cap_debug_read" not in {cap for caps in EDITION.persona_caps.values() for cap in caps}


@pytest.mark.parametrize("persona", sorted(PRO_GRANTS))
async def test_a_persona_key_from_the_marketplace_edition_adopts_its_pro_capabilities(hass, persona):
    record = _record(persona)
    before = record.settings_version
    store, storage = await _load(hass, record)
    loaded = store.get_access_key_by_id(record.id)
    assert loaded.edition_caps == persona_edition_caps(persona)
    assert {cap for cap, mode in loaded.edition_caps.items() if mode == CAP_CONFIRM} == PRO_GRANTS[persona]
    assert loaded.persona == persona and detect_persona(loaded.caps_dict()) == persona
    assert loaded.settings_version > before
    storage.async_save.assert_awaited()


@pytest.mark.parametrize("record", [
    pytest.param(lambda: _record("custom"), id="custom"),
    pytest.param(lambda: _record("home_companion"), id="home_companion"),
    pytest.param(lambda: _record("read_only"), id="persona_without_pro_grants"),
    pytest.param(lambda: _record("home_admin", cap_debug_read=CAP_ALLOW), id="pro_capability_set_by_hand"),
])
async def test_other_keys_keep_their_pro_capabilities(hass, record):
    stored = record()
    expected = {cap: stored.cap_mode(cap) for cap in EDITION_CAPABILITY_NAMES}
    store, storage = await _load(hass, stored)
    loaded = store.get_access_key_by_id(stored.id)
    assert {cap: loaded.cap_mode(cap) for cap in EDITION_CAPABILITY_NAMES} == expected
    storage.async_save.assert_not_awaited()


async def test_a_stale_persona_label_is_not_adopted(hass):
    """A label that no longer matches the key's settings decides nothing."""
    record = _record("home_admin")
    record.set_cap_mode("cap_restart", CAP_DENY)
    store, _ = await _load(hass, record)
    assert set(store.get_access_key_by_id(record.id).edition_caps.values()) <= {CAP_DENY}


async def test_adoption_happens_once(hass):
    record = _record("esphome")
    store, _ = await _load(hass, record)
    adopted = store.get_access_key_by_id(record.id)
    _store, storage = await _load(hass, adopted)
    storage.async_save.assert_not_awaited()


async def test_changing_an_adopted_pro_capability_makes_the_key_custom(hass):
    store, _ = await _load(hass, _record("dashboard_designer"))
    (key,) = store.list_access_keys()
    async with store.async_lock:
        await store.async_patch_access_key(key.id, cap_file_write=CAP_DENY)
    assert store.get_access_key_by_id(key.id).persona == "custom"


def test_every_persona_without_pro_grants_keeps_every_pro_capability_at_deny():
    for persona in set(PERSONA_DEFINITIONS) - set(PRO_GRANTS):
        assert set(persona_edition_caps(persona).values()) == {CAP_DENY}
    assert set(persona_edition_caps("home_admin")) == set(EDITION_CAPABILITY_NAMES)


# To append to ../phoenix-mcp-pro/overlay/tests/pro/test_personas_pro.py

async def test_a_key_marked_custom_by_another_edition_takes_nothing_and_reads_custom(hass):
    """It only matched the persona because the Marketplace edition had dropped its Pro half."""
    record = _record("home_admin")
    record.edition_caps_declined = True
    record.presets = [snapshot_preset(record, "Home")]
    store, _ = await _load(hass, record)
    loaded = store.get_access_key_by_id(record.id)
    assert loaded.persona == "custom" and set(loaded.edition_caps.values()) == {CAP_DENY}
    assert loaded.presets[0].persona == "custom"
    assert {loaded.presets[0].caps[cap] for cap in EDITION_CAPABILITY_NAMES} == {CAP_DENY}


async def test_a_presets_persona_adopts_its_pro_capabilities_with_the_key(hass):
    """Applying the preset must not take away what the same persona gave the key."""
    record = _record("home_admin")
    record.presets = [snapshot_preset(record, "Home")]
    store, _ = await _load(hass, record)
    (preset,) = store.get_access_key_by_id(record.id).presets
    assert {cap for cap, mode in preset.caps.items() if cap in EDITION_CAPABILITY_NAMES and mode == CAP_CONFIRM} \
        == PRO_GRANTS["home_admin"]
    assert detect_persona(preset.caps) == preset.persona == "home_admin"


@pytest.mark.parametrize("persona", ["custom", "read_only", "home_companion"])
async def test_a_preset_without_a_pro_persona_keeps_its_capabilities(hass, persona):
    record = _record(persona)
    record.presets = [snapshot_preset(record, "Other")]
    store, storage = await _load(hass, record)
    (preset,) = store.get_access_key_by_id(record.id).presets
    assert {preset.caps[cap] for cap in EDITION_CAPABILITY_NAMES} == {CAP_DENY}
    storage.async_save.assert_not_awaited()
