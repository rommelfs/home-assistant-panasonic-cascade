"""Opt-in enumerated defaults."""
from homeassistant.components.select import SelectEntity

from .entity import CascadeEntity
from .model import control_kind, enum_options, model_key, state

PARALLEL_UPDATES = 1


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.options.get("enable_controls", False):
        c = entry.runtime_data
        async_add_entities(CascadeSelect(c, i) for i, r in c.data.items() if control_kind(r) == "select")


class CascadeSelect(CascadeEntity, SelectEntity):
    def __init__(self, coordinator, ident):
        super().__init__(coordinator, ident)
        self._attr_unique_id += "|control"
        self._attr_name += " · Manuell / Zeitplan" if model_key(self.row) == "quietModeRequest" else " · Vorgabe"

    @property
    def options(self):
        choices = enum_options(self.row)
        return [*choices, "Zeitplan"] if model_key(self.row) == "quietModeRequest" else choices

    @property
    def current_option(self):
        if model_key(self.row) == "quietModeRequest":
            manual = self.row.get("write8")
            return manual if manual in enum_options(self.row) else "Zeitplan"
        raw = self.row.get("writeDef")
        return raw if raw in self.options else None

    @property
    def extra_state_attributes(self):
        if model_key(self.row) == "quietModeRequest":
            return {"configured_default": self.row.get("writeDef"),
                    "effective_level": state(self.row),
                    "manual_level": self.row.get("write8"),
                    "feedback": "persistent_manual_priority_8"}
        return None

    async def async_select_option(self, option):
        await self.coordinator.write(self.ident, option)
