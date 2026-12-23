"""Gas safety and robustness: after an Off, nothing may relight the fire."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
import contextlib
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

from aioescea import (
    EsceaConnectionError,
    EsceaProtocolError,
    EsceaTransport,
    EsceaWebClient,
    FireMode,
    Timer,
)
from aioescea.protocol import Command
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.escea_fireplace.const import (
    CONF_GENERATION,
    CONF_MAC,
    CONF_MAX_RUN_HOURS,
    CONF_PIN,
    CONF_SERIAL,
    DATA_TRANSPORT,
    DOMAIN,
    GEN3,
)
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.const import CONF_HOST, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.util import dt as dt_util

from .conftest import FIRE_HOST, G3_HOST, PIN, SERIAL, FakeG3, FakeWeb
from .fake_fire import FakeFire

CLIMATE = f"climate.escea_{SERIAL}"
TIMER1 = f"switch.escea_{SERIAL}_timer_1"
STILL_ON = f"still_on_{SERIAL}"


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def _ready(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """Let the 66 s window pass and the ready refresh run."""
    entry.runtime_data.fireplace._busy_until = 0
    freezer.tick(timedelta(seconds=70))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


# Off wins the races (library fix, seen through the integration) ------------


async def test_on_then_off_quickly_stays_off(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire
) -> None:
    coordinator = loaded.runtime_data
    await asyncio.gather(
        coordinator.async_turn_on(),
        coordinator.async_turn_off(),
        return_exceptions=True,
    )
    await hass.async_block_till_done()
    assert not fake_fire.state.is_on
    assert Command.POWER_ON not in fake_fire.received


@pytest.mark.parametrize("mode", [FireMode.BOOST, FireMode.FLAME_EFFECT])
async def test_mode_during_off_stays_off(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire, mode: FireMode
) -> None:
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    await asyncio.gather(
        coordinator.async_set_mode(mode),
        coordinator.async_turn_off(),
        return_exceptions=True,
    )
    await hass.async_block_till_done()
    assert not fake_fire.state.is_on
    assert Command.FAN_BOOST_ON not in fake_fire.received
    assert Command.FLAME_EFFECT_ON not in fake_fire.received


async def test_off_cancels_held_commands_already_going(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire
) -> None:
    """Held commands being sent when Off is pressed don't light the fire."""
    coordinator = loaded.runtime_data
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator._pending = {"temperature": 25, "mode": FireMode.BOOST}
    real = coordinator.fireplace.async_set_temperature

    async def then_off(temperature: float) -> None:
        await real(temperature)
        # Off pressed while the held commands are going; the fire still
        # reports on (it can take a moment to start shutting down).
        await coordinator.fireplace.async_turn_off()
        fake_fire.state.is_on = True

    with patch.object(coordinator.fireplace, "async_set_temperature", then_off):
        await _refresh(hass, loaded)
    assert Command.FAN_BOOST_ON not in fake_fire.received


async def test_wifi_mode_during_off_stays_off(
    hass: HomeAssistant, fake_g3: FakeG3
) -> None:
    with patch("aioescea.ncapi.MIN_REQUEST_GAP", 0):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="654321",
            data={CONF_HOST: G3_HOST, CONF_SERIAL: 654321, CONF_GENERATION: GEN3},
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        fake_g3.state["state"] = "heating"
        await entry.runtime_data.async_refresh()
        coordinator = entry.runtime_data
        real_status = coordinator.client.async_get_status

        async def off_while_reading():  # type: ignore[no-untyped-def]
            status = await real_status()
            if not fake_g3.posts:
                await coordinator.async_turn_off()  # pressed during the read
            return status

        with (
            patch.object(coordinator.client, "async_get_status", off_while_reading),
            pytest.raises(ServiceValidationError),
        ):
            await coordinator.async_set_mode(FireMode.BOOST)
    assert fake_g3.posts == [{"on": "false"}]


# Timer saves (#4) ----------------------------------------------------------


