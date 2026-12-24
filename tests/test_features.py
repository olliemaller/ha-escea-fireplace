"""Tests for the maximum run time and the fault event."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

from aioescea import EsceaConnectionError
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.escea_fireplace.const import (
    CONF_GENERATION,
    CONF_LIGHTING_LOCK,
    CONF_MAX_RUN_HOURS,
    CONF_SERIAL,
    DOMAIN,
    EVENT_AUTO_OFF,
    GEN3,
)
from homeassistant.const import CONF_HOST, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .conftest import G3_HOST, FakeG3

FAULT = "event.escea_654321_fault"
OFF = {"on": "false"}


@pytest.fixture(autouse=True)
def no_gap() -> None:
    with patch("aioescea.ncapi.MIN_REQUEST_GAP", 0):
        yield


def _entry(hours: int = 0) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="654321",
        title="Escea 654321",
        data={CONF_HOST: G3_HOST, CONF_SERIAL: 654321, CONF_GENERATION: GEN3},
        options={CONF_MAX_RUN_HOURS: hours} if hours else {},
    )


async def _setup(hass: HomeAssistant, hours: int = 0) -> MockConfigEntry:
    entry = _entry(hours)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _wait(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: float
) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _set(hass: HomeAssistant, entry: MockConfigEntry, fire: FakeG3, **kw):
    fire.state.update(kw)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


# Maximum run time -----------------------------------------------------------


async def test_turns_off_after_limit(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    events = async_capture_events(hass, EVENT_AUTO_OFF)
    fake_g3.state["state"] = "heating"
    entry = await _setup(hass, hours=2)
    await _wait(hass, freezer, 119)
    assert OFF not in fake_g3.posts
    await _wait(hass, freezer, 2)
    assert fake_g3.posts == [OFF]
    assert fake_g3.state["state"] == "shutting_down"
    assert [e.data for e in events] == [
        {"entry_id": entry.entry_id, "name": "Escea 654321", "hours": 2}
    ]
    # Off now, so nothing more is sent.
    await _wait(hass, freezer, 300)
    assert fake_g3.posts == [OFF]


async def test_disabled_does_nothing(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    fake_g3.state["state"] = "heating"
    await _setup(hass)
    await _wait(hass, freezer, 13 * 60)
    assert fake_g3.posts == []


async def test_reload_carries_on_counting(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    fake_g3.state["state"] = "heating"
    entry = await _setup(hass, hours=2)
    await _wait(hass, freezer, 90)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _wait(hass, freezer, 28)
    assert fake_g3.posts == []
    await _wait(hass, freezer, 3)  # 2 h on, 31 minutes since the reload
    assert fake_g3.posts == [OFF]


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), None])
async def test_restart_with_impossible_temperatures_carries_on_counting(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory, bad: object
) -> None:
    fake_g3.state["state"] = "heating"
    entry = await _setup(hass, hours=2)
    await _wait(hass, freezer, 90)
    fake_g3.state.update(room_temp_deci_c=bad, target_temp_deci_c=bad)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _wait(hass, freezer, 28)
    assert fake_g3.posts == []
    await _wait(hass, freezer, 3)
    assert fake_g3.posts == [OFF]


async def test_restart_uses_the_saved_start(
    hass: HomeAssistant,
    fake_g3: FakeG3,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """Past the limit already: turned off at startup."""
    fake_g3.state["state"] = "heating"
    entry = _entry(hours=2)
    on_since = dt_util.utcnow() - timedelta(hours=3)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "data": {"on_since": on_since.isoformat()},
    }
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _wait(hass, freezer, 0.1)
    assert fake_g3.posts == [OFF]
    await _wait(hass, freezer, 0.1)
    # Off now, so the count is forgotten.
    assert hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]["on_since"] is None

    assert await hass.config_entries.async_remove(entry.entry_id)
    assert f"{DOMAIN}.{entry.entry_id}" not in hass_storage


async def test_turning_the_limit_off_forgets_the_count(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    fake_g3.state["state"] = "heating"
    entry = await _setup(hass, hours=2)
    await _wait(hass, freezer, 90)
    for hours in (0, 2):
        hass.config_entries.async_update_entry(
            entry, options={CONF_MAX_RUN_HOURS: hours}
        )
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    await _wait(hass, freezer, 90)
    assert fake_g3.posts == []


@pytest.mark.parametrize("state", ["error", "something_new"])
async def test_unclear_state_keeps_the_clock(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory, state: str
) -> None:
    """Error and unknown states don't say the fire is off."""
    fake_g3.state["state"] = "heating"
    entry = await _setup(hass, hours=2)
    await _wait(hass, freezer, 90)
    await _set(hass, entry, fake_g3, state=state)
    await _set(hass, entry, fake_g3, state="heating")
    await _wait(hass, freezer, 28)
    assert fake_g3.posts == []
    await _set(hass, entry, fake_g3, state=state)
    await _wait(hass, freezer, 3)
    assert fake_g3.posts == [OFF]


