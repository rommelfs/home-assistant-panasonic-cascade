"""Panasonic Cascade / Smart Edge integration."""
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CascadeClient
from .const import PLATFORMS
from .coordinator import CascadeCoordinator
from .dashboard import async_register_dashboard_service
from .visibility import async_apply_dhw_visibility, async_apply_mode_visibility, async_disable_unverified_controls
from .notifications import AlarmMonitor
from .frontend import async_setup_frontend
from .buffer_charge import async_setup_charge
from .energy_sources import setup_sources


async def async_setup_entry(hass, entry):
    await async_setup_frontend(hass)
    config = {**entry.data, **entry.options}
    client = CascadeClient(async_get_clientsession(hass, verify_ssl=config.get("verify_ssl", True)), config)
    coordinator = CascadeCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    await async_apply_dhw_visibility(hass, entry, coordinator.all_data)
    entry.runtime_data = coordinator
    await async_setup_charge(coordinator)
    await setup_sources(coordinator, entry)
    await async_disable_unverified_controls(hass, entry, coordinator.all_data)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if entry.options.get("display_mode", "both") != "both" or entry.options.get("display_mode"):
        await async_apply_mode_visibility(hass, entry, coordinator.all_data)
    async_register_dashboard_service(hass)
    if entry.options.get("alarm_notify_service"):
        monitor = AlarmMonitor(hass, entry, coordinator)
        coordinator.alarm_monitor = monitor
        await monitor.async_start()
        entry.async_on_unload(monitor.async_stop)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(hass, entry):
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.buffer_charge.async_close()
        if entry.runtime_data.energy_sources:
            await entry.runtime_data.energy_sources.close()
    return unloaded


async def async_reload_entry(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)
