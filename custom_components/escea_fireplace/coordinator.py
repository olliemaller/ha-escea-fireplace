"""Keeps one fireplace's state up to date."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta
from time import monotonic
from typing import Any

from aioescea import (
    MAX_TEMPERATURE,
    MIN_TEMPERATURE,
    NCAPI_MAX_TEMPERATURE,
    NCAPI_MIN_TEMPERATURE,
    POWER_CHANGE_BUSY_SECONDS,
    Diagnostics,
    EsceaAuthError,
    EsceaBusyError,
    EsceaConnectionError,
    EsceaError,
    EsceaFireplace,
    EsceaNcapiClient,
    EsceaStateError,
    EsceaWebClient,
    FireMode,
    FireState,
    HomePage,
    NcapiStatus,
    Status,
    Timer,
    async_find,
    mode_from_status,
    round_half_up,
)
from aioescea.protocol import Command, decode_identity

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    device_registry as dr,
    issue_registry as ir,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CLOCK_DRIFT_MINUTES,
    CONF_GENERATION,
    CONF_LIGHTING_LOCK,
    CONF_SERIAL,
    CONF_WEB_ENABLED,
    CONF_WEB_INTERVAL,
    DEFAULT_WEB_INTERVAL_MINUTES,
    DOMAIN,
    GEN2,
    GEN3,
    IDENTITY_INTERVAL,
    LOGGER,
    OFF_CHECK_LIMIT,
    REDISCOVER_AFTER_FAILURES,
    UPDATE_INTERVAL,
    WEB_MAX_BACKOFF,
    WEB_STALE_AFTER,
)
from .transport import async_broadcast_addresses, async_get_transport

type EsceaAnyCoordinator = EsceaCoordinator | EsceaG3Coordinator
type EsceaConfigEntry = ConfigEntry[EsceaAnyCoordinator]


@dataclass(frozen=True, slots=True)
class EsceaData:
    """Everything known about the fire after an update."""

    status: Status | NcapiStatus
    busy_remaining: float
    home_page: HomePage | None = None
    diagnostics: Diagnostics | None = None
    web_fresh: bool = False
    pending: dict[str, Any] = field(default_factory=dict)

    @property
    def mode(self) -> FireMode:
        """Return normal, boost or flame effect."""
        return mode_from_status(self.status)  # type: ignore[arg-type]


def g3_serial(serial: str) -> int | str:
    """Return a Wi-Fi fire's serial number the way the entry stores it."""
    return int(serial) if serial.isdigit() else serial


def async_get_store(
    hass: HomeAssistant, entry: EsceaConfigEntry
) -> Store[dict[str, Any]]:
    """Return the file that keeps this fire's state over a restart."""
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")


