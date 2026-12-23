"""The lighting lock: nothing in Home Assistant can light the fire."""

from __future__ import annotations

from datetime import time
from unittest.mock import patch

from aioescea.protocol import Command
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.escea_fireplace.const import (
    CONF_GENERATION,
    CONF_LIGHTING_LOCK,
    CONF_SERIAL,
    DOMAIN,
    GEN3,
)
from homeassistant.const import ATTR_ENTITY_ID, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component

from .conftest import G3_HOST, SERIAL, FakeG3, FakeWeb
from .fake_fire import FakeFire

LIGHTING = {
    Command.POWER_ON,
    Command.FAN_BOOST_ON,
    Command.FLAME_EFFECT_ON,
}


async def _call(
    hass: HomeAssistant, service: str, entity_id: str, **data: object
) -> None:
    domain, name = service.split(".")
    await hass.services.async_call(
        domain, name, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


async def _refused(
    hass: HomeAssistant, service: str, entity_id: str, **data: object
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, service, entity_id, **data)
    assert err.value.translation_key == "lighting_locked"


@pytest.fixture
async def locked(
    hass: HomeAssistant, entry: MockConfigEntry, fake_fire: FakeFire, fake_web: FakeWeb
) -> MockConfigEntry:
    fake_fire.state.is_on = True
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_LIGHTING_LOCK: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_lock_refuses_lighting(
    hass: HomeAssistant,
    locked: MockConfigEntry,
    fake_fire: FakeFire,
    fake_web: FakeWeb,
) -> None:
    fire = f"escea_{SERIAL}"
    await _refused(hass, "climate.turn_on", f"climate.{fire}")
    await _refused(
        hass,
        "climate.set_temperature",
        f"climate.{fire}",
        hvac_mode="heat",
        temperature=25,
    )
    await _refused(hass, "switch.turn_on", f"switch.{fire}_power")
    for mode in ("boost", "flame_effect"):
        await _refused(
            hass, "climate.set_preset_mode", f"climate.{fire}", preset_mode=mode
        )
        await _refused(hass, "select.select_option", f"select.{fire}_mode", option=mode)
    await _refused(hass, "switch.turn_on", f"switch.{fire}_timer_2")
    await _refused(hass, "time.set_value", f"time.{fire}_timer_1_on", time=time(5, 0))
    assert not LIGHTING & set(fake_fire.received)
    assert fake_web.saves == []


async def test_lock_leaves_the_rest_alone(
    hass: HomeAssistant,
    locked: MockConfigEntry,
    fake_fire: FakeFire,
    fake_web: FakeWeb,
) -> None:
    """Off, temperature, normal mode and turning a timer off still work."""
    fire = f"escea_{SERIAL}"
    fake_fire.state.fan_boost = True
    await _call(hass, "select.select_option", f"select.{fire}_mode", option="normal")
    assert not fake_fire.state.fan_boost
    await _call(hass, "climate.set_temperature", f"climate.{fire}", temperature=25)
    assert fake_fire.state.target == 25
    await _call(hass, "switch.turn_off", f"switch.{fire}_timer_1")
    assert fake_web.timers[1][2] is False
    await _call(hass, "climate.turn_off", f"climate.{fire}")
    assert not fake_fire.state.is_on


async def test_lock_covers_scenes(
    hass: HomeAssistant, locked: MockConfigEntry, fake_fire: FakeFire
) -> None:
    fake_fire.state.is_on = False
    await locked.runtime_data.async_refresh()
    await hass.async_block_till_done()
    scene = {"name": "Cosy", "entities": {f"climate.escea_{SERIAL}": "heat"}}
    assert await async_setup_component(
        hass, "scene", {"scene": {"platform": "homeassistant", "states": [scene]}}
    )
    await hass.async_block_till_done()
    await _refused(hass, "scene.turn_on", "scene.cosy")
    assert not fake_fire.state.is_on


async def test_lock_on_wifi_fire(hass: HomeAssistant, fake_g3: FakeG3) -> None:
    fake_g3.state["state"] = "heating"
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="654321",
        title="Escea 654321",
        data={CONF_HOST: G3_HOST, CONF_SERIAL: 654321, CONF_GENERATION: GEN3},
        options={CONF_LIGHTING_LOCK: True},
    )
    entry.add_to_hass(hass)
    with patch("aioescea.ncapi.MIN_REQUEST_GAP", 0):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await _refused(hass, "climate.turn_on", "climate.escea_654321")
        await _refused(
            hass, "select.select_option", "select.escea_654321_mode", option="boost"
        )
        assert fake_g3.posts == []
        await _call(hass, "climate.turn_off", "climate.escea_654321")
    assert fake_g3.posts == [{"on": "false"}]
