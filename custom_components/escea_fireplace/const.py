"""Constants for the Escea Fireplace integration."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.const import Platform

DOMAIN = "escea_fireplace"
LOGGER = logging.getLogger(__package__)
MANUFACTURER = "Escea"

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.EVENT,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

CONF_SERIAL = "serial"
CONF_GENERATION = "generation"
#: Ethernet fires with the UDP protocol (and a web page for timers).
GEN2 = 2
#: Wi-Fi fires (from 2024) with Escea's NCAPI over HTTP.
GEN3 = 3
CONF_PIN = "pin"
CONF_MAC = "mac"
CONF_WEB_ENABLED = "web_enabled"
CONF_WEB_INTERVAL = "web_interval"
#: Turn the fire off after this many hours of running. 0 is off.
CONF_MAX_RUN_HOURS = "max_run_hours"
MAX_RUN_HOURS = 12
#: Refuse to light the fire from Home Assistant. Off always works.
CONF_LIGHTING_LOCK = "lighting_lock"
#: Fired on the event bus when the maximum run time turns the fire off.
EVENT_AUTO_OFF = f"{DOMAIN}_auto_off"

#: UDP status poll. The fire answers in milliseconds; 30 s keeps the remote
#: and app changes showing up quickly without loading the controller.
UPDATE_INTERVAL = timedelta(seconds=30)

#: An Off not confirmed this long after it could be is no longer checked:
#: someone may have lit the fire since.
OFF_CHECK_LIMIT = timedelta(minutes=10)

#: The web page is fragile (one connection at a time, can stop answering
#: until the fire is power cycled), so it's read every few minutes at most.
DEFAULT_WEB_INTERVAL_MINUTES = 10
MIN_WEB_INTERVAL_MINUTES = 5
MAX_WEB_INTERVAL_MINUTES = 60
#: After this many failed web reads in a row, back off to the maximum.
WEB_MAX_BACKOFF = timedelta(hours=2)
#: Web values older than this are shown as unavailable, not stale.
WEB_STALE_AFTER = timedelta(minutes=45)

#: Failed status polls in a row before searching for the fire by serial
#: number, in case its DHCP address changed.
REDISCOVER_AFTER_FAILURES = 3

#: How often to check that the fire at the saved address is still ours.
IDENTITY_INTERVAL = timedelta(minutes=10)

#: Fire clock drift (minutes) that raises a Repairs issue, since the fire's
#: own timers run on its clock.
CLOCK_DRIFT_MINUTES = 5

DISCOVERY_TIMEOUT = 5.0
NCAPI_PROBE_TIMEOUT = 5.0
DATA_TRANSPORT = f"{DOMAIN}_transport"