class EsceaBaseCoordinator(DataUpdateCoordinator[EsceaData]):
    """What both kinds of fire share: checking an Off, and the lighting lock.

    An Off is checked once the fire is ready, even if sending it failed: if
    the fire doesn't report off, Off is sent once more, and if it's still
    burning after that, a Repairs issue says so. An Off that hasn't got
    through, first or resent, is tried until it does, up to OFF_CHECK_LIMIT,
    with the Repairs issue raised from the second try. The check, and when the fire
    came on, are saved, so a reload or restart doesn't lose them.
    """

    config_entry: EsceaConfigEntry
    #: Seconds after an Off until the fire's state shows whether it worked.
    off_check_after: float

    def __init__(self, hass: HomeAssistant, entry: EsceaConfigEntry) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.data[CONF_SERIAL]}",
            update_interval=UPDATE_INTERVAL,
            always_update=False,
        )
        self.serial = entry.data[CONF_SERIAL]
        #: When the fire was first seen on, for the maximum run time.
        self.on_since: datetime | None = None
        #: The maximum run time was reached, and the fire not seen off since.
        self.limit_reached = False
        self._store = async_get_store(hass, entry)
        #: When an Off can, or could, be checked: by the clock, to save and to
        #: tell its age, and by a timer that a clock change can't move.
        self._ready_at = dt_util.utcnow()
        self._ready_after = 0.0
        self._ready_unsub: CALLBACK_TYPE | None = None
        self._verify_off = False
        self._off_resent = False
        self._off_sending = False
        self._off_unsent = False
        self._wrong_fire = False

    @property
    def _ready_in(self) -> float:
        """Seconds until the fire's state shows whether an Off worked."""
        return max(0.0, self._ready_after - monotonic())

    @callback
    def _set_ready_in(self, seconds: float) -> None:
        self._ready_after = monotonic() + seconds
        self._ready_at = dt_util.utcnow() + timedelta(seconds=seconds)

    @property
    @abstractmethod
    def _host(self) -> str: ...

    @abstractmethod
    async def _async_send_off(self) -> None:
        """Send Off, raising HomeAssistantError if that fails."""

    @abstractmethod
    async def _async_read_status(self) -> Status | NcapiStatus: ...

    # Saved state ------------------------------------------------------------

    async def async_load(self) -> None:
        """Pick up where the last run left off. Call before the first refresh."""
        self._restore(await self._store.async_load() or {})

    def _restore(self, saved: dict[str, Any]) -> None:
        self.on_since = dt_util.parse_datetime(saved.get("on_since") or "")
        self.limit_reached = saved.get("limit_reached", False)
        self._verify_off = saved.get("verify_off", False)
        self._off_resent = saved.get("off_resent", False)
        self._off_unsent = saved.get("off_unsent", False)
        self._set_ready_in(_seconds_left(saved.get("ready_at")))

    def _to_save(self) -> dict[str, Any]:
        return {
            "on_since": self.on_since.isoformat() if self.on_since else None,
            "limit_reached": self.limit_reached,
            "verify_off": self._verify_off,
            "off_resent": self._off_resent,
            "off_unsent": self._off_unsent,
            "ready_at": self._ready_at.isoformat(),
        }

    async def async_save(self) -> None:
        """Save now (on unload)."""
        await self._store.async_save(self._to_save())

    @callback
    def async_set_on_since(self, on_since: datetime | None) -> None:
        """Remember when the fire came on."""
        if on_since != self.on_since:
            self.on_since = on_since
            if on_since is None:
                self.limit_reached = False
            self._store.async_delay_save(self._to_save)

    @callback
    def async_set_limit_reached(self) -> None:
        """Remember that this run has reached the maximum run time."""
        self.limit_reached = True
        self._store.async_delay_save(self._to_save)

    # Lighting ---------------------------------------------------------------

    def _check_unlocked(self) -> None:
        """Refuse to light the fire while the lighting lock is on."""
        if self.config_entry.options.get(CONF_LIGHTING_LOCK, False):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="lighting_locked"
            )

    def _check_right_fire(self) -> None:
        if self._wrong_fire:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="wrong_fireplace",
                translation_placeholders={"host": self._host},
            )

    # Off --------------------------------------------------------------------

    async def async_turn_off(self) -> None:
        """Turn the fire off. Always allowed."""
        self._watch_off()
        self._off_sending = True
        try:
            await self._async_send_off()
        except HomeAssistantError:
            self._off_unsent = True
            raise
        finally:
            self._off_sending = False
            self._store.async_delay_save(self._to_save)
            self._schedule_ready_refresh()
        await self.async_refresh()

    @callback
    def _watch_off(self) -> None:
        """Start checking that the fire turns off."""
        self._verify_off = True
        self._off_resent = self._off_unsent = False
        self._set_ready_in(self.off_check_after)
        self._store.async_delay_save(self._to_save)

    @callback
    def _stop_watching_off(self) -> None:
        self._verify_off = self._off_unsent = False
        self._store.async_delay_save(self._to_save)

    def _off_check_due(self, status: Status | NcapiStatus) -> bool:
        """Return True if it's time to check an Off.

        Normally once the fire is ready, but there's no point waiting for a
        fire that never got the Off, unless it reads off.
        """
        return (
            self._verify_off
            and not self._off_sending
            and (not self._ready_in or (self._off_unsent and not status.is_off))
        )

    async def _async_verify_off[S: (Status, NcapiStatus)](self, status: S) -> S:
        """After an Off, once the fire is ready: is it really off?"""
        if status.is_off:
            self._stop_watching_off()
            return status
        if dt_util.utcnow() - self._ready_at > OFF_CHECK_LIMIT:
            LOGGER.warning(
                "%s doesn't report off, but the last Off is too old to send again;"
                " check the fire",
                self.config_entry.title,
            )
            self._stop_watching_off()
            if status.is_on:
                async_still_on_issue(
                    self.hass,
                    self.config_entry,
                    still_on=True,
                    reason="off_never_confirmed",
                )
            return status
        if not self._off_resent:
            LOGGER.warning(
                "%s doesn't report off after Off; sending Off again",
                self.config_entry.title,
            )
            # The resend is for an Off that got through, which the fire can ignore.
            self._off_resent = not self._off_unsent
            self._off_unsent = self._off_sending = True
            try:
                await self._async_send_off()
                self._off_unsent = False
                status = await self._async_read_status()  # type: ignore[assignment]
            except (EsceaError, HomeAssistantError) as err:
                LOGGER.warning("Couldn't send Off again: %s", err)
            finally:
                self._off_sending = False
            retry_in = 0.0
            if self._off_unsent:
                self._off_resent = False
                retry_in = UPDATE_INTERVAL.total_seconds()
                if status.is_on:
                    async_still_on_issue(self.hass, self.config_entry, still_on=True)
            self._store.async_delay_save(self._to_save)
            self._schedule_ready_refresh(retry_in)
            return status
        self._stop_watching_off()
        # A Wi-Fi fire in an error or unknown state doesn't say it's burning.
        if status.is_on:
            LOGGER.error(
                "%s is still on after more than one Off", self.config_entry.title
            )
            async_still_on_issue(self.hass, self.config_entry, still_on=True)
        return status

    def _schedule_ready_refresh(self, retry_in: float = 0) -> None:
        """Refresh once the fire is ready, to check an Off or send held commands.

        An Off that wasn't sent doesn't wait for that, only ``retry_in``.
        """
        self.async_shutdown_timers()

        @callback
        def _ready(_: datetime) -> None:
            self._ready_unsub = None
            self.hass.async_create_task(self.async_refresh())

        wait = retry_in if self._off_unsent else self._ready_in
        self._ready_unsub = async_call_later(self.hass, wait + 2, _ready)

    @callback
    def async_shutdown_timers(self) -> None:
        """Cancel the ready refresh."""
        if self._ready_unsub:
            self._ready_unsub()
            self._ready_unsub = None


