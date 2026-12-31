"""Maximum run time: turn the fire off once it has run for too long.

This only ever turns the fire off.

The clock starts when Home Assistant sees the fire on and stops when it sees
it off, so turning the fire off and on again starts a fresh count. An error
or unknown state isn't off, so it doesn't stop the clock. The start time is
saved, so a reload or restart carries on counting. Home Assistant can't tell
whether someone relit the fire while it was down, so then the fire is turned
off early rather than late.

If the fire is still burning after an auto-off (the Off was acknowledged but
didn't take, or wasn't answered), Off is tried again every couple of
minutes, and after a few tries a Repairs issue says so.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from aioescea import FireState

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .const import CONF_MAX_RUN_HOURS, EVENT_AUTO_OFF, LOGGER, UPDATE_INTERVAL
from .coordinator import EsceaConfigEntry, async_still_on_issue

#: After an auto-off, how soon to try again if the fire is still on: after
#: the 66 s shutdown window and a status poll.
RETRY_AFTER = timedelta(minutes=2)
#: Failed tries in a row before raising a Repairs issue.
ISSUE_AFTER_TRIES = 3
#: A saved start older than this (the longest limit is 12 h) is from before a
#: long time down, not this run, unless the limit had been reached.
MAX_START_AGE = timedelta(hours=24)


@callback
def async_setup_auto_off(hass: HomeAssistant, entry: EsceaConfigEntry) -> None:
    """Watch the fire if a maximum run time is set."""
    hours = int(entry.options.get(CONF_MAX_RUN_HOURS, 0))
    coordinator = entry.runtime_data
    if not hours:
        coordinator.async_set_on_since(None)
        return
    unsub: CALLBACK_TYPE | None = None
    #: Off tries since the fire was last seen off. 0: not turned off yet.
    tries = 0
    #: The last try wasn't answered, so the event is still to be fired.
    unannounced = False
    #: The last reading was an error or unknown state, neither on nor off.
    unclear = False

    @callback
    def cancel() -> None:
        nonlocal unsub
        if unsub:
            unsub()
            unsub = None

    @callback
    def announce() -> None:
        hass.bus.async_fire(
            EVENT_AUTO_OFF,
            {"entry_id": entry.entry_id, "name": entry.title, "hours": hours},
        )

    async def turn_off(_: datetime) -> None:
        nonlocal unsub, tries, unannounced
        unsub = None
        unannounced = False
        tries += 1
        coordinator.async_set_limit_reached()
        if tries >= ISSUE_AFTER_TRIES:
            async_still_on_issue(hass, entry, still_on=True)
        LOGGER.warning(
            "%s has run for %s hours, the maximum run time; turning it off",
            entry.title,
            hours,
        )
        try:
            await coordinator.async_turn_off()
        except HomeAssistantError as err:
            LOGGER.warning("Couldn't turn %s off, trying again: %s", entry.title, err)
            cancel()
            unannounced = True
            unsub = async_call_later(hass, UPDATE_INTERVAL, turn_off)
            return
        announce()
        # Listeners only hear about changes, so if the fire still reads on,
        # check() isn't called: arm the retry here.
        if coordinator.data.status.is_on and unsub is None:
            unsub = async_call_later(hass, RETRY_AFTER, turn_off)

    @callback
    def check() -> None:
        nonlocal unsub, tries, unannounced, unclear
        # A missed poll keeps the last reading, so it doesn't stop the clock.
        status = coordinator.data.status
        relit = unclear and getattr(status, "state", None) is FireState.STARTING
        unclear = not status.is_on and not status.is_off
        if relit and tries and unsub is None:
            # Turned off in an error state, and now lit again: a new run.
            tries = 0
            coordinator.async_set_on_since(None)
        if status.is_off:
            coordinator.async_set_on_since(None)
            if unannounced:
                # The coordinator's own second try got through first.
                unannounced = False
                announce()
            if tries:
                async_still_on_issue(hass, entry, still_on=False)
            tries = 0
            cancel()
        elif unsub is None and tries and status.is_on:
            # Once the limit has been reached, a fire still on is retried
            # soon, not given another full run.
            unsub = async_call_later(hass, RETRY_AFTER, turn_off)
        elif unsub is None and not tries:
            # Never in the future, in case the clock was wrong when it started.
            now = dt_util.utcnow()
            on_since = min(coordinator.on_since or now, now)
            if now - on_since > MAX_START_AGE and not coordinator.limit_reached:
                on_since = now
            coordinator.async_set_on_since(on_since)
            left = on_since + timedelta(hours=hours) - now
            unsub = async_call_later(hass, max(left, timedelta()), turn_off)

    check()
    entry.async_on_unload(coordinator.async_add_listener(check))
    entry.async_on_unload(cancel)
