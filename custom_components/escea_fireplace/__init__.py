"""The Escea Fireplace integration."""

from __future__ import annotations

from aioescea import EsceaPortInUseError

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir

from .auto_off import async_setup_auto_off
from .const import CONF_GENERATION, DOMAIN, GEN2, GEN3, PLATFORMS
from .coordinator import (
    EsceaConfigEntry,
    EsceaCoordinator,
    EsceaG3Coordinator,
    async_clear_issues,
    async_get_store,
)
from .transport import async_close_transport_if_unused

#: Other integrations that also bind UDP 3300 and so can't run alongside.
CONFLICTING_DOMAINS = ("escea",)


async def async_setup_entry(hass: HomeAssistant, entry: EsceaConfigEntry) -> bool:
    """Set up an Escea fireplace from a config entry."""
    if entry.data.get(CONF_GENERATION, GEN2) == GEN3:
        g3 = EsceaG3Coordinator(hass, entry)
        await g3.async_load()
        entry.async_on_unload(g3.async_shutdown_timers)
        await g3.async_config_entry_first_refresh()
        entry.runtime_data = g3
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        async_setup_auto_off(hass, entry)
        return True

    _check_conflicts(hass)
    try:
        coordinator = await EsceaCoordinator.async_create(hass, entry)
    except EsceaPortInUseError as err:
        ir.async_create_issue(
            hass,
            DOMAIN,
            "port_in_use",
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="port_in_use",
        )
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="port_in_use"
        ) from err
    ir.async_delete_issue(hass, DOMAIN, "port_in_use")

    await coordinator.async_load()
    entry.async_on_unload(coordinator.async_shutdown_timers)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        # Don't keep UDP 3300 while waiting to retry: other tools need it.
        await async_close_transport_if_unused(hass, ignore=entry.entry_id)
        raise
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_setup_auto_off(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EsceaConfigEntry) -> bool:
    """Unload a config entry, closing the UDP socket if nothing else uses it."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_save()
        await async_close_transport_if_unused(hass)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: EsceaConfigEntry) -> None:
    """Delete the fire's saved state and Repairs issues."""
    async_clear_issues(hass, entry)
    if not any(
        other.data.get(CONF_GENERATION, GEN2) == GEN2
        for other in hass.config_entries.async_entries(DOMAIN)
    ):  # no Ethernet fire left to need UDP 3300
        ir.async_delete_issue(hass, DOMAIN, "port_in_use")
        for domain in CONFLICTING_DOMAINS:
            ir.async_delete_issue(hass, DOMAIN, f"conflict_{domain}")
    await async_get_store(hass, entry).async_remove()


def _check_conflicts(hass: HomeAssistant) -> None:
    """Warn if another Escea integration is also using UDP 3300."""
    for domain in CONFLICTING_DOMAINS:
        issue_id = f"conflict_{domain}"
        if (
            hass.config_entries.async_entries(domain)
            or domain in hass.config.components
        ):
            ir.async_create_issue(
                hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="conflict",
                translation_placeholders={"domain": domain},
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