class EsceaCoordinator(EsceaBaseCoordinator):
    """Reads the fire over UDP every 30 s and its web page every few minutes.

    UDP is the source of truth for live state. The web page (timers, clock,
    diagnostics) is best effort: if it fails, UDP control carries on and the
    web entities go unavailable.

    Commands sent while the fire is lighting (the first 66 s after it's
    turned on) are held and sent once it's ready, but only temperature and
    mode, only while the fire is still on, and never POWER_ON. Any power
    change, from here or the remote, drops them.
    """

    generation = GEN2
    min_temp = MIN_TEMPERATURE
    max_temp = MAX_TEMPERATURE
    temp_step = 1.0
    supports_modes = True
    off_check_after = POWER_CHANGE_BUSY_SECONDS

    def __init__(
        self,
        hass: HomeAssistant,
        entry: EsceaConfigEntry,
        fireplace: EsceaFireplace,
        web: EsceaWebClient,
    ) -> None:
        super().__init__(hass, entry)
        self.fireplace = fireplace
        self.web = web
        self._failures = 0
        self._home_page: HomePage | None = None
        self._diagnostics: Diagnostics | None = None
        self._web_last_ok: datetime | None = None
        self._web_next: datetime = dt_util.utcnow()
        self._web_failures = 0
        self._web_auth_failed = False
        self._pending: dict[str, Any] = {}
        self._pending_power: bool | None = None
        self._web_running = False
        self._identity_next = dt_util.utcnow()

    @classmethod
    async def async_create(
        cls, hass: HomeAssistant, entry: EsceaConfigEntry
    ) -> EsceaCoordinator:
        """Build the coordinator with the shared transport."""
        transport = await async_get_transport(hass)
        fireplace = EsceaFireplace(
            entry.data[CONF_HOST], transport, serial=entry.data[CONF_SERIAL]
        )
        web = EsceaWebClient(
            async_get_clientsession(hass),
            entry.data[CONF_HOST],
            username=entry.data.get(CONF_USERNAME),
            password=entry.data.get(CONF_PASSWORD),
        )
        return cls(hass, entry, fireplace, web)

    @property
    def _ready_in(self) -> float:
        # Not only the busy window, which an Off doesn't start if the last poll
        # read off: the fire may have been lit since, and be ignoring the Off.
        return max(super()._ready_in, self.fireplace.busy_remaining)

    def _restore(self, saved: dict[str, Any]) -> None:
        super()._restore(saved)
        self.fireplace.busy_remaining = max(0, _seconds_left(saved.get("busy_until")))

    def _to_save(self) -> dict[str, Any]:
        busy = timedelta(seconds=self.fireplace.busy_remaining)
        return {
            **super()._to_save(),
            "busy_until": (dt_util.utcnow() + busy).isoformat(),
        }

    @property
    def _host(self) -> str:
        return self.fireplace.host

    @property
    def web_enabled(self) -> bool:
        """Return True if the web page should be read."""
        return bool(self.config_entry.options.get(CONF_WEB_ENABLED, True))

    @property
    def web_interval(self) -> timedelta:
        """Return how often the web page is read."""
        return timedelta(
            minutes=self.config_entry.options.get(
                CONF_WEB_INTERVAL, DEFAULT_WEB_INTERVAL_MINUTES
            )
        )

    @property
    def has_web_login(self) -> bool:
        """Return True if the web page login is set."""
        return self.web.has_credentials

    @property
    def can_write_web(self) -> bool:
        """Return True if timers can be changed."""
        return self.web_enabled and self.web.has_credentials

    async def _async_update_data(self) -> EsceaData:
        try:
            await self._async_check_identity()
            status = await self.fireplace.async_get_status()
        except EsceaError as err:
            self._failures += 1
            if self._failures >= REDISCOVER_AFTER_FAILURES:
                await self._async_rediscover()
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="unreachable",
                translation_placeholders={"host": self.fireplace.host},
            ) from err
        self._failures = 0
        if self._wrong_fire:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="wrong_fireplace",
                translation_placeholders={"host": self.fireplace.host},
            )

        if self._off_check_due(status):
            self._pending.clear()
            status = await self._async_verify_off(status)

        prev = self.data.status if self.data else None
        if prev is not None and prev.is_on != status.is_on:
            if self._pending_power is None or self._pending_power != status.is_on:
                # Someone else (remote, app, timer) changed the power: drop
                # anything held for the old state.
                self._pending.clear()
            self._pending_power = None
        if not status.is_on:
            self._pending.clear()
            async_still_on_issue(self.hass, self.config_entry, still_on=False)

        if self._pending and self.fireplace.busy_remaining == 0:
            await self._async_send_pending()
            status = self.fireplace.last_status or status

        if not self.web_enabled:
            self._check_clock(None)  # its issue would stay: nothing reads the clock
        elif dt_util.utcnow() >= self._web_next:
            if self.data is None:
                # First refresh: read it now so the web entities start filled.
                await self._async_update_web()
            elif not self._web_running:
                # Afterwards, read it in the background. The page can take
                # 10 s or more to answer, and a command's refresh shouldn't
                # wait for it.
                self._web_running = True
                self.config_entry.async_create_background_task(
                    self.hass,
                    self._async_update_web_and_publish(),
                    f"{DOMAIN} {self.serial} web page",
                )

        web_fresh = self._web_is_fresh()
        return EsceaData(
            status=status,
            busy_remaining=self.fireplace.busy_remaining,
            home_page=self._home_page,
            diagnostics=self._diagnostics,
            web_fresh=web_fresh,
            pending=dict(self._pending),
        )

    async def _async_check_identity(self, *, now: bool = False) -> None:
        """Check every few minutes that the fire at this address is ours.

        Status replies carry no serial number, so if DHCP swaps two fires'
        addresses, each entry would silently control the other fire. ``now``
        checks straight away, before a command that can light the fire.
        """
        if not now and not self._wrong_fire and dt_util.utcnow() < self._identity_next:
            return
        frame = await self.fireplace.transport.request(
            self.fireplace.host, Command.SEARCH_FOR_FIRES
        )
        if decode_identity(frame).serial == self.serial:
            self._wrong_fire = False
            self._identity_next = dt_util.utcnow() + IDENTITY_INTERVAL
            return
        if not self._wrong_fire:
            LOGGER.warning(
                "Another fire answers at %s; looking for Escea %s",
                self.fireplace.host,
                self.serial,
            )
        self._wrong_fire = True
        await self._async_rediscover()

    async def _async_rediscover(self) -> None:
        """Look for the fire by serial number in case its address changed."""
        try:
            found = await async_find(
                self.fireplace.transport,
                self.serial,
                await async_broadcast_addresses(self.hass),
            )
        except EsceaError as err:
            LOGGER.debug("Rediscovery failed: %s", err)
            return
        if found is None or found.host == self.fireplace.host:
            return
        LOGGER.info(
            "Escea %s moved from %s to %s", self.serial, self.fireplace.host, found.host
        )
        self.async_set_host(found.host)

    @callback
    def async_set_host(self, host: str) -> None:
        """Point at a new IP address and save it."""
        self.fireplace.host = host
        self.web.host = host
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, CONF_HOST: host}
        )
        # The entry isn't reloaded, so the device's link to the web page
        # would keep the old address.
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            registry.async_update_device(device.id, configuration_url=f"http://{host}/")

    def _web_is_fresh(self) -> bool:
        return (
            self._web_last_ok is not None
            and dt_util.utcnow() - self._web_last_ok < WEB_STALE_AFTER
        )

    async def _async_update_web_and_publish(self) -> None:
        """Read the web page, then update the entities with what was read."""
        try:
            await self._async_update_web()
        finally:
            self._web_running = False
        if self.data is not None:
            self._async_publish(
                replace(
                    self.data,
                    home_page=self._home_page,
                    diagnostics=self._diagnostics,
                    web_fresh=self._web_is_fresh(),
                )
            )

    @callback
    def _async_publish(self, data: EsceaData) -> None:
        """Show new data without hiding a failed status poll."""
        if self.last_update_success:
            self.async_set_updated_data(data)
        else:
            self.data = data
            self.async_update_listeners()

    async def async_refresh_web(self) -> None:
        """Read the web page now (the button), unless a read is already running.

        A press also clears any backoff: someone asking is a good sign the
        page is back.
        """
        if self._web_running:
            return
        self._web_running = True
        await self._async_update_web_and_publish()

    async def _async_update_web(self) -> None:
        """Read the web page, backing off hard if it struggles."""
        ok = True
        try:
            self._home_page = await self.web.async_get_home_page()
            self._check_clock(self._home_page.clock)
            if self.web.has_credentials and not self._web_auth_failed:
                try:
                    self._diagnostics = await self.web.async_get_diagnostics()
                except EsceaAuthError:
                    self._web_auth_failed = True
                    self._diagnostics = None
                    self.config_entry.async_start_reauth(self.hass)
        except EsceaError as err:
            LOGGER.debug("Web page read failed: %s", err)
            ok = False
        now = dt_util.utcnow()
        if ok:
            self._web_failures = 0
            self._web_last_ok = now
            self._web_next = now + self.web_interval
        else:
            self._web_failures += 1
            backoff = min(self.web_interval * 2**self._web_failures, WEB_MAX_BACKOFF)
            self._web_next = now + backoff

    @callback
    def _check_clock(self, clock: time | None) -> None:
        """Raise a Repairs issue if the fire's clock is out by minutes."""
        issue_id = f"clock_drift_{self.serial}"
        drift = clock_drift_minutes(clock, dt_util.now())
        if drift is not None and abs(drift) >= CLOCK_DRIFT_MINUTES:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="clock_drift",
                translation_placeholders={
                    "name": self.config_entry.title,
                    "minutes": str(abs(drift)),
                    "direction": "ahead" if drift > 0 else "behind",
                },
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    # Commands ---------------------------------------------------------------

    async def _async_command[T](self, action: Callable[[], Awaitable[T]]) -> T:
        self._check_right_fire()
        try:
            return await action()
        except EsceaBusyError:
            raise
        except EsceaStateError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_state",
                translation_placeholders={"error": str(err)},
            ) from err
        except EsceaConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="unreachable",
                translation_placeholders={"host": self.fireplace.host},
            ) from err
        except EsceaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def _async_confirm_identity(self) -> None:
        """Check it's our fire right now, before a command that can light it."""
        off_generation = self.fireplace.off_generation
        await self._async_command(lambda: self._async_check_identity(now=True))
        self._check_right_fire()
        if self.fireplace.off_generation != off_generation:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="turned_off_meanwhile"
            )

    async def _async_light(self, action: Callable[[], Awaitable[None]]) -> None:
        """Send a command that can light the fire."""
        self._check_unlocked()
        if not self.fireplace.busy_remaining:  # busy: refused or held, not sent
            await self._async_confirm_identity()
        await self._async_command(action)

    async def async_turn_on(self, *, toggle: bool = False) -> None:
        """Light the fire. A toggle is no different: it's either on or off."""
        off_generation = self.fireplace.off_generation
        try:
            await self._async_light(self.fireplace.async_turn_on)
        except EsceaBusyError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="busy",
                translation_placeholders={"seconds": f"{err.remaining:.0f}"},
            ) from err
        self._pending_power = True
        if self.fireplace.off_generation == off_generation:
            self._stop_watching_off()
        if self.fireplace.busy_remaining:
            self._schedule_ready_refresh()
        await self.async_refresh()

    async def _async_send_off(self) -> None:
        self._pending.clear()
        await self._async_command(self.fireplace.async_turn_off)
        self._set_ready_in(self.off_check_after)
        self._pending_power = False

    async def _async_read_status(self) -> Status:
        return await self.fireplace.async_get_status()

    async def async_set_temperature(self, temperature: float) -> None:
        """Set the target temperature, holding it if the fire is lighting."""
        try:
            await self._async_command(
                lambda: self.fireplace.async_set_temperature(temperature)
            )
        except EsceaBusyError:
            self._hold("temperature", round_half_up(temperature))
            return
        await self.async_refresh()

    async def async_set_mode(self, mode: FireMode) -> None:
        """Set normal, boost or flame effect, holding it if the fire is lighting.

        Refused while the fire is off, because the fire would light.
        """
        command = self._async_command if mode is FireMode.NORMAL else self._async_light
        status = self.data.status if self.data else None
        if status is not None and not status.is_on and mode is not FireMode.NORMAL:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="mode_while_off"
            )
        try:
            await command(lambda: self.fireplace.async_set_mode(mode))
        except EsceaBusyError:
            self._hold("mode", mode)
            return
        await self.async_refresh()

    def _hold(self, key: str, value: Any) -> None:
        LOGGER.debug("Fire is busy; holding %s=%s until it's ready", key, value)
        self._pending[key] = value
        self._schedule_ready_refresh()
        if self.data:
            self._async_publish(replace(self.data, pending=dict(self._pending)))

    async def _async_send_pending(self) -> None:
        pending, self._pending = self._pending, {}
        off_generation = self.fireplace.off_generation
        try:
            if "temperature" in pending:
                await self.fireplace.async_set_temperature(pending["temperature"])
            # An Off since these were taken drops the mode: boost or flame
            # effect could light the fire. So does another fire answering.
            if "mode" in pending:
                await self._async_check_identity(now=True)
                if (
                    not self._wrong_fire
                    and self.fireplace.off_generation == off_generation
                ):
                    await self.fireplace.async_set_mode(pending["mode"])
            await self.fireplace.async_get_status()
        except EsceaError as err:
            LOGGER.warning("Couldn't send the held commands: %s", err)

    async def async_set_timer(self, timer: Timer) -> None:
        """Change one of the fire's timers through its web page."""
        if not self.can_write_web or self._home_page is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="web_unavailable"
            )
        if timer.enabled or timer.on_time is not None:
            self._check_unlocked()
        # Taken before any await, so an Off during the reads below counts.
        off_generation = self.fireplace.off_generation

        def check_not_turned_off() -> None:
            if self.fireplace.off_generation != off_generation:
                raise EsceaStateError(
                    "the fire was turned off while the timer was saving, so the"
                    " timer was not saved; try again"
                )

        await self._async_confirm_identity()
        status = await self._async_command(self.fireplace.async_get_status)
        # The form carries the power switch. If the fire still reads on while
        # an Off is being checked, the form would light it again.
        if self._verify_off and status.is_on:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="off_unconfirmed"
            )

        async def read_power() -> bool:
            return (await self.fireplace.async_get_status()).is_on

        # The library reads both timers fresh, checks the power again before
        # each POST, and calls the guard as the form is sent, because the
        # form also switches the fire.
        try:
            self._home_page = await self.web.async_set_timer(
                timer,
                fire_is_on=status.is_on,
                read_power=read_power,
                guard=check_not_turned_off,
            )
        except EsceaAuthError as err:
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="web_login_failed"
            ) from err
        except EsceaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="timer_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            if self.fireplace.off_generation != off_generation:
                await self._async_reassert_off()
        self._web_last_ok = dt_util.utcnow()
        if self.data:
            self._async_publish(
                replace(self.data, home_page=self._home_page, web_fresh=True)
            )

    async def _async_reassert_off(self) -> None:
        """Off was asked for while a timer form, which carries the power
        switch, was on its way. If the form lit the fire again, send Off."""
        try:
            if not (await self.fireplace.async_get_status()).is_on:
                return
            LOGGER.warning(
                "%s was turned off while a timer was saving and is on again;"
                " sending Off again",
                self.config_entry.title,
            )
            await self.fireplace.async_turn_off()
        except EsceaError as err:
            LOGGER.warning("Couldn't check the fire after the timer save: %s", err)
        self._watch_off()
        self._schedule_ready_refresh()


