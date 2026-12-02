"""Temperature freshness uses public Home Assistant state reports only."""
from datetime import UTC, datetime
import tempfile
import unittest
from unittest.mock import patch
import test_buffer_charge as fixtures
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
charge = fixtures.charge


class GuardReportTest(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.ChargeTest.setUp
    refresh = fixtures.ChargeTest.refresh
    advance = fixtures.ChargeTest.advance
    begin = fixtures.ChargeTest.begin

    async def test_identical_reports_keep_charge_alive_but_silence_restores(self):
        await self.begin()
        for _ in range(3):
            self.advance(30)  # Same value with a new public last_reported timestamp.
            await self.m.async_tick()
            self.assertIsNotNone(self.m.lease)
        reported = self.states['sensor.temperature'].last_reported
        self.advance(61)
        self.states['sensor.temperature'].last_reported = reported
        await self.m.async_tick()
        self.assertEqual(self.writes, [7, 2])
        self.assertIsNone(self.m.lease)
        self.assertIn('Stale temperature', self.m.reason)

    async def test_stale_report_blocks_start_without_any_write(self):
        self.states['sensor.temperature'].last_reported = datetime.fromtimestamp(self.t-61, UTC)
        with self.assertRaises(HomeAssistantError):
            await self.begin()
        self.assertEqual(self.writes, [])

    async def test_invalid_or_unavailable_temperature_restores(self):
        for raw in ('75', 'nan', 'unavailable', 'unknown', '-78'):
            with self.subTest(raw=raw):
                self.refresh()
                await self.begin()
                self.states['sensor.temperature'].state = raw
                await self.m.async_tick()
                self.assertIsNone(self.m.lease)
                self.assertEqual(self.writes[-1], 2)

    async def test_last_updated_fallback_preserves_freshness_guard(self):
        state = self.states['sensor.temperature']
        state.last_updated = state.last_reported
        del state.last_reported
        self.assertEqual(self.m.readings()['temperature'], 40)
        self.t += 61
        self.assertRaisesRegex(ValueError, 'Stale', self.m.readings)

    async def test_real_ha_identical_state_reports_update_timestamp_without_changing_value(self):
        with tempfile.TemporaryDirectory() as directory:
            hass = HomeAssistant(directory)
            self.addAsyncCleanup(hass.async_stop)
            for key, raw, unit in [('export',2500,'W'),('battery',0,'W'),('pv',6000,'W'),('temperature',40,'°C')]:
                hass.states.async_set('sensor.'+key, str(raw), {'unit_of_measurement':unit}, force_update=True)
            before = hass.states.get('sensor.temperature')
            hass.states.async_set('sensor.temperature', '40', {'unit_of_measurement':'°C'}, force_update=True)
            after = hass.states.get('sensor.temperature')
            self.assertEqual(after.state, before.state)
            self.assertGreaterEqual(after.last_reported, before.last_reported)
            now = after.last_reported.timestamp()
            self.assertEqual(charge.measurements(hass, self.m.options, now)['temperature'], 40)
            # Cached reads do not refresh last_reported.
            for _ in range(3):
                self.assertIs(hass.states.get('sensor.temperature'), after)
            with self.assertRaisesRegex(ValueError, 'Stale'):
                charge.measurements(hass, self.m.options, now+61)