async def test_off_during_timer_save_is_resent(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire, fake_web: FakeWeb
) -> None:
    """Off while the timer form is on its way: the form relights, Off is resent."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    handle = fake_web.handle

    async def off_during_post(method, url, data):  # type: ignore[no-untyped-def]
        if method == "post" and url.path == "/index.html":
            await coordinator.fireplace.async_turn_off()
        return await handle(method, url, data)

    # The save may report the Off as an error; either way the fire ends off.
    with (
        patch.object(fake_web, "handle", off_during_post),
        contextlib.suppress(HomeAssistantError),
    ):
        await coordinator.async_set_timer(Timer(1, None, None, False))
    assert not fake_fire.state.is_on
    assert fake_fire.received.count(Command.POWER_OFF) == 2


async def test_off_before_timer_post_stops_the_save(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire, fake_web: FakeWeb
) -> None:
    """An Off from Home Assistant before the POST stops the save, even if the
    fire still reports on."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    coordinator.web._token = None
    handle = fake_web.handle

    async def off_during_login(method, url, data):  # type: ignore[no-untyped-def]
        if url.path == "/doLogin.html":
            await coordinator.fireplace.async_turn_off()
            fake_fire.state.is_on = True  # not shut down yet
        return await handle(method, url, data)

    with (
        patch.object(fake_web, "handle", off_during_login),
        pytest.raises(HomeAssistantError, match="turned off"),
    ):
        await coordinator.async_set_timer(Timer(1, None, None, False))
    assert fake_web.saves == []


# Off during the lighting window is checked (#6) -----------------------------


