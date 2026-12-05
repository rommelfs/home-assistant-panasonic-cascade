"""Coordinated polling and explicit control operations."""
import asyncio
import logging
from datetime import timedelta

from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ApiError, AuthError
from .model import zone1_value, visible_data, is_buffer_offset, validate_buffer_offset, control_kind, is_heating_curve, validate_heating_curve, is_quiet_mode

from .zinc import reference, value

LOGGER = logging.getLogger(__name__)


class CascadeCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, client):
        super().__init__(hass, LOGGER, name="Panasonic Cascade", config_entry=entry,
                         update_interval=timedelta(seconds=entry.options.get("scan_interval", 30)))
        self.client = client
        self.entry = entry
        self._write_lock = asyncio.Lock()

    async def _async_update_data(self):
        try:
            self.all_data = await self.client.snapshot(self.entry.data["site_id"])
            return visible_data(self.all_data, self.entry.options.get("use_dhw", True))
        except AuthError as err:
            raise ConfigEntryAuthFailed("FIN session must be renewed") from err
        except ApiError as err:
            raise UpdateFailed(str(err)) from err

    async def write(self, ident, new_value):
        async with self._write_lock:
            await self._write(ident, new_value)

    async def write_zone1(self, ident, enabled):
        async with self._write_lock:
            await self._write(ident, enabled, zone1=True)

    async def _write(self, ident, new_value, zone1=False):
        if not self.entry.options.get("enable_controls", False):
            raise HomeAssistantError("Controls must be enabled in integration options")
        if not self.last_update_success or ident not in self.data:
            raise HomeAssistantError("Controller data is unavailable")
        try:
            row = self.data[ident]
            if zone1 or control_kind(row) is None:
                raise ValueError("This control has not been verified on hardware and is unavailable")
            curve = is_heating_curve(row)
            if curve:
                group = reference(row.get("equipRef"))
                curve_ids = [i for i, point in self.data.items()
                             if is_heating_curve(point) and reference(point.get("equipRef")) == group]
                fresh = {i: await self.client.read_point(i, self.entry.data["site_id"]) for i in curve_ids}
                row = validate_heating_curve(fresh, ident, new_value)
            if is_buffer_offset(row):
                if getattr(getattr(self, "buffer_charge", None), "lease", None):
                    raise ValueError("Stop PV buffer charging and resolve pending restoration before changing the offset")
                row = await self.client.read_point(ident, self.entry.data["site_id"])
                validate_buffer_offset(row)
            if zone1:
                row = await self.client.read_point(ident, self.entry.data["site_id"])
                new_value = zone1_value(row, new_value)
            quiet = is_quiet_mode(row)
            if quiet:
                row = await self.client.read_point(ident, self.entry.data["site_id"])
                await self.client.set_quiet_mode(row, new_value)
                # Confirm the persistent manual slot, not a possibly delayed unit.
                confirmed = False
                for attempt in range(3):
                    feedback = await self.client.read_point(ident, self.entry.data["site_id"])
                    manual = feedback.get("write8")
                    if (feedback.get("curStatus") == "ok" and
                            ((new_value == "Zeitplan" and manual is None) or
                             (new_value != "Zeitplan" and manual == new_value))):
                        confirmed = True
                        break
                    if attempt < 2:
                        await asyncio.sleep(0.5)
                if not confirmed:
                    raise ValueError("Quiet-mode write sent but not confirmed; check controller before retrying")
            else:
                await self.client.set_default(row, new_value)
            if curve:
                # Never resend an uncertain write. Only poll its readback.
                confirmed = False
                for attempt in range(3):
                    feedback = await self.client.read_point(ident, self.entry.data["site_id"])
                    if (feedback.get("curStatus") == "ok" and
                            value(feedback.get("writeDef")) == new_value and
                            value(feedback.get("curVal")) == new_value):
                        confirmed = True
                        break
                    if attempt < 2:
                        await asyncio.sleep(0.5)
                if not confirmed:
                    raise ValueError("Heating curve write sent but not confirmed; check controller before retrying")
        except AuthError as err:
            self.entry.async_start_reauth(self.hass)
            raise HomeAssistantError("FIN session must be renewed") from err
        except (ApiError, ValueError) as err:
            raise HomeAssistantError(str(err)) from err
        await self.async_request_refresh()