class EsceaG3Coordinator(EsceaBaseCoordinator):
    """Reads a Generation 3 (Wi-Fi) fire through Escea's NCAPI every 30 s.

    No lighting window or held commands: the fire accepts requests in any
    state and reports what it's doing itself.
    """

    generation = GEN3
    min_temp = NCAPI_MIN_TEMPERATURE
    max_temp = NCAPI_MAX_TEMPERATURE
    temp_step = 0.5
    web_enabled = False
    can_write_web = False
    has_web_login = False
    # The fire reports what it's doing, so the next poll can judge the Off.
    off_check_after = UPDATE_INTERVAL.total_seconds()

    def __init__(self, hass: HomeAssistant, entry: EsceaConfigEntry) -> None:
        super().__init__(hass, entry)
        self.client = EsceaNcapiClient(
            async_get_clientsession(hass), entry.data[CONF_HOST]
        )

    @property
    def _host(self) -> str:
        return self.client.host

    @property
    def supports_modes(self) -> bool:
        """Fan boost and flame effect are on gas fires only."""
        return self.data is None or self.data.status.is_gas  # type: ignore[union-attr]

    async def _async_update_data(self) -> EsceaData:
        try:
            status = await self.client.async_get_status()
        except EsceaError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="unreachable",
                translation_placeholders={"host": self.client.host},
            ) from err
        if not self._is_ours(status):
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="wrong_fireplace",
                translation_placeholders={"host": self.client.host},
            )
        if self._off_check_due(status) or (self._verify_off and status.is_off):
            status = await self._async_verify_off(status)
        if status.is_off:
            async_still_on_issue(self.hass, self.config_entry, still_on=False)
        return EsceaData(status=status, busy_remaining=0.0)

    def _is_ours(self, status: NcapiStatus) -> bool:
        """Check the serial number, in case DHCP gave the address to another fire.

        A reply without one says nothing new, so the last answer stands.
        """
        if not status.serial:
            return not self._wrong_fire
        wrong = g3_serial(status.serial) != self.serial
        if wrong and not self._wrong_fire:
            LOGGER.warning(
                "Another fire answers at %s, not Escea %s",
                self.client.host,
                self.serial,
            )
        self._wrong_fire = wrong
        return not wrong

    async def _async_command[T](self, action: Awaitable[T]) -> T:
        try:
            return await action
        except EsceaStateError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="turned_off_meanwhile"
            ) from err
        except EsceaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="ncapi_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def _async_set(self, **kwargs: Any) -> None:
        self._check_right_fire()
        await self._async_command(self.client.async_set(**kwargs))

    async def _async_read_before_lighting(self) -> NcapiStatus:
        """Read the fire now, not the last poll, before a command that can light it.

        It must say it's our fire, and an Off sent during the read stops the
        command.
        """
        self._check_unlocked()
        off_generation = self.client.off_generation
        status = await self._async_command(self.client.async_get_status())
        self._is_ours(status)
        self._check_right_fire()
        if not status.serial:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="no_serial",
                translation_placeholders={"host": self.client.host},
            )
        if self.client.off_generation != off_generation:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="turned_off_meanwhile"
            )
        return status

    async def async_turn_on(self, *, toggle: bool = False) -> None:
        """Light the fire. A toggle turns it off instead, unless it says it's off."""
        off_generation = self.client.off_generation
        status = await self._async_read_before_lighting()
        if toggle and status.state not in (FireState.OFF, FireState.COOL_DOWN):
            await self.async_turn_off()
            return
        await self._async_set(on=True)
        if self.client.off_generation == off_generation:
            self._stop_watching_off()
        await self.async_refresh()

    async def _async_send_off(self) -> None:
        await self._async_set(on=False)
        self._set_ready_in(self.off_check_after)

    async def _async_read_status(self) -> NcapiStatus:
        return await self.client.async_get_status()

    async def async_set_temperature(self, temperature: float) -> None:
        """Set the target temperature."""
        await self._async_set(target_temperature=temperature)
        await self.async_refresh()

    async def async_set_mode(self, mode: FireMode) -> None:
        """Set normal, boost or flame effect. Refused while off."""
        if mode is not FireMode.NORMAL:
            # Boost or flame effect would light a fire that's off.
            status = await self._async_read_before_lighting()
            if not status.is_on:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="mode_while_off"
                )
        if mode is FireMode.BOOST:
            await self._async_set(fan_boost=True)
        elif mode is FireMode.FLAME_EFFECT:
            await self._async_set(flame_effect=True)
        else:
            await self._async_set(fan_boost=False, flame_effect=False)
        await self.async_refresh()

    async def async_set_timer(self, timer: Timer) -> None:
        """Generation 3 fires have no timers through the API."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="web_unavailable"
        )


@callback
def async_still_on_issue(
    hass: HomeAssistant,
    entry: EsceaConfigEntry,
    *,
    still_on: bool,
    reason: str = "still_on",
) -> None:
    """Raise or clear the Repairs issue for a fire that's on after an Off."""
    issue_id = f"still_on_{entry.data[CONF_SERIAL]}"
    if not still_on:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key=reason,
        translation_placeholders={"name": entry.title},
    )


