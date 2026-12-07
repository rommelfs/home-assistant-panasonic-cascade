"""WP electricity totals from the same reset-aware statistics as the bar charts."""
from datetime import timedelta
from functools import partial
import logging
import math

from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import DATA_INSTANCE, get_instance
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.util import dt as dt_util
from homeassistant.exceptions import HomeAssistantError
from sqlalchemy.exc import SQLAlchemyError

from .const import DOMAIN
from .model import model_key

LOGGER = logging.getLogger(__name__)
COUNTERS = {'heatModeEnergyConsumptionTotalMsb', 'coolModeHeatRecoveryModeEnergyConsumptionTotalMsb',
            'tankModeEnergyConsumptionMsb'}
LABELS = {'hour':'Stunde','day':'Heute','week':'Woche','month':'Monat','year':'Jahr'}
MAX_COUNTER_POWER_KW = 100.0  # Generous per-unit bound; never accept register sentinels.


def selected_counters(options):
    """Use the configured heat/cool scope and independent DHW opt-in."""
    mode = options.get('display_mode', 'both')
    selected = set()
    if mode in ('heat', 'both'):
        selected.add('heatModeEnergyConsumptionTotalMsb')
    if mode in ('cool', 'both'):
        selected.add('coolModeHeatRecoveryModeEnergyConsumptionTotalMsb')
    if options.get('use_dhw', True):
        selected.add('tankModeEnergyConsumptionMsb')
    return selected


def period_start(now, period):
    if period == 'hour': return now.replace(minute=0, second=0, microsecond=0)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == 'day': return day
    if period == 'week': return day - timedelta(days=day.weekday())
    if period == 'month': return day.replace(day=1)
    return day.replace(month=1, day=1)


def sum_changes(data, sources, *, interval_seconds=86400):
    """Missing sources are missing, never zero or an extrapolated full-day value."""
    if not sources or any(not data.get(source) for source in sources):
        return None
    total = 0.0
    for source in sources:
        for row in data[source]:
            if not isinstance(row, dict):
                return None
            raw = row.get('change')
            if type(raw) not in (int, float) or not math.isfinite(raw) or raw < 0:
                return None
            duration = interval_seconds
            if row.get('start') is not None and row.get('end') is not None:
                start, end = row['start'], row['end']
                if (type(start) not in (int, float) or type(end) not in (int, float)
                        or not math.isfinite(start) or not math.isfinite(end)):
                    return None
                duration = end - start
            # Native rows are seconds since epoch. A real day may be 23/25 h.
            # Missing timestamps use the requested interval, never an unlimited bound.
            if (not math.isfinite(duration) or not 0 < duration <= 26 * 3600
                    or raw > MAX_COUNTER_POWER_KW * duration / 3600):
                return None
            total += raw
    return total


class ConsumptionSensor(SensorEntity):
    _attr_should_poll = True
    _attr_has_entity_name = False
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = 'kWh'
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator, period):
        self.c, self.period = coordinator, period
        self._attr_unique_id = coordinator.entry.unique_id + '|consumption:' + period
        self._attr_name = 'WP · Stromverbrauch · ' + LABELS[period]
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN,coordinator.entry.unique_id+'|consumption')},
            name='WP · Stromverbrauch', manufacturer='Panasonic', model='Controller counter statistics')
        self._attr_native_value = None
        self._attr_extra_state_attributes = {}

    async def async_added_to_hass(self):
        await self.async_update()

    async def async_update(self):
        self._attr_native_value = None
        now = dt_util.now()
        start = dt_util.as_utc(period_start(now, self.period))
        registry = er.async_get(self.hass)
        sources = []
        options = getattr(self.c.entry, 'options', {})
        selected = selected_counters(options)
        for ident, row in self.c.data.items():
            if model_key(row) not in selected: continue
            entity_id = registry.async_get_entity_id('sensor', DOMAIN, self.c.entry.unique_id+'|'+ident+'|curVal')
            if entity_id: sources.append(entity_id)
        self._attr_extra_state_attributes = {'method':'Sum of reset-aware controller electricity counter statistics',
            'period_start':start.isoformat(), 'source_entities':sources, 'source_attribution_independent':True,
            'energy_scope':options.get('display_mode', 'both'), 'dhw_included':bool(options.get('use_dhw', True)),
            'external_heaters_included':False, 'plausibility_max_power_kw_per_counter':MAX_COUNTER_POWER_KW,
            'note':'Completed Recorder statistics intervals; controller counters are not a calibrated external meter.'}
        if not sources or DATA_INSTANCE not in self.hass.data: return
        recorder = get_instance(self.hass)
        ready = getattr(recorder,'async_db_ready',None)
        if ready is not None and (not ready.done() or ready.cancelled() or not ready.result()): return
        if recorder.entity_filter is not None and any(not recorder.entity_filter(e) for e in sources): return
        try:
            data = await recorder.async_add_executor_job(partial(statistics_during_period,
                self.hass,start,dt_util.as_utc(now),set(sources),'5minute' if self.period == 'hour' else 'day',{'energy':'kWh'},{'change'}))
        except (HomeAssistantError, SQLAlchemyError, OSError) as err:
            LOGGER.debug('Could not read WP consumption statistics: %s',err)
            return
        if dt_util.as_utc(period_start(dt_util.now(), self.period)) != start: return
        self._attr_native_value = sum_changes(data,sources,interval_seconds=300 if self.period == 'hour' else 86400)
        self._attr_extra_state_attributes['statistics_valid'] = self._attr_native_value is not None
        self._attr_extra_state_attributes['statistics_as_of'] = max(
            (r['end'] for rows in data.values() for r in rows if 'end' in r),default=None)

    @property
    def available(self):
        return self._attr_native_value is not None
