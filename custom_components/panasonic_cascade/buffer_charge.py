"""Opt-in PV buffer charge with a persisted, compare-before-restore lease."""
import asyncio
import math
import time
from datetime import UTC, datetime, timedelta

import voluptuous as vol
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval, async_track_point_in_utc_time
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .api import ApiError, AuthError
from .model import bounds, is_buffer_offset, model_key, validate_buffer_offset
from .zinc import value
from .calculated import watts
from .charge_policy import initial_target, next_target, STAGE_INTERVAL, UP_CONFIRM, DOWN_CONFIRM

DEFAULTS = {
    'pv_charge_enabled': False, 'pv_charge_auto': False, 'pv_charge_confirmed': False,
    'pv_charge_test_without_temperature': False,
    'pv_charge_heat_pump_priority': False, 'pv_charge_battery_reserve_w': 1000,
    'pv_charge_grid_tolerance_w': 100,
    'pv_charge_grid_confirm_s': 60, 'pv_charge_grid_hard_limit_w': 500,
    'pv_charge_export_positive': True, 'pv_charge_discharge_positive': True,
    'pv_charge_start_w': 1500, 'pv_charge_stop_w': 500, 'pv_charge_dwell_s': 120,
    'pv_charge_offset': 5, 'pv_charge_duration_min': 30, 'pv_charge_max_c': 75,
    'pv_charge_max_age_s': 60,
    'pv_charge_min_hold_min': 30, 'pv_charge_stop_delay_s': 120,
    'pv_charge_restart_delay_min': 10,
    'pv_charge_adaptive': False,
}
SOURCE_KEYS = ('export', 'battery', 'pv', 'temperature')


def finite(raw):
    if isinstance(raw, bool):
        raise ValueError('Invalid numeric value')
    result = float(raw)
    if not math.isfinite(result):
        raise ValueError('Invalid numeric value')
    return result


def measurements(hass, options, now, *, unmonitored_test=False, allow_grid_grace=False, shared=None):
    """Normalize explicit signed sources; unknown/stale data never become zero."""
    result = {}
    for key in SOURCE_KEYS:
        if key == 'temperature' and unmonitored_test:
            continue
        entity_id = options.get(f'pv_charge_{key}_sensor')
        state = hass.states.get(entity_id) if entity_id else None
        if state is None:
            raise ValueError(f'Missing {key} measurement')
        reported = getattr(state, 'last_reported', None) or state.last_updated
        raw = state.state
        unit = state.attributes.get('unit_of_measurement')
        stamp = reported.timestamp()
        age = now - stamp
        if age < -5 or age > options['pv_charge_max_age_s']:
            raise ValueError(f'Stale {key} measurement')
        raw = finite(raw)
        if key == 'temperature':
            if unit != '°C' or not 0 <= raw <= 95:
                raise ValueError('Invalid buffer temperature')
        elif unit in ('W', 'kW'):
            raw *= 1000 if unit == 'kW' else 1
        else:
            raise ValueError(f'Unsupported {key} measurement unit')
        result[key] = raw
    result['export'] *= 1 if options['pv_charge_export_positive'] else -1
    result['battery'] *= 1 if options['pv_charge_discharge_positive'] else -1
    if shared is not None:
        # The central manager validates both meters; this is the common connection.
        result['export'] = finite(shared['export'])
        result['battery'] = finite(shared['battery'])
        result['pv'] = finite(shared['pv'])
    if result['pv'] <= 50:
        raise ValueError('No PV production')
    if result['battery'] > 100:
        raise ValueError('Battery is discharging')
    priority = options.get('pv_charge_heat_pump_priority', False)
    tolerance = finite(options.get('pv_charge_grid_tolerance_w', 100)) if priority else 0
    if not 0 <= tolerance <= 100:
        raise ValueError('Invalid grid measurement tolerance')
    hard_limit = finite(options.get('pv_charge_grid_hard_limit_w', 500)) if priority else 0
    confirm = finite(options.get('pv_charge_grid_confirm_s', 60)) if priority else 60
    if not tolerance <= hard_limit <= 500 or not 15 <= confirm <= 120:
        raise ValueError('Invalid grid import confirmation limits')
    limit = hard_limit if priority and allow_grid_grace else tolerance
    if result['export'] < -limit:
        raise ValueError('Grid import exceeds hard limit' if priority and allow_grid_grace else 'Grid import')
    # Export and battery charging are alternative sinks for current PV surplus.
    # Signed subtraction also deducts a small battery discharge rather than
    # incorrectly adding it to the solar budget. Never count more than measured PV.
    if priority:
        reserve = finite(options.get('pv_charge_battery_reserve_w', 1000))
        if not 100 <= reserve <= 15000:
            raise ValueError('Invalid battery charging reserve')
        result['available'] = min(result['pv'], result['export'] - result['battery']) - reserve
    else:
        result['available'] = result['export']
    if shared is not None:
        result['available'] = finite(shared['available'])
        result['reserve_w'] = finite(shared['reserve_w'])
    if not unmonitored_test and result['temperature'] >= min(75, finite(options['pv_charge_max_c'])):
        raise ValueError('Buffer temperature limit reached')
    return result