async def test_ignored_off_is_resent_then_raised(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    coordinator = loaded.runtime_data
    await coordinator.async_turn_on()
    await coordinator.async_turn_off()
    fake_fire.state.is_on = True  # it ignored the Off while lighting
    await _ready(hass, loaded, freezer)
    assert fake_fire.received.count(Command.POWER_OFF) == 2
    assert not fake_fire.state.is_on
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is None

    coordinator.fireplace._busy_until = 0
    await coordinator.async_turn_on()
    await coordinator.async_turn_off()
    fake_fire.state.is_on = True
    await _ready(hass, loaded, freezer)
    fake_fire.state.is_on = True  # ignored again
    await _ready(hass, loaded, freezer)
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is not None
    assert Command.FAN_BOOST_ON not in fake_fire.received

    fake_fire.state.is_on = False  # someone turned it off at the fire
    await coordinator.async_turn_off()
    await _ready(hass, loaded, freezer)
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is None


async def _pass(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float
) -> None:
    """Let time pass in small steps, as the 30 s polls and timers see it."""
    for _ in range(round(seconds / 2)):
        freezer.tick(timedelta(seconds=2))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("reads_off_for", [0, 10, 60])
async def test_off_just_after_the_remote_lit_the_fire(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
    reads_off_for: int,
) -> None:
    """The last poll read off, but the fire is lighting: it answers Off, ignores
    it for 66 s, and may still read off for a moment."""
    await _refresh(hass, loaded)
    lit_at = dt_util.utcnow()
    handle = fake_fire._handle
    offs: list[float] = []

    def lighting(command: Command, data: bytes) -> bytes:
        since = (dt_util.utcnow() - lit_at).total_seconds()
        if command is Command.POWER_OFF:
            offs.append(since)
        ignored = command is Command.POWER_OFF and since < 66
        if not any(off >= 66 for off in offs):
            fake_fire.state.is_on = since >= reads_off_for
        reply = handle(command, data)
        if ignored:
            fake_fire.state.is_on = True
        return reply

    with patch.object(fake_fire, "_handle", lighting):
        freezer.tick(timedelta(seconds=4))  # not polled since
        await loaded.runtime_data.async_turn_off()
        assert loaded.runtime_data.fireplace.busy_remaining == 0
        await _pass(hass, freezer, 60)
        assert len(offs) == 1  # nothing wasted while it's ignored
        await _pass(hass, freezer, 80)
    assert len(offs) == 2
    assert not fake_fire.state.is_on
    assert not loaded.runtime_data._verify_off
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is None


async def test_on_is_allowed_straight_after_off_to_an_off_fire(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Checking the Off for longer doesn't block On, even over a reload, and
    an On that a person asks for ends the check."""
    await _refresh(hass, loaded)
    await loaded.runtime_data.async_turn_off()
    assert loaded.runtime_data._verify_off
    assert await hass.config_entries.async_reload(loaded.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert loaded.runtime_data._verify_off
    await loaded.runtime_data.async_turn_on()
    await _pass(hass, freezer, 140)
    assert fake_fire.state.is_on
    assert fake_fire.received.count(Command.POWER_OFF) == 1


async def test_failed_off_keeps_its_resend(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The try straight after a failed Off lands while the fire is lighting,
    so one more is sent once it's ready."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    with (
        patch.object(
            coordinator.fireplace,
            "async_turn_off",
            side_effect=EsceaConnectionError("x"),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await coordinator.async_turn_off()
    handle = fake_fire._handle

    def ignore_first(command: Command, data: bytes) -> bytes:
        reply = handle(command, data)
        if fake_fire.received.count(Command.POWER_OFF) == 1:
            fake_fire.state.is_on = True
        return reply

    with patch.object(fake_fire, "_handle", ignore_first):
        await _pass(hass, freezer, 4)
        assert fake_fire.received.count(Command.POWER_OFF) == 1
        await _pass(hass, freezer, 80)
    assert fake_fire.received.count(Command.POWER_OFF) == 2
    assert not fake_fire.state.is_on


async def test_off_pressed_during_the_resend_gets_its_own_resend(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    coordinator = loaded.runtime_data
    await coordinator.async_turn_on()
    await coordinator.async_turn_off()
    fake_fire.state.is_on = True  # ignored
    real_off = coordinator.fireplace.async_turn_off

    async def pressed_again() -> None:
        await real_off()
        coordinator._watch_off()

    with patch.object(coordinator.fireplace, "async_turn_off", pressed_again):
        await _ready(hass, loaded, freezer)
    assert fake_fire.received.count(Command.POWER_OFF) == 2
    assert coordinator._verify_off
    assert not coordinator._off_resent


async def test_failed_off_isnt_forgotten_if_the_fire_reads_off_at_first(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    with (
        patch.object(
            coordinator.fireplace,
            "async_turn_off",
            side_effect=EsceaConnectionError("x"),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await coordinator.async_turn_off()
    await _pass(hass, freezer, 10)
    assert Command.POWER_OFF not in fake_fire.received
    fake_fire.state.is_on = True  # it was lighting
    await _pass(hass, freezer, 32)
    assert not fake_fire.state.is_on


async def test_held_mode_dropped_when_off_ignored(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A mode held after an Off is never sent, even if the fire stays on."""
    coordinator = loaded.runtime_data
    await coordinator.async_turn_on()
    await coordinator.async_turn_off()
    fake_fire.state.is_on = True  # it ignored the Off
    await _refresh(hass, loaded)
    await coordinator.async_set_mode(FireMode.BOOST)  # held: still busy
    assert coordinator.data.pending == {"mode": FireMode.BOOST}
    await _ready(hass, loaded, freezer)
    assert Command.FAN_BOOST_ON not in fake_fire.received
    assert not fake_fire.state.is_on


# Availability (#5) ----------------------------------------------------------


async def test_web_read_doesnt_hide_failed_poll(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire
) -> None:
    fake_fire.drop = 100
    await _refresh(hass, loaded)
    assert hass.states.get(CLIMATE).state == STATE_UNAVAILABLE
    await loaded.runtime_data.async_refresh_web()
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == STATE_UNAVAILABLE
    assert not loaded.runtime_data.last_update_success


# Other errors (#9) -----------------------------------------------------------


async def test_bad_status_counts_as_a_failure(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    coordinator = loaded.runtime_data
    with patch.object(
        coordinator.fireplace,
        "async_get_status",
        side_effect=EsceaProtocolError("bad size"),
    ):
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator._failures == 1


async def test_bad_reply_to_command_is_translated(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    coordinator = loaded.runtime_data
    with (
        patch.object(
            coordinator.fireplace,
            "async_set_temperature",
            side_effect=EsceaProtocolError("bad"),
        ),
        pytest.raises(HomeAssistantError) as err,
    ):
        await coordinator.async_set_temperature(22)
    assert err.value.translation_key == "command_failed"


# The socket after a failed setup (#10) ----------------------------------------


async def test_failed_setup_frees_the_port(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """No fire answers: setup retries later, and UDP 3300 isn't kept."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.data[DATA_TRANSPORT].is_open


# Wrong fire at the address (#7) ---------------------------------------------


async def test_swapped_address_refuses_commands(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
) -> None:
    """Another fire answers at this address: no commands until it's sorted."""
    fake_fire.state.serial = 999999  # DHCP gave the address to another fire
    loaded.runtime_data._identity_next = dt_util.utcnow()  # check is due
    await _refresh(hass, loaded)
    assert hass.states.get(CLIMATE).state == STATE_UNAVAILABLE
    fake_fire.received.clear()
    with pytest.raises(HomeAssistantError):
        await loaded.runtime_data.async_turn_on()
    assert Command.POWER_ON not in fake_fire.received

    fake_fire.state.serial = SERIAL  # back
    loaded.runtime_data._identity_next = dt_util.utcnow()  # check is due
    await _refresh(hass, loaded)
    assert hass.states.get(CLIMATE).state != STATE_UNAVAILABLE
    await loaded.runtime_data.async_turn_on()
    assert fake_fire.state.is_on


# Config flow (#11, #12) -------------------------------------------------------


@pytest.mark.parametrize("host", ["192.0.2.1/x", "a b", "192.0.2.1\r\nX: y"])
async def test_odd_address_refused(hass: HomeAssistant, host: str) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={CONF_HOST: host}
    )
    assert result["errors"] == {"base": "invalid_host"}


async def test_dhcp_known_mac_isnt_probed(hass: HomeAssistant) -> None:
    """A configured fire's DHCP renewal only updates its address."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=str(SERIAL),
        data={
            CONF_HOST: "192.0.2.1",
            CONF_SERIAL: SERIAL,
            CONF_PIN: PIN,
            CONF_MAC: "ac:de:48:aa:bb:cc",
        },
    )
    entry.add_to_hass(hass)
    probe = AsyncMock(return_value=None)
    identify = AsyncMock()
    with (
        patch("custom_components.escea_fireplace.config_flow.async_probe", probe),
        patch("custom_components.escea_fireplace.config_flow.async_identify", identify),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_DHCP},
            data=DhcpServiceInfo(
                ip=FIRE_HOST, hostname="escea", macaddress="acde48aabbcc"
            ),
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == FIRE_HOST
    probe.assert_not_called()
    identify.assert_not_called()


async def test_dhcp_tries_udp_before_http(
    hass: HomeAssistant, fake_fire: FakeFire, fake_web: FakeWeb
) -> None:
    """An Ethernet fire is identified over UDP without touching its web page
    through the Wi-Fi probe."""
    probe = AsyncMock(return_value=None)
    with patch("custom_components.escea_fireplace.config_flow.async_probe", probe):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_DHCP},
            data=DhcpServiceInfo(
                ip=FIRE_HOST, hostname="escea", macaddress="acde48aabbcc"
            ),
        )
    assert result["step_id"] == "confirm"
    probe.assert_not_called()


# Maximum run time when the fire stays on (#14) -------------------------------


async def test_auto_off_rechecks_soon_if_still_on(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_fire: FakeFire,
    fake_web: FakeWeb,
    freezer: FrozenDateTimeFactory,
) -> None:
    fake_fire.state.is_on = True
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_MAX_RUN_HOURS: 1})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    real_off = fake_fire._handle

    def ignore_off(command, data):  # type: ignore[no-untyped-def]
        reply = real_off(command, data)
        fake_fire.state.is_on = True  # acknowledged but still burning
        return reply

    with patch.object(fake_fire, "_handle", ignore_off):
        freezer.tick(timedelta(minutes=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert fake_fire.received.count(Command.POWER_OFF) == 1
        for _ in range(3):
            entry.runtime_data.fireplace._busy_until = 0
            freezer.tick(timedelta(minutes=2))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
    assert fake_fire.received.count(Command.POWER_OFF) >= 3
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is not None


async def test_reconfigure_odd_address_refused(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    result = await loaded.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "192.0.2.1/x"}
    )
    assert result["errors"] == {"base": "invalid_host"}


async def test_resend_off_fails_quietly(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    """If the second Off can't be sent, it's logged and checked again later."""
    coordinator = loaded.runtime_data
    await coordinator.async_turn_on()
    await coordinator.async_turn_off()
    fake_fire.state.is_on = True
    with patch.object(
        coordinator.fireplace, "async_turn_off", side_effect=EsceaProtocolError("x")
    ):
        await _ready(hass, loaded, freezer)
    assert coordinator._verify_off
    assert not coordinator._off_resent  # it didn't get through
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is not None
    await _pass(hass, freezer, 34)
    assert not fake_fire.state.is_on


async def test_timer_save_after_off_leaves_an_off_fire_alone(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire, fake_web: FakeWeb
) -> None:
    coordinator = loaded.runtime_data
    handle = fake_web.handle

    async def off_during_post(method, url, data):  # type: ignore[no-untyped-def]
        if method == "post" and url.path == "/index.html":
            await coordinator.fireplace.async_turn_off()
        return await handle(method, url, data)

    with (
        patch.object(fake_web, "handle", off_during_post),
        contextlib.suppress(HomeAssistantError),
    ):
        await coordinator.async_set_timer(Timer(1, None, None, False))
    assert fake_fire.received.count(Command.POWER_OFF) == 1

    async def off_then_gone(method, url, data):  # type: ignore[no-untyped-def]
        if method == "post" and url.path == "/index.html":
            await coordinator.fireplace.async_turn_off()
            fake_fire.drop = 100
        return await handle(method, url, data)

    with (
        patch.object(fake_web, "handle", off_then_gone),
        contextlib.suppress(HomeAssistantError),
    ):
        await coordinator.async_set_timer(Timer(1, None, None, False))
    assert coordinator._verify_off


async def test_off_during_timer_saves_first_read_stops_the_save(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire, fake_web: FakeWeb
) -> None:
    """An Off landing while the save reads the power counts, even if the
    fire still reports on afterwards."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    real_status = coordinator.fireplace.async_get_status
    calls = 0

    async def off_during_read():  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        status = await real_status()
        if calls == 1:
            await coordinator.fireplace.async_turn_off()
            fake_fire.state.is_on = True  # not shut down yet
        return status

    with (
        patch.object(coordinator.fireplace, "async_get_status", off_during_read),
        pytest.raises(HomeAssistantError, match="turned off"),
    ):
        await coordinator.async_set_timer(Timer(1, None, None, False))
    assert fake_web.saves == []


# An Off that fails, or is lost to a restart ----------------------------------


async def test_failed_off_is_sent_again(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The user sees the error, and Off is still tried again."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    with (
        patch.object(
            coordinator.fireplace,
            "async_turn_off",
            side_effect=EsceaConnectionError("x"),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await coordinator.async_turn_off()
    assert fake_fire.state.is_on
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not fake_fire.state.is_on


async def test_failed_off_while_lighting_is_sent_again_soon(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The fire never got the Off, so the lighting window isn't waited out."""
    coordinator = loaded.runtime_data
    await coordinator.async_turn_on()
    with (
        patch.object(
            coordinator.fireplace,
            "async_turn_off",
            side_effect=EsceaConnectionError("x"),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await coordinator.async_turn_off()
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not fake_fire.state.is_on


async def test_off_that_keeps_failing_is_raised(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    with patch.object(
        coordinator.fireplace, "async_turn_off", side_effect=EsceaConnectionError("x")
    ):
        with pytest.raises(HomeAssistantError):
            await coordinator.async_turn_off()
        for _ in range(2):
            freezer.tick(timedelta(seconds=3))
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is not None


@dataclass
class OffLine:
    """While blocked, Off gets no answer. Everything else does."""

    blocked: bool = True
    tries: int = 0


@pytest.fixture
def off_line() -> Generator[OffLine]:
    line = OffLine()
    real = EsceaTransport.request

    async def request(
        self: EsceaTransport, host: str, command: Command, *args: Any, **kwargs: Any
    ) -> bytes:
        if command is Command.POWER_OFF and line.blocked:
            line.tries += 1
            raise EsceaConnectionError("no answer")
        return await real(self, host, command, *args, **kwargs)

    with patch.object(EsceaTransport, "request", request):
        yield line


async def _press_off_unanswered(
    hass: HomeAssistant, entry: MockConfigEntry, fake_fire: FakeFire
) -> None:
    fake_fire.state.is_on = True
    await _refresh(hass, entry)
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.async_turn_off()


@pytest.mark.parametrize("reload", [False, True])
async def test_off_is_tried_until_it_gets_through(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    off_line: OffLine,
    freezer: FrozenDateTimeFactory,
    reload: bool,
) -> None:
    """The repair shows straight away, but Off is still tried; once it gets
    through and is ignored, it's sent once more."""
    await _press_off_unanswered(hass, loaded, fake_fire)
    await _pass(hass, freezer, 4)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON)
    assert issue is not None
    assert issue.translation_key == "still_on"
    if reload:
        assert await hass.config_entries.async_reload(loaded.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    await _pass(hass, freezer, 240)
    assert loaded.runtime_data._verify_off
    assert off_line.tries >= 8

    off_line.blocked = False
    handle = fake_fire._handle

    def still_burning(command: Command, data: bytes) -> bytes:
        reply = handle(command, data)
        fake_fire.state.is_on = True
        return reply

    with patch.object(fake_fire, "_handle", still_burning):
        await _pass(hass, freezer, 240)
    assert fake_fire.received.count(Command.POWER_OFF) == 2
    assert not loaded.runtime_data._verify_off
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is not None


async def test_resend_is_tried_until_it_gets_through(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    off_line: OffLine,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The fire answers Off but ignores it while lighting, then the resend gets
    no answer for a while."""
    off_line.blocked = False
    coordinator = loaded.runtime_data
    await coordinator.async_turn_on()
    await coordinator.async_turn_off()
    fake_fire.state.is_on = True  # ignored
    off_line.blocked = True
    await _pass(hass, freezer, 76)
    assert off_line.tries == 1
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is not None
    await _pass(hass, freezer, 120)
    assert off_line.tries >= 4
    assert coordinator._verify_off
    off_line.blocked = False
    await _pass(hass, freezer, 34)
    assert not fake_fire.state.is_on
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is None


async def test_off_that_never_gets_through_stops_at_the_limit(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    off_line: OffLine,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _press_off_unanswered(hass, loaded, fake_fire)
    await _pass(hass, freezer, 9 * 60)
    assert loaded.runtime_data._verify_off
    await _pass(hass, freezer, 3 * 60)
    assert not loaded.runtime_data._verify_off
    issue = ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON)
    assert issue is not None
    assert issue.translation_key == "off_never_confirmed"
    off_line.blocked = False
    await _pass(hass, freezer, 60)
    assert Command.POWER_OFF not in fake_fire.received


@pytest.mark.parametrize("ended_by", ["on", "off_reading"])
async def test_on_or_an_off_reading_ends_the_tries(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    off_line: OffLine,
    freezer: FrozenDateTimeFactory,
    ended_by: str,
) -> None:
    await _press_off_unanswered(hass, loaded, fake_fire)
    await _pass(hass, freezer, 70)
    assert loaded.runtime_data._verify_off
    if ended_by == "on":
        await loaded.runtime_data.async_turn_on()
    else:
        fake_fire.state.is_on = False  # with the remote
        await _refresh(hass, loaded)
        fake_fire.state.is_on = True  # and lit again
    assert not loaded.runtime_data._verify_off
    off_line.blocked = False
    await _pass(hass, freezer, 120)
    assert Command.POWER_OFF not in fake_fire.received
    assert fake_fire.state.is_on


async def test_refresh_during_the_resend_doesnt_send_another(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    coordinator = loaded.runtime_data
    await coordinator.async_turn_on()
    await coordinator.async_turn_off()
    fake_fire.state.is_on = True  # ignored
    real_off = coordinator.fireplace.async_turn_off

    async def slow_off() -> None:
        await coordinator._async_update_data()  # the fire still reads on
        await real_off()

    with patch.object(coordinator.fireplace, "async_turn_off", slow_off):
        await _ready(hass, loaded, freezer)
    assert fake_fire.received.count(Command.POWER_OFF) == 2
    assert coordinator._verify_off
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is None


async def test_removing_the_fire_clears_its_repairs(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    fake_web: FakeWeb,
    off_line: OffLine,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _press_off_unanswered(hass, loaded, fake_fire)
    await _pass(hass, freezer, 4)
    freezer.move_to("2026-01-01 00:00:00+00:00")
    fake_web.clock = "12:34"
    await loaded.runtime_data.async_refresh_web()
    issues = ir.async_get(hass)
    assert {i for d, i in issues.issues if d == DOMAIN} == {
        STILL_ON,
        f"clock_drift_{SERIAL}",
    }
    assert await hass.config_entries.async_remove(loaded.entry_id)
    assert not [i for d, i in issues.issues if d == DOMAIN]


async def test_on_doesnt_cancel_the_check_of_a_later_off(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire
) -> None:
    """Off pressed while POWER_ON is on its way is still checked."""
    coordinator = loaded.runtime_data
    on = asyncio.create_task(coordinator.async_turn_on())
    while Command.POWER_ON not in fake_fire.received:
        await asyncio.sleep(0)
    off = asyncio.create_task(coordinator.async_turn_off())
    await asyncio.gather(on, off, return_exceptions=True)
    assert not fake_fire.state.is_on
    assert coordinator._verify_off


async def test_off_check_survives_a_reload(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Off ignored while lighting, then the options are saved."""
    await loaded.runtime_data.async_turn_on()
    await loaded.runtime_data.async_turn_off()
    assert await hass.config_entries.async_reload(loaded.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    # The lighting window carries over, so the check still waits for it.
    assert loaded.runtime_data.fireplace.busy_remaining > 50
    fake_fire.state.is_on = True  # it ignored the Off
    await _ready(hass, loaded, freezer)
    assert fake_fire.received.count(Command.POWER_OFF) == 2
    assert not fake_fire.state.is_on


@pytest.mark.parametrize("minutes", [1, 11])
async def test_off_check_survives_a_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    fake_fire: FakeFire,
    fake_web: FakeWeb,
    hass_storage: dict[str, Any],
    minutes: int,
) -> None:
    """The check carries on, unless the Off is so old that the fire may have
    been lit since."""
    fake_fire.state.is_on = True
    ready_at = dt_util.utcnow() - timedelta(minutes=minutes)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "data": {"verify_off": True, "ready_at": ready_at.isoformat()},
    }
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert fake_fire.state.is_on is (minutes > 10)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON)
    if minutes < 10:
        assert issue is None
        return
    assert issue is not None
    assert issue.translation_key == "off_never_confirmed"
    fake_fire.state.is_on = False
    await _refresh(hass, entry)
    assert ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON) is None


@pytest.mark.usefixtures("not_found")
@pytest.mark.parametrize("reload", [False, True])
async def test_old_off_check_is_dropped_after_an_outage(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
    reload: bool,
) -> None:
    """Nothing answers for a while after an Off, and the fire is lit since."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    await loaded.runtime_data.async_turn_off()
    fake_fire.received.clear()
    with patch.object(
        loaded.runtime_data.fireplace,
        "async_get_status",
        side_effect=EsceaConnectionError("x"),
    ):
        await _ready(hass, loaded, freezer)
        freezer.tick(timedelta(minutes=11))
        if reload:
            # Saving on unload doesn't make the check look recent.
            assert await hass.config_entries.async_unload(loaded.entry_id)
    fake_fire.state.is_on = True  # lit with the remote
    if reload:
        assert await hass.config_entries.async_setup(loaded.entry_id)
    await _refresh(hass, loaded)
    await _ready(hass, loaded, freezer)
    assert fake_fire.state.is_on
    assert Command.POWER_OFF not in fake_fire.received
    issue = ir.async_get(hass).async_get_issue(DOMAIN, STILL_ON)
    assert issue is not None
    assert issue.translation_key == "off_never_confirmed"


async def test_turning_on_forgets_an_unsent_off(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire
) -> None:
    coordinator = loaded.runtime_data
    with (
        patch.object(
            coordinator.fireplace,
            "async_turn_off",
            side_effect=EsceaConnectionError("x"),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await coordinator.async_turn_off()
    await coordinator.async_turn_on()
    assert not coordinator._off_unsent


async def test_off_is_saved_straight_away(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    """A crash after an Off doesn't lose the check."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    await loaded.runtime_data.async_turn_off()
    freezer.tick(timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass_storage[f"{DOMAIN}.{loaded.entry_id}"]["data"]["verify_off"]


# Only our own fire is lit -----------------------------------------------------


@pytest.fixture
def not_found() -> Generator[None]:
    """Looking for the fire elsewhere finds nothing, straight away."""
    with patch(
        "custom_components.escea_fireplace.coordinator.async_find", return_value=None
    ):
        yield


@pytest.mark.usefixtures("not_found")
async def test_swapped_address_checked_before_lighting(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire
) -> None:
    """DHCP swapped the fires since the last check, which isn't due yet."""
    coordinator = loaded.runtime_data
    fake_fire.state.serial = 999999
    with pytest.raises(HomeAssistantError) as err:
        await coordinator.async_turn_on()
    assert err.value.translation_key == "wrong_fireplace"
    assert Command.POWER_ON not in fake_fire.received


@pytest.mark.usefixtures("not_found")
async def test_swapped_address_checked_before_mode_and_timer(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire, fake_web: FakeWeb
) -> None:
    coordinator = loaded.runtime_data
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    fake_fire.state.serial = 999999
    with pytest.raises(HomeAssistantError):
        await coordinator.async_set_mode(FireMode.BOOST)
    coordinator._wrong_fire = False
    with pytest.raises(HomeAssistantError):
        await coordinator.async_set_timer(Timer(2, None, None, True))
    assert fake_web.saves == []
    coordinator._wrong_fire = False
    coordinator._pending = {"mode": FireMode.BOOST}  # held while lighting
    await _refresh(hass, loaded)
    assert Command.FAN_BOOST_ON not in fake_fire.received


# Timer saves while an Off is being checked -------------------------------------


async def test_timer_save_refused_while_off_is_checked(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    fake_web: FakeWeb,
) -> None:
    """The fire still reads on after an Off, so the form would carry On."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    await coordinator.async_turn_off()
    fake_fire.state.is_on = True  # not shut down yet
    with pytest.raises(ServiceValidationError) as err:
        await coordinator.async_set_timer(Timer(1, None, None, False))
    assert err.value.translation_key == "off_unconfirmed"
    assert fake_web.saves == []

    fake_fire.state.is_on = False
    coordinator.fireplace.busy_remaining = 0
    await _refresh(hass, loaded)
    await coordinator.async_set_timer(Timer(1, None, None, False))
    assert dict(fake_web.saves[0])["ON_OFF_SWITCH"] == "Off"


async def test_off_as_the_timer_form_goes_stops_it(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire, fake_web: FakeWeb
) -> None:
    """An Off after the last power read, before the form is sent."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    post = EsceaWebClient._post
    offs: list[asyncio.Task[None]] = []

    async def off_while_connecting(client, path, data, **kwargs):  # type: ignore[no-untyped-def]
        if path == "index.html":
            offs.append(asyncio.create_task(coordinator.async_turn_off()))
            await asyncio.sleep(0)
        return await post(client, path, data, **kwargs)

    with (
        patch.object(EsceaWebClient, "_post", off_while_connecting),
        pytest.raises(HomeAssistantError, match="turned off"),
    ):
        await coordinator.async_set_timer(Timer(1, None, None, False))
    await asyncio.gather(*offs)
    assert fake_web.saves == []
    assert not fake_fire.state.is_on


async def test_timer_can_be_turned_off_straight_after_off(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire, fake_web: FakeWeb
) -> None:
    """Otherwise the timer stays on and lights the fire later."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    coordinator = loaded.runtime_data
    await coordinator.async_turn_off()
    assert coordinator._verify_off  # still being checked
    await coordinator.async_set_timer(Timer(1, None, None, False))
    form = dict(fake_web.saves[0])
    assert form["TIMER1_SW"] == "Off"
    assert form["ON_OFF_SWITCH"] == "Off"


# Off doesn't wait for other commands -------------------------------------------


@pytest.mark.parametrize(
    ("method", "busy", "off"),
    [
        (
            "async_set_temperature",
            ("climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 22}),
            ("climate", "turn_off", {"entity_id": CLIMATE}),
        ),
        (
            "async_set_timer",
            ("switch", "turn_off", {"entity_id": TIMER1}),
            ("switch", "turn_off", {"entity_id": f"switch.escea_{SERIAL}_power"}),
        ),
    ],
)
async def test_off_doesnt_wait_for_another_command(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_fire: FakeFire,
    method: str,
    busy: tuple[str, str, dict[str, Any]],
    off: tuple[str, str, dict[str, Any]],
) -> None:
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    started, answer = asyncio.Event(), asyncio.Event()

    async def slow(_: object) -> None:
        started.set()
        await answer.wait()

    with patch.object(loaded.runtime_data, method, slow):
        other = asyncio.create_task(hass.services.async_call(*busy, blocking=True))
        await started.wait()
        try:
            async with asyncio.timeout(3):
                await hass.services.async_call(*off, blocking=True)
        finally:
            answer.set()
            await other
    assert not fake_fire.state.is_on


async def test_mode_select_doesnt_queue_commands(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_fire: FakeFire
) -> None:
    """PARALLEL_UPDATES = 0: a slow mode change doesn't hold up the next one."""
    fake_fire.state.is_on = True
    await _refresh(hass, loaded)
    started, answer = asyncio.Event(), asyncio.Event()
    seen: list[FireMode] = []

    async def slow_boost(mode: FireMode) -> None:
        seen.append(mode)
        if mode is FireMode.BOOST:
            started.set()
            await answer.wait()

    def select(option: str) -> Any:
        return hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": f"select.escea_{SERIAL}_mode", "option": option},
            blocking=True,
        )

    with patch.object(loaded.runtime_data, "async_set_mode", slow_boost):
        boost = asyncio.create_task(select("boost"))
        await started.wait()
        try:
            async with asyncio.timeout(3):
                await select("normal")
        finally:
            answer.set()
            await boost
    assert seen == [FireMode.BOOST, FireMode.NORMAL]
