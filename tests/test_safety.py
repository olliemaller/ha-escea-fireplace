"""Gas safety and robustness: after an Off, nothing may relight the fire."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from aioescea import EsceaProtocolError, FireMode, Timer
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
    assert coordinator._off_resent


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