class BufferCharge:
    pv_manager_api = 1
    def __init__(self, coordinator, store=None, clock=time.time):
        self.c = coordinator
        self.hass, self.entry = coordinator.hass, coordinator.entry
        self.store = store or Store(self.hass, 1, f'{DOMAIN}.buffer_charge.{self.entry.entry_id}', atomic_writes=True)
        self.clock = clock
        self.lease = None
        self.status, self.reason = 'disabled', ''
        self.stable_since = None
        self.last_restore_attempt = -math.inf
        self.last_verify = -math.inf
        self.low_surplus_since = None
        self.grid_import_since = None
        self.stage_candidate, self.stage_since = None, None
        self.controller_at = self.clock()
        self.restart_not_before = 0
        self.unsub, self.tasks = [], set()
        self.deadline_cancel = None
        self.closed = False
        self.tick_pending = False
        # Share the lock with all ordinary Set Default operations.
        self.lock = coordinator._write_lock

    def manager_entry(self):
        entries = getattr(self.hass, 'config_entries', None)
        matches = [e for e in entries.async_entries('pv_buffer_control')
                   if {**e.data, **e.options}.get('heat_pump_entry_id') == self.entry.entry_id] if entries else []
        if len(matches) > 1:
            raise ValueError('Multiple PV-Puffer managers configured')
        return matches[0] if matches else None

    def manager(self):
        entry = self.manager_entry()
        manager = self.hass.data.get('pv_buffer_control', {}).get(entry.entry_id) if entry else None
        if entry and (not manager or not hasattr(manager, 'heat_pump')):
            raise ValueError('PV-Puffer manager unavailable; independent charging inhibited')
        return manager

    @property
    def options(self):
        options = {**DEFAULTS, **self.entry.options}
        entry = self.manager_entry()
        if entry:
            cfg = {**entry.data, **entry.options}
            for source, target in (('heat_pump_start_w', 'pv_charge_start_w'),
                                   ('heat_pump_max_c', 'pv_charge_max_c'),
                                   ('heat_pump_hold_min', 'pv_charge_min_hold_min'),
                                   ('heat_pump_dwell_s', 'pv_charge_dwell_s')):
                if source in cfg:
                    options[target] = cfg[source]
            options['pv_charge_adaptive'] = True
            options['pv_charge_auto'] = True
        return options

    @property
    def signal(self):
        return f'{DOMAIN}_buffer_charge_{self.entry.entry_id}'

    @callback
    def changed(self):
        async_dispatcher_send(self.hass, self.signal)

    async def save(self):
        await self.store.async_save({'lease': self.lease, 'reason': self.reason, 'restart_not_before': self.restart_not_before})

    async def async_initialize(self):
        saved = await self.store.async_load() or {}
        self.lease = saved.get('lease')
        self.reason = saved.get('reason', '')
        self.restart_not_before = saved.get('restart_not_before', 0)
        if self.lease:
            # Never resume or extend a raised offset after restart/reload.
            async with self.lock:
                await self._restore('Home Assistant restarted')
        self.unsub.append(async_track_time_interval(self.hass, self.request_tick, timedelta(seconds=15)))
        sources = [self.options.get(f'pv_charge_{key}_sensor') for key in SOURCE_KEYS]
        self.unsub.append(async_track_state_change_event(self.hass, [s for s in sources if s], self.request_tick))
        self.unsub.append(self.c.async_add_listener(self.controller_updated))
        await self.async_tick()

    @callback
    def controller_updated(self):
        if self.c.last_update_success:
            self.controller_at = self.clock()
        self.request_tick()

    @callback
    def request_tick(self, _event=None):
        if self.closed:
            return
        self.tick_pending = True
        if self.tasks:
            return
        async def run():
            while self.tick_pending and not self.closed:
                self.tick_pending = False
                await self.async_tick()
        task = self.hass.async_create_task(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def configured(self):
        o = self.options
        return o['pv_charge_enabled'] and o['pv_charge_confirmed'] and o.get('enable_controls', False)

    @property
    def unmonitored_test(self):
        return self.options['pv_charge_test_without_temperature'] is True

    @property
    def grid_grace_active(self):
        lease = self.lease or {}
        return bool(lease.get('automatic') and lease.get('phase') == 'charging'
                    and not lease.get('temperature_unmonitored_test')
                    and self.options['pv_charge_auto'] and self.options['pv_charge_heat_pump_priority'])

    def readings(self):
        # A test option may not weaken an existing normal charge's guards.
        testing = self.unmonitored_test and (self.lease is None or self.lease.get('temperature_unmonitored_test') is True)
        options = self.options
        if (self.lease or {}).get('adaptive') or (not self.lease and options['pv_charge_adaptive'] and options['pv_charge_auto']):
            options['pv_charge_max_c'] = min(65, finite(options['pv_charge_max_c']))
        manager = self.manager()
        shared = manager.heat_pump.measurements() if manager else None
        return measurements(self.hass, options, self.clock(), unmonitored_test=testing,
                            allow_grid_grace=self.grid_grace_active, shared=shared)

    def point(self):
        points = [ident for ident, row in (self.c.data or {}).items() if is_buffer_offset(row)]
        if len(points) != 1:
            raise ValueError('Exactly one writable cascade buffer offset is required')
        return points[0]

    async def fresh(self, ident):
        return await self.c.client.read_point(ident, self.entry.data['site_id'])

    async def heating_mode(self):
        points = [ident for ident, row in (self.c.data or {}).items()
                  if row.get('bufferModelId') and model_key(row) == 'bufferMode']
        if len(points) != 1:
            raise ValueError('A verified cascade heating mode is required')
        row = await self.fresh(points[0])
        if row.get('curStatus') != 'ok' or value(row.get('curVal')) != 'Heat':
            raise ValueError('PV buffer charging requires the cascade heating mode')

    def adaptive_budget(self, data):
        power = watts((self.c.data or {}).get('summary:consumedPower'))
        if not self.c.last_update_success or power is None or self.clock() - self.controller_at > self.options['pv_charge_max_age_s']:
            raise ValueError('Adaptive charging requires fresh total WP electrical power')
        # Never count battery/grid draw or more energy than the PV produces.
        reserve = self.options['pv_charge_battery_reserve_w'] if self.options['pv_charge_heat_pump_priority'] else 0
        reserve = data.get('reserve_w', reserve)
        return min(max(0, data['pv'] - reserve), data['available'] + power)

    async def target_feedback(self):
        result = {}
        for key in ('zone1WaterTemperatureSetpoint', 'bufferSetpoint'):
            points = [ident for ident, row in (self.c.data or {}).items()
                      if row.get('bufferModelId') and model_key(row) == key]
            if len(points) != 1:
                raise ValueError('Exactly one cascade ' + key + ' feedback is required')
            row = await self.fresh(points[0])
            raw = row.get('curVal')
            number = value(raw)
            if row.get('curStatus') != 'ok' or getattr(raw, 'unit', None) != '°C' or type(number) not in (int, float) or not math.isfinite(number) or not 20 <= number <= 65:
                raise ValueError('Invalid adaptive ' + key + ' feedback')
            result[key] = number
        return result

    async def write_adaptive(self, row, offset, zone, target):
        # Last source guard before every elevated write, including retargets.
        self.readings()
        await self.c.client.set_pv_buffer_offset(row, offset, zone, min(65, self.options['pv_charge_max_c']))
        for attempt in range(4):
            current = await self.fresh(self.lease['point'])
            validate_buffer_offset(current)
            feedback = await self.target_feedback()
            self.readings()
            if feedback['zone1WaterTemperatureSetpoint'] != zone:
                raise ValueError('Zone target changed while applying PV target')
            if value(current['writeDef']) == offset and value(current['curVal']) == offset and feedback['bufferSetpoint'] == target:
                return current
            if attempt < 3:
                await asyncio.sleep(2)
        raise ValueError('Adaptive buffer target was not confirmed')

    async def adaptive_tick(self, data, *, allow_raise=True):
        lease = self.lease
        feedback = await self.target_feedback()
        zone = feedback['zone1WaterTemperatureSetpoint']
        budget = self.adaptive_budget(data)
        target = lease['target']
        desired = next_target(budget, target, zone, lease['baseline'], min(65, self.options['pv_charge_max_c']))
        if not allow_raise and desired > target:
            desired = target
        now = self.clock()
        if desired != self.stage_candidate:
            self.stage_candidate, self.stage_since = desired, now
        confirm = UP_CONFIRM if desired > target else DOWN_CONFIRM
        change = desired != target and now - self.stage_since >= confirm and now - lease['stage_changed'] >= STAGE_INTERVAL
        chosen = desired if change else target
        offset = chosen - zone
        if not change and offset == lease['applied']:
            if feedback['bufferSetpoint'] != target:
                raise ValueError('Adaptive target changed independently')
            return
        row = await self.fresh(lease['point'])
        validate_buffer_offset(row)
        if value(row['writeDef']) != lease['applied']:
            raise ValueError('Adaptive offset changed independently')
        lease.update(phase='adjusting', pending_offset=offset)
        await self.save()  # Recovery accepts old or pending value after ambiguous writes.
        await self.write_adaptive(row, offset, zone, chosen)
        lease.update(phase='charging', applied=offset, target=chosen, zone=zone)
        lease.pop('pending_offset', None)
        if change:
            lease['stage_changed'] = now
            self.stage_candidate, self.stage_since = None, None
        await self.save()

    async def async_start(self, offset=None, duration=None):
        async with self.lock:
            await self._start(offset, duration)

    async def _start(self, offset=None, duration=None, *, automatic=False):
        if self.closed or not self.configured():
            raise HomeAssistantError('Configure and enable PV charging, measurement signs and temperature/hydraulic verification first')
        if self.lease:
            raise HomeAssistantError('A charge or unresolved restoration already exists; overlapping charges are not allowed')
        o = self.options
        testing = self.unmonitored_test
        try:
            if automatic and self.clock() < self.restart_not_before:
                raise ValueError('Automatic restart cooldown is active')
            if testing and o['pv_charge_auto']:
                raise ValueError('Unmonitored charge tests require automatic start to be off')
            offset = finite(o['pv_charge_offset'] if offset is None else offset)
            duration = finite(o['pv_charge_duration_min'] if duration is None else duration)
            if not 1 <= duration <= 120 or not 1 <= offset <= 10:
                raise ValueError('Charge requires 1–120 minutes and an offset of 1–10 °C')
            self.readings()
            if self.stable_since is None or self.clock() - self.stable_since < o['pv_charge_dwell_s']:
                raise ValueError('Wait for stable available PV surplus above the configured start threshold')
            if self.readings()['available'] < o['pv_charge_start_w']:
                raise ValueError('Insufficient PV surplus after battery reserve to start')
            if not self.c.last_update_success:
                raise ValueError('Controller data is unavailable')
            ident = self.point()
            await self.heating_mode()
            row = await self.fresh(ident)
            validate_buffer_offset(row)
            baseline = value(row['writeDef'])
            adaptive = automatic and o['pv_charge_adaptive'] and not testing
            target, zone = None, None
            if adaptive:
                if not 40 <= finite(o['pv_charge_max_c']) <= 65:
                    raise ValueError('Adaptive charging requires a stop limit of 40–65 °C')
                feedback = await self.target_feedback()
                zone = feedback['zone1WaterTemperatureSetpoint']
                if feedback['bufferSetpoint'] != zone + baseline:
                    raise ValueError('Normal zone/buffer target relationship is not confirmed')
                target = initial_target(self.adaptive_budget(self.readings()), zone, baseline, min(65, o['pv_charge_max_c']))
                offset = target - zone
            if testing:
                # Fixed additional 2 K, never beyond the verified 10 K/live limit.
                # Caller/config values cannot raise or extend this test envelope.
                offset = min(baseline + 2, 10, bounds(row)[1])
                duration = min(duration, 5)
            if (not adaptive and not bounds(row)[0] <= offset <= bounds(row)[1]) or offset <= baseline:
                raise ValueError('Charge offset must exceed the existing default and respect live controller bounds')
            # Recheck source guards after the network read, immediately before writing.
            if not self.configured() or not self.c.last_update_success or self.readings()['available'] < o['pv_charge_start_w']:
                raise ValueError('PV charging conditions changed')
        except (ApiError, AuthError, ValueError, TypeError) as err:
            raise HomeAssistantError(str(err)) from err
        if automatic:
            duration = max(duration, finite(o['pv_charge_min_hold_min']))
        self.low_surplus_since = None
        self.grid_import_since = None
        self.stage_candidate, self.stage_since = None, None
        self.lease = {'automatic': automatic, 'started': self.clock(),
                      'block_seconds': duration * 60,
                      'minimum_until': self.clock() + finite(o['pv_charge_min_hold_min']) * 60 if automatic else self.clock(),
                      'extensions': 0, 'point': ident, 'baseline': baseline, 'applied': offset,
                      'expires': self.clock() + duration * 60, 'phase': 'applying',
                      'temperature_unmonitored_test': testing}
        if adaptive:
            self.lease.update(adaptive=True, target=target, zone=zone, stage_changed=self.clock())
        self.reason = ''
        try:
            # Durable recovery intent is mandatory before the first device write.
            await self.save()
        except Exception as err:
            self.lease = None
            raise HomeAssistantError('Could not persist the original buffer offset; no change sent') from err
        self.status = 'charging'
        self.changed()
        try:
            if adaptive:
                await self.write_adaptive(row, offset, zone, target)
            else:
                await self.c.client.set_default(row, offset)
            current = await self.fresh(ident)
            validate_buffer_offset(current)
            if value(current['writeDef']) != offset:
                raise ValueError('Controller did not confirm the requested effective offset')
            # A read/write can straddle an outage or the requested expiry.
            if self.clock() >= self.lease['expires'] or not self.configured():
                raise ValueError('Charge expired or was disabled during application')
            self.readings()
            self.last_verify = self.clock()
            self.lease['phase'] = 'charging'
            await self.save()
            self._schedule_deadline()
        except Exception as err:
            self.reason = f'Application could not be confirmed: {type(err).__name__}'
            await self._restore(self.reason)
            raise HomeAssistantError('PV charge could not be confirmed; restoration was requested') from err
        finally:
            self.changed()

    def _schedule_deadline(self):
        if self.deadline_cancel:
            self.deadline_cancel()
        self.deadline_cancel = async_track_point_in_utc_time(
            self.hass, self._deadline, datetime.fromtimestamp(self.lease['expires'], UTC))

    async def _deadline(self, _now):
        # The same guarded decision as regular ticks; never blindly stop a
        # healthy automatic charge at a block boundary.
        await self.async_tick()

    async def _extend(self, until=None):
        previous = dict(self.lease)
        self.lease = {**previous, 'expires': until if until is not None else max(self.clock(), previous['expires']) + previous['block_seconds'],
                      'extensions': previous['extensions'] + (until is None)}
        try:
            # Renew recovery intent without another controller write or any
            # intermediate baseline restoration. A failed save ends the charge.
            await self.save()
        except Exception:
            self.lease = previous
            raise
        self._schedule_deadline()


    async def _clear(self, reason):
        if self.deadline_cancel:
            self.deadline_cancel()
            self.deadline_cancel = None
        restart_not_before = self.restart_not_before
        if self.lease and self.lease.get('automatic'):
            restart_not_before = self.clock() + finite(self.options['pv_charge_restart_delay_min']) * 60
        await self.store.async_save({'lease': None, 'reason': reason, 'restart_not_before': restart_not_before})
        self.restart_not_before = restart_not_before
        self.low_surplus_since = None
        self.grid_import_since = None
        self.stage_candidate, self.stage_since = None, None
        self.lease = None
        self.reason, self.status, self.stable_since = reason, 'idle', None
        self.changed()
        return True

    async def _conflict(self, reason):
        self.lease['phase'] = 'conflict'
        self.status, self.reason = 'conflict', reason
        await self.save()
        from homeassistant.components import persistent_notification
        persistent_notification.async_create(self.hass, reason, title='Panasonic PV buffer charge: external change',
                                               notification_id=f'{DOMAIN}_buffer_charge_{self.entry.entry_id}')
        self.changed()
        return False

    async def _restore(self, reason):
        if not self.lease:
            return True
        if self.lease['phase'] == 'conflict':
            self.status = 'conflict'
            return False
        self.status, self.reason = 'restore_pending', reason
        self.lease['phase'] = 'restore_pending'
        try:
            try:
                await self.save()
            except Exception:
                # The original applying/charging intent is already durable. A storage
                # failure must not prevent trying to reduce the controller offset.
                pass
            row = await self.fresh(self.lease['point'])
            validate_buffer_offset(row, require_effective_default=False)
            current = value(row['writeDef'])
            if current == self.lease['baseline']:
                return await self._clear(reason)
            if current not in (self.lease['applied'], self.lease.get('pending_offset', self.lease['applied'])):
                return await self._conflict('The controller offset was changed independently. No restoration was written; check the controller and acknowledge this conflict.')
            await self.c.client.set_default(row, self.lease['baseline'])
            check = await self.fresh(self.lease['point'])
            validate_buffer_offset(check, require_effective_default=False)
            if value(check['writeDef']) != self.lease['baseline']:
                raise ValueError('Restoration not confirmed by effective feedback')
            return await self._clear(reason)
        except Exception as err:
            # Keep the durable lease until a fresh read confirms the original value.
            self.status = 'restore_pending'
            self.reason = f'{reason}; restoration pending: {type(err).__name__}'
            self.changed()
            return False
        finally:
            self.last_restore_attempt = self.clock()

    async def async_stop(self, reason='Stopped by user'):
        async with self.lock:
            return await self._restore(reason)

    async def async_acknowledge(self):
        async with self.lock:
            if not self.lease or self.lease['phase'] != 'conflict':
                raise HomeAssistantError('There is no external-change conflict to acknowledge')
            await self._clear('External change acknowledged; no controller write')

    async def async_tick(self):
        async with self.lock:
            if self.closed:
                return
            if self.lease:
                if self.lease['phase'] != 'charging':
                    if self.clock() - self.last_restore_attempt >= 15:
                        await self._restore(self.reason or 'Pending restoration')
                    return
                reason = None
                try:
                    if not self.configured():
                        reason = 'PV charging disabled'
                    elif self.lease.get('temperature_unmonitored_test') and (not self.unmonitored_test or self.options['pv_charge_auto']):
                        reason = 'Manual unmonitored test permission removed'
                    elif not self.c.last_update_success:
                        reason = 'Controller connection lost'
                    elif self.lease.get('adaptive') and (not self.options['pv_charge_adaptive'] or not self.options['pv_charge_auto']):
                        reason = 'Adaptive charging disabled'
                    else:
                        data = self.readings()  # Hard guards always win, including during a hold.
                        automatic = self.lease.get('automatic') and self.options['pv_charge_auto']
                        grid_pending = self.grid_grace_active and data['export'] < -finite(self.options['pv_charge_grid_tolerance_w'])
                        if grid_pending:
                            if self.grid_import_since is None:
                                self.grid_import_since = self.clock()
                            if self.clock() - self.grid_import_since >= self.options['pv_charge_grid_confirm_s']:
                                reason = 'Sustained grid import confirmed'
                        else:
                            self.grid_import_since = None
                        low = data['available'] < self.options['pv_charge_stop_w']
                        if low:
                            if self.low_surplus_since is None:
                                self.low_surplus_since = self.clock()
                            # A low positive margin may be buffered, but a spent
                            # battery reserve is not a cloud-grace allowance.
                            if (not automatic or data['available'] < 0 or
                                (self.clock() >= self.lease['minimum_until'] and
                                 self.clock() - self.low_surplus_since >= self.options['pv_charge_stop_delay_s'])):
                                reason = 'PV surplus below stop threshold after battery reserve'
                        else:
                            self.low_surplus_since = None
                    if reason is None and self.clock() - self.last_verify >= 15:
                        await self.heating_mode()
                        row = await self.fresh(self.lease['point'])
                        validate_buffer_offset(row)
                        if value(row['writeDef']) != self.lease['applied']:
                            reason = 'Controller offset changed'
                        self.last_verify = self.clock()
                    if reason is None:
                        if self.lease.get('adaptive'):
                            if grid_pending:
                                await self.target_feedback()  # Still enforce the 65 °C ceiling.
                                self.stage_candidate, self.stage_since = None, None
                            else:
                                await self.adaptive_tick(data, allow_raise=not low)
                        remaining = self.lease['expires'] - self.clock()
                        if automatic and not low and not grid_pending and remaining <= min(300, self.lease['block_seconds'] / 2):
                            await self._extend()
                            self.reason = 'Automatic charge extended without interruption'
                        elif remaining <= 0:
                            deadlines = []
                            if low:
                                deadlines.append(self.low_surplus_since + self.options['pv_charge_stop_delay_s'])
                            if grid_pending:
                                deadlines.append(self.grid_import_since + self.options['pv_charge_grid_confirm_s'])
                            grace_until = min(deadlines) if deadlines else self.clock()
                            if automatic and deadlines and self.clock() < grace_until:
                                await self._extend(until=grace_until)
                                self.reason = 'Brief power fluctuation at block boundary; evaluating recovery'
                            else:
                                reason = 'Charge duration expired'
                        elif grid_pending:
                            self.reason = 'Grid import under confirmation; holding charge request'
                        elif low:
                            self.reason = 'Holding charge request through a low surplus margin; reserve still available'
                        else:
                            self.reason = 'Automatic charging; continuously checking conditions' if automatic else ''
                except Exception as err:
                    reason = str(err)
                if reason:
                    await self._restore(reason)
                self.changed()
                return
            if not self.configured():
                self.status, self.reason, self.stable_since = 'disabled', '', None
            else:
                try:
                    if not self.c.last_update_success:
                        raise ValueError('Controller data is unavailable')
                    data = self.readings()
                    if self.clock() < self.restart_not_before and self.options['pv_charge_auto']:
                        self.status, self.reason, self.stable_since = 'waiting', 'Automatic restart cooldown is active', None
                    elif data['available'] < self.options['pv_charge_start_w']:
                        self.status, self.reason, self.stable_since = 'waiting', 'Waiting for PV surplus after battery reserve', None
                    else:
                        if self.stable_since is None:
                            self.stable_since = self.clock()
                        stable = self.clock() - self.stable_since >= self.options['pv_charge_dwell_s']
                        self.status = 'ready' if stable else 'waiting'
                        self.reason = 'Stable PV surplus; ready to start' if stable else 'Waiting for stable PV surplus'
                        if self.options['pv_charge_auto'] and not self.unmonitored_test and self.clock() - self.stable_since >= self.options['pv_charge_dwell_s']:
                            try:
                                await self._start(automatic=True)
                            except Exception as err:
                                self.status, self.reason = 'blocked', str(err)
                                self.stable_since = None
                except (ValueError, TypeError) as err:
                    self.status, self.reason, self.stable_since = 'blocked', str(err), None
            self.changed()

    async def async_close(self):
        self.closed = True
        for unsub in self.unsub:
            unsub()
        self.unsub.clear()
        if self.deadline_cancel:
            self.deadline_cancel()
            self.deadline_cancel = None
        for task in list(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.async_stop('Home Assistant stopped or integration unloaded')


def async_register_charge_services(hass):
    if hass.services.has_service(DOMAIN, 'start_buffer_charge'):
        return
    schema = vol.Schema({vol.Required('entry_id'): str,
                         vol.Optional('offset'): vol.All(finite, vol.Range(min=1, max=10)),
                         vol.Optional('duration_minutes'): vol.All(finite, vol.Range(min=1, max=120))})

    async def handle(call):
        entry = hass.config_entries.async_get_entry(call.data['entry_id'])
        manager = getattr(getattr(entry, 'runtime_data', None), 'buffer_charge', None) if entry and entry.domain == DOMAIN else None
        if manager is None:
            raise HomeAssistantError('Select a loaded Panasonic Cascade installation')
        if call.service == 'start_buffer_charge':
            await manager.async_start(call.data.get('offset'), call.data.get('duration_minutes'))
        elif call.service == 'stop_buffer_charge':
            if not await manager.async_stop():
                raise HomeAssistantError('Restoration is pending or conflicts with an external change; check the PV charge status')
        else:
            await manager.async_acknowledge()

    for service in ('start_buffer_charge', 'stop_buffer_charge', 'acknowledge_buffer_charge_conflict'):
        async_register_admin_service(hass, DOMAIN, service, handle,
                                    schema=schema if service == 'start_buffer_charge' else vol.Schema({vol.Required('entry_id'): str}))


async def async_setup_charge(coordinator):
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP
    manager = coordinator.buffer_charge = BufferCharge(coordinator)
    await manager.async_initialize()
    async def stopping(_event):
        await manager.async_close()
    coordinator.entry.async_on_unload(coordinator.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stopping))
    async_register_charge_services(coordinator.hass)