@callback
def async_clear_issues(hass: HomeAssistant, entry: EsceaConfigEntry) -> None:
    """Clear this fire's Repairs issues."""
    async_still_on_issue(hass, entry, still_on=False)
    ir.async_delete_issue(hass, DOMAIN, f"clock_drift_{entry.data[CONF_SERIAL]}")


def _seconds_left(saved: str | None) -> float:
    """Return the seconds until a saved time, negative if it has passed.

    Capped in case the clock was wrong before or is now.
    """
    until = dt_util.parse_datetime(saved or "") or dt_util.utcnow()
    return min((until - dt_util.utcnow()).total_seconds(), POWER_CHANGE_BUSY_SECONDS)


def clock_drift_minutes(clock: time | None, now: datetime) -> int | None:
    """Return how many minutes the fire's clock is ahead (+) or behind (-).

    The page shows hours and minutes only, so anything under a minute is
    noise. Handles midnight wrap.
    """
    if clock is None:
        return None
    fire = clock.hour * 60 + clock.minute
    real = now.hour * 60 + now.minute
    diff = (fire - real) % 1440
    return diff - 1440 if diff > 720 else diff


__all__ = [
    "CONF_GENERATION",
    "EsceaAnyCoordinator",
    "EsceaConfigEntry",
    "EsceaCoordinator",
    "EsceaData",
    "EsceaG3Coordinator",
    "async_clear_issues",
    "async_get_store",
    "async_still_on_issue",
    "clock_drift_minutes",
    "g3_serial",
]
