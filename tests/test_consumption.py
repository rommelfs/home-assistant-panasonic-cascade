"""Independent counter consumption and honest source reconciliation."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from custom_components.panasonic_cascade.consumption import period_start, sum_changes, selected_counters

class ConsumptionTest(unittest.TestCase):
    def test_scope_heat_cool_both_and_dhw(self):
        heat = 'heatModeEnergyConsumptionTotalMsb'
        cool = 'coolModeHeatRecoveryModeEnergyConsumptionTotalMsb'
        dhw = 'tankModeEnergyConsumptionMsb'
        for mode, keys in [('heat', {heat}), ('cool', {cool}), ('both', {heat, cool})]:
            for enabled in (False, True):
                with self.subTest(mode=mode, dhw=enabled):
                    self.assertEqual(selected_counters({'display_mode':mode, 'use_dhw':enabled}),
                                     keys | ({dhw} if enabled else set()))
        self.assertEqual(selected_counters({}), {heat, cool, dhw})

    def test_register_sentinel_and_impossible_intervals_are_unavailable(self):
        for value in (2**32-1, 2**32, 2401, float('inf'), float('nan'), -1, True):
            with self.subTest(value=value):
                self.assertIsNone(sum_changes({'wp':[{'change':value}]}, ['wp']))
        for start,end,value in ((0,300,9), (0,0,1), (300,0,1), (0,86400000,1),
                                (float('nan'),300,1), (0,float('inf'),1)):
            self.assertIsNone(sum_changes({'wp':[{'start':start,'end':end,'change':value}]}, ['wp']))
        self.assertIsNone(sum_changes({'wp':[{'change':9}]}, ['wp'], interval_seconds=300))

    def test_realistic_five_minute_and_dst_day_changes_remain_valid(self):
        for duration,value in ((300,1), (23*3600,110), (24*3600,130), (25*3600,140)):
            self.assertEqual(sum_changes({'wp':[{'start':0,'end':duration,'change':value}]}, ['wp']),value)
        self.assertIsNone(sum_changes({'wp':[{'change':2}, {'change':2**32-1}]}, ['wp']))

    def test_same_counter_changes_as_daily_chart_not_partial_source_integral(self):
        self.assertEqual(sum_changes({'wp1':[{'change':18}],'wp2':[{'change':20}]},['wp1','wp2']),38)
        # Reset handling is already performed by Recorder's cumulative sum/change.
        self.assertEqual(sum_changes({'wp1':[{'change':1},{'change':2}]},['wp1']),3)
        for data in ({},{'wp1':[]},{'wp1':[{'change':None}]},{'wp1':[{'change':float('nan')}]},{'wp1':[{'change':-1}]}):
            self.assertIsNone(sum_changes(data,['wp1']))
        self.assertIsNone(sum_changes({'wp1':[{'change':1}]},['wp1','wp2']))

    def test_local_day_week_month_year_boundaries(self):
        tz=ZoneInfo('Europe/Berlin');now=datetime(2026,11,3,15,0,tzinfo=tz)
        self.assertEqual(period_start(now,'day').isoformat(),'2026-11-03T00:00:00+01:00')
        self.assertEqual(period_start(now,'week').isoformat(),'2026-11-02T00:00:00+01:00')
        self.assertEqual(period_start(now,'month').isoformat(),'2026-11-01T00:00:00+01:00')
        self.assertEqual(period_start(now,'year').isoformat(),'2026-01-01T00:00:00+01:00')

class ReconciliationTemplateTest(unittest.IsolatedAsyncioTestCase):
    async def test_total_is_independent_and_unassigned_difference_is_explicit(self):
        from homeassistant.core import HomeAssistant
        from homeassistant.helpers.template import Template
        from custom_components.panasonic_cascade.dashboard_layout import energy_table
        hass=HomeAssistant('/tmp');ids={key:'sensor.'+key for key in ('pv','grid','battery')}
        for key,value in [('pv',2.34),('grid',.405),('battery',.027)]:hass.states.async_set(ids[key],str(value))
        hass.states.async_set('sensor.consumption','38')
        content=energy_table({'day':ids},{'day':'sensor.consumption'})['content']
        rendered=Template(content,hass).async_render(parse_result=False)
        self.assertIn('| Heute | 38.0 | 2.34 | 0.41 | 0.03 | 2.77 | 35.23 |',rendered)
        hass.states.async_set('sensor.pv','unavailable')
        rendered=Template(content,hass).async_render(parse_result=False)
        self.assertIn('| Heute | 38.0 | —',rendered)
        self.assertNotIn('35.23',rendered)

class ConsumptionHATest(unittest.IsolatedAsyncioTestCase):
    async def test_configured_scope_and_bad_statistics_for_every_period(self):
        from unittest.mock import Mock, AsyncMock, patch
        from types import SimpleNamespace as S
        from homeassistant.core import HomeAssistant
        from homeassistant.helpers.recorder import DATA_INSTANCE
        from custom_components.panasonic_cascade import consumption as module
        hass = HomeAssistant('/tmp')
        c = S(entry=S(unique_id='install', options={'display_mode':'heat','use_dhw':False}), data={
            'heat1':{'heatPumpModelId':'x:heatModeEnergyConsumptionTotalMsb'},
            'heat2':{'heatPumpModelId':'x:heatModeEnergyConsumptionTotalMsb'},
            'cool':{'heatPumpModelId':'x:coolModeHeatRecoveryModeEnergyConsumptionTotalMsb'},
            'dhw':{'heatPumpModelId':'x:tankModeEnergyConsumptionMsb'}})
        registry = Mock()
        registry.async_get_entity_id.side_effect = lambda domain,platform,uid:'sensor.'+uid.split('|')[1]
        records = {f'sensor.{key}':[{'change':value,'start':0,'end':86400}]
                   for key,value in [('heat1',10),('heat2',12),('cool',2**32-1),('dhw',99)]}
        recorder = S(async_db_ready=None,entity_filter=None,async_add_executor_job=AsyncMock(return_value=records))
        hass.data[DATA_INSTANCE] = recorder
        with patch.object(module.er,'async_get',return_value=registry), patch.object(module,'get_instance',return_value=recorder):
            for period in ('hour','day','week','month','year'):
                sensor = module.ConsumptionSensor(c,period);sensor.hass=hass
                await sensor.async_update()
                self.assertEqual(sensor.native_value,22,period)
                self.assertEqual(sensor.extra_state_attributes['source_entities'],['sensor.heat1','sensor.heat2'])
                self.assertTrue(sensor.extra_state_attributes['statistics_valid'])
                self.assertEqual(recorder.async_add_executor_job.call_args.args[0].args[3],{'sensor.heat1','sensor.heat2'})
            c.entry.options['display_mode'] = 'both'
            await sensor.async_update()
            self.assertFalse(sensor.available)
            self.assertFalse(sensor.extra_state_attributes['statistics_valid'])
            c.entry.options.update(display_mode='heat',use_dhw=True)
            await sensor.async_update()
            self.assertEqual(sensor.native_value,121)
        await hass.async_stop()

    async def test_sensor_queries_own_electrical_counters_and_ignores_source_gaps(self):
        from unittest.mock import Mock, AsyncMock, patch
        from types import SimpleNamespace
        from homeassistant.core import HomeAssistant
        from homeassistant.helpers.recorder import DATA_INSTANCE
        from custom_components.panasonic_cascade import consumption as module
        hass=HomeAssistant('/tmp')
        c=SimpleNamespace(entry=SimpleNamespace(unique_id='install'),data={
            'electric1':{'heatPumpModelId':'x:heatModeEnergyConsumptionTotalMsb'},
            'electric2':{'heatPumpModelId':'x:heatModeEnergyConsumptionTotalMsb'},
            'thermal':{'heatPumpModelId':'x:heatModeEnergyGenerationTotalMsb'},
            'summary:consumedPower':{},'other':{'heatPumpModelId':'x:heatModeEnergyConsumption'}})
        sensor=module.ConsumptionSensor(c,'day');sensor.hass=hass
        registry=Mock();registry.async_get_entity_id.side_effect=lambda domain,platform,uid:'sensor.'+uid.split('|')[1]
        recorder=SimpleNamespace(async_db_ready=None,entity_filter=None,async_add_executor_job=AsyncMock(return_value={
            'sensor.electric1':[{'change':18,'end':123}], 'sensor.electric2':[{'change':20,'end':123}]}))
        hass.data[DATA_INSTANCE]=recorder
        with patch.object(module.er,'async_get',return_value=registry),patch.object(module,'get_instance',return_value=recorder):
            await sensor.async_update()
            self.assertEqual(sensor.native_value,38)
            job=recorder.async_add_executor_job.call_args.args[0]
            self.assertEqual(job.args[3],{'sensor.electric1','sensor.electric2'})
            self.assertEqual(job.args[4:],('day',{'energy':'kWh'},{'change'}))
            recorder.async_add_executor_job.return_value={'sensor.electric1':[{'change':18}]}
            await sensor.async_update();self.assertFalse(sensor.available)

class HourlyConsumptionUpgradeTest(unittest.IsolatedAsyncioTestCase):
    async def test_hour_query_identity_missing_sources_and_rollover(self):
        from unittest.mock import Mock, AsyncMock, patch
        from types import SimpleNamespace as S
        from homeassistant.core import HomeAssistant
        from homeassistant.helpers.recorder import DATA_INSTANCE
        from custom_components.panasonic_cascade import consumption as module
        hass=HomeAssistant('/tmp')
        c=S(entry=S(unique_id='install'),data={'electric':{'heatPumpModelId':'x:heatModeEnergyConsumptionTotalMsb'}})
        sensor=module.ConsumptionSensor(c,'hour');sensor.hass=hass
        self.assertEqual(sensor.unique_id,'install|consumption:hour')
        registry=Mock();registry.async_get_entity_id.return_value='sensor.electric'
        recorder=S(async_db_ready=None,entity_filter=None,async_add_executor_job=AsyncMock(return_value={'sensor.electric':[{'change':1.2,'end':123}]}))
        hass.data[DATA_INSTANCE]=recorder
        tz=ZoneInfo('Europe/Berlin');first=datetime(2026,10,25,2,45,tzinfo=tz,fold=0);second=first.replace(fold=1)
        with patch.object(module.er,'async_get',return_value=registry),patch.object(module,'get_instance',return_value=recorder):
            with patch.object(module.dt_util,'now',side_effect=[second,second]):
                await sensor.async_update()
            self.assertEqual(sensor.native_value,1.2)
            job=recorder.async_add_executor_job.call_args.args[0]
            self.assertEqual(job.args[1].isoformat(),'2026-10-25T01:00:00+00:00')
            self.assertEqual(job.args[4:],('5minute',{'energy':'kWh'},{'change'}))
            # Query crosses the repeated hour: same local clock, different UTC boundary.
            with patch.object(module.dt_util,'now',side_effect=[first,second]):await sensor.async_update()
            self.assertFalse(sensor.available)
            recorder.async_add_executor_job.return_value={}
            with patch.object(module.dt_util,'now',side_effect=[second,second]):await sensor.async_update()
            self.assertFalse(sensor.available)
        await hass.async_stop()

    def test_hour_boundary_retains_repeated_hour_fold(self):
        now=datetime(2026,10,25,2,45,tzinfo=ZoneInfo('Europe/Berlin'),fold=1)
        start=period_start(now,'hour')
        self.assertEqual((start.hour,start.minute,start.fold),(2,0,1))
        self.assertEqual(start.utcoffset(),now.utcoffset())