async def test_error_after_off_is_not_reported_as_burning(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    """A fire stuck in error gets two Offs, then no more and no issue."""
    fake_g3.state["state"] = "heating"
    await _setup(hass, hours=1)
    fake_g3.ignore_off = True
    fake_g3.state["state"] = "error"
    await _wait(hass, freezer, 61)
    for _ in range(6):
        await _wait(hass, freezer, 2)
    assert fake_g3.posts == [OFF, OFF]
    assert not ir.async_get(hass).issues


@pytest.mark.parametrize(("state", "offs"), [("starting", 2), ("heating", 3)])
async def test_relit_from_error_after_the_limit(
    hass: HomeAssistant,
    fake_g3: FakeG3,
    freezer: FrozenDateTimeFactory,
    state: str,
    offs: int,
) -> None:
    """A fire that starts again gets a full run; one found burning doesn't."""
    fake_g3.state["state"] = "heating"
    entry = await _setup(hass, hours=1)
    fake_g3.ignore_off = True
    fake_g3.state["state"] = "error"
    await _wait(hass, freezer, 61)
    for _ in range(3):
        await _wait(hass, freezer, 2)
    assert fake_g3.posts == [OFF, OFF]
    fake_g3.ignore_off = False
    await _set(hass, entry, fake_g3, state=state)
    await _wait(hass, freezer, 3)
    assert len(fake_g3.posts) == offs
    await _wait(hass, freezer, 58)
    assert fake_g3.posts == [OFF] * 3


async def test_old_saved_start_is_ignored(
    hass: HomeAssistant,
    fake_g3: FakeG3,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """Home Assistant was down for days: the fire has been off and on since."""
    fake_g3.state["state"] = "heating"
    entry = _entry(hours=2)
    on_since = dt_util.utcnow() - timedelta(hours=25)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "data": {"on_since": on_since.isoformat()},
    }
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _wait(hass, freezer, 119)
    assert fake_g3.posts == []
    await _wait(hass, freezer, 2)
    assert fake_g3.posts == [OFF]


async def test_reached_limit_isnt_forgotten_after_a_day(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    """The fire ignored every Off for over 24 h: a reload isn't a new run."""
    fake_g3.state["state"] = "heating"
    fake_g3.ignore_off = True
    entry = await _setup(hass, hours=12)
    await _wait(hass, freezer, 12 * 60 + 1)
    assert OFF in fake_g3.posts
    await _wait(hass, freezer, 13 * 60)
    assert await hass.config_entries.async_unload(entry.entry_id)
    fake_g3.posts.clear()
    fake_g3.ignore_off = False
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _wait(hass, freezer, 0.1)
    assert fake_g3.posts == [OFF]

    # Seen off, so the next run counts from the start.
    assert not entry.runtime_data.limit_reached
    await _set(hass, entry, fake_g3, state="heating")
    await _wait(hass, freezer, 11 * 60)
    assert fake_g3.posts == [OFF]


async def test_off_and_on_starts_again(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup(hass, hours=2)
    await _set(hass, entry, fake_g3, state="heating")
    await _wait(hass, freezer, 90)
    await _set(hass, entry, fake_g3, state="off")
    await _set(hass, entry, fake_g3, state="starting")
    await _wait(hass, freezer, 90)  # 3 h of running, 1.5 h since relit
    assert fake_g3.posts == []
    await _wait(hass, freezer, 31)
    assert fake_g3.posts == [OFF]


async def test_missed_poll_keeps_the_clock(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    fake_g3.state["state"] = "heating"
    entry = await _setup(hass, hours=1)
    coordinator = entry.runtime_data
    with patch.object(
        coordinator.client, "async_get_status", side_effect=EsceaConnectionError("x")
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    await _wait(hass, freezer, 61)
    assert fake_g3.posts == [OFF]


async def test_retries_a_failed_turn_off(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    events = async_capture_events(hass, EVENT_AUTO_OFF)
    fake_g3.state["state"] = "heating"
    entry = await _setup(hass, hours=1)
    real_set = entry.runtime_data.client.async_set
    calls = 0

    async def flaky(**kwargs: bool) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise EsceaConnectionError("x")
        await real_set(**kwargs)

    with patch.object(entry.runtime_data.client, "async_set", flaky):
        await _wait(hass, freezer, 61)
        assert fake_g3.posts == []
        assert events == []
        await _wait(hass, freezer, 1)
    assert fake_g3.posts == [OFF]
    assert len(events) == 1


async def test_options_for_wifi_fire(hass: HomeAssistant, fake_g3: FakeG3) -> None:
    """Wi-Fi fires have options too, but not the web page's."""
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert list(result["data_schema"].schema) == [
        CONF_LIGHTING_LOCK,
        CONF_MAX_RUN_HOURS,
    ]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_MAX_RUN_HOURS: 4}
    )
    await hass.async_block_till_done()
    assert entry.options == {CONF_LIGHTING_LOCK: False, CONF_MAX_RUN_HOURS: 4}


# Fault event ----------------------------------------------------------------


async def test_fault_events(
    hass: HomeAssistant, fake_g3: FakeG3, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup(hass)
    assert hass.states.get(FAULT).state == STATE_UNKNOWN

    await _set(hass, entry, fake_g3, state="starting")
    assert hass.states.get(FAULT).state == STATE_UNKNOWN

    await _set(hass, entry, fake_g3, state="retrying")
    state = hass.states.get(FAULT)
    assert state.attributes["event_type"] == "ignition_failed"
    assert state.attributes["state"] == "retrying"
    first = state.state

    # Still retrying: not announced twice.
    await _set(hass, entry, fake_g3, room_temp_deci_c=190)
    assert hass.states.get(FAULT).state == first

    freezer.tick(timedelta(seconds=1))  # event state is its timestamp
    await _set(hass, entry, fake_g3, state="error")
    state = hass.states.get(FAULT)
    assert state.attributes["event_type"] == "fault"
    assert state.state != first
    second = state.state

    freezer.tick(timedelta(seconds=1))  # event state is its timestamp
    await _set(hass, entry, fake_g3, state="off", errors=True)
    state = hass.states.get(FAULT)
    assert state.attributes["event_type"] == "fault"
    assert state.attributes["stored_errors"] is True
    assert state.state != second


async def test_fault_at_startup_not_announced(
    hass: HomeAssistant, fake_g3: FakeG3
) -> None:
    fake_g3.state.update(state="error", errors=True)
    await _setup(hass)
    assert hass.states.get(FAULT).state == STATE_UNKNOWN


async def test_no_fault_event_on_ethernet_fires(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    assert not hass.states.async_entity_ids("event")
