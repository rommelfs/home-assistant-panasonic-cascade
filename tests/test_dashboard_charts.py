"""Chart semantics and preservation across explicit updates."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import test_controls_dashboard as controls
from custom_components.panasonic_cascade import dashboard_charts as charts
from custom_components.panasonic_cascade.dashboard_layout import organise_dashboard


class ChartTest(unittest.TestCase):
    def fixture(self):
        hass, registry, devices = controls.DashboardTest().fixture()
        from homeassistant.components.lovelace.const import LOVELACE_DATA
        hass.data = {LOVELACE_DATA: SimpleNamespace(resources=SimpleNamespace(
            async_items=lambda: [{'url': '/hacsfiles/apexcharts-card/apexcharts-card.js?v=2.2.3'}]))}
        base = registry.entities['sensor.power']
        for ident, label, unit, suffix in [
            ('sensor.wp1_w', 'WP 1 · Strom', 'W', 'summary:unit:hp1:consumedPower|curVal'),
            ('sensor.wp2_kw', 'WP 2 · Strom', 'kW', 'summary:unit:hp2:consumedPower|curVal'),
            ('sensor.heat', 'WP 1 · Wärme', 'kW', 'summary:unit:hp1:generatedPower|curVal'),
            ('sensor.total', 'Anlage · Strom', 'kW', 'summary:consumedPower|curVal'),
            ('sensor.outside', 'Außen', '°C', 'outside|curVal'),
            ('sensor.flow', 'WP 1 · Vorlauf', '°C', 'flow|curVal'),
            ('sensor.return', 'WP 1 · Rücklauf', '°C', 'return|curVal'),
            ('sensor.delta', 'WP 1 · Vorlauf − Rücklauf', 'K', 'summary:unit:hp1:waterDelta|curVal'),
        ]:
            registry.entities[ident] = SimpleNamespace(**{**vars(base), 'entity_id': ident, 'name': None,
                'original_name': label, 'unit_of_measurement': unit, 'unique_id': 'install|' + suffix,
                'capabilities': {'state_class': 'measurement'}})
        hass.states.get.return_value = None
        return hass, registry

    def rows(self, registry, ids):
        return [{'entity': ident, 'name': registry.entities[ident].original_name} for ident in ids]

    def test_power_splits_units_normalizes_and_preserves_outages(self):
        hass, registry = self.fixture()
        cfg = {'views': [{'path': 'runtime', 'cards': [{'type': 'history-graph',
            'title': 'Leistung während des Betriebs', 'hours_to_show': 48,
            'entities': self.rows(registry, ['sensor.wp1_w', 'sensor.wp2_kw', 'sensor.total', 'sensor.heat', 'sensor.outside'])}]}]}
        result = charts.modernize_dashboard(hass, cfg, registry)
        cards = result['views'][0]['cards']
        self.assertEqual(len(cards), 2)
        self.assertNotIn('sensor.outside', str(cards))
        self.assertNotIn('sensor.total', str(cards))
        self.assertEqual(cards[0]['graph_span'], '48h')
        self.assertIn('/ 1000', cards[0]['series'][0]['transform'])
        self.assertNotIn('transform', cards[0]['series'][1])
        for c in cards:
            for s in c['series']:
                self.assertEqual(s['unit'], 'kW')
                self.assertEqual(s['group_by']['fill'], 'null')
                self.assertEqual(s['statistics']['period'], '5minute')
        self.assertEqual(charts.modernize_dashboard(hass, result, registry), result)
        self.assertEqual(cfg['views'][0]['cards'][0]['hours_to_show'], 48)

    def test_no_resource_uses_native_separate_units(self):
        hass, registry = self.fixture()
        hass.data = {}
        cfg = {'views': [{'path': 'runtime', 'cards': [{'type': 'history-graph', 'title': 'Leistungsverlauf',
            'entities': self.rows(registry, ['sensor.wp1_w', 'sensor.wp2_kw'])}]}]}
        cards = charts.modernize_dashboard(hass, cfg, registry)['views'][0]['cards']
        self.assertEqual(len(cards), 2)
        self.assertTrue(all(c['type'] == 'statistics-graph' for c in cards))
        self.assertTrue(all(len(c['entities']) == 1 for c in cards))

    def test_temperature_band_is_distinct_from_delta_and_outside(self):
        hass, registry = self.fixture()
        cfg = {'views': [{'path': 'temperatures', 'cards': [{'type': 'history-graph', 'title': 'Temperaturverlauf',
            'entities': self.rows(registry, ['sensor.flow', 'sensor.return', 'sensor.delta', 'sensor.outside'])}]}]}
        cards = charts.modernize_dashboard(hass, cfg, registry)['views'][0]['cards']
        band = next(c for c in cards if c.get('title') == 'WP 1 · Vorlauf / Rücklauf')
        self.assertEqual(band['stat_types'], ['min', 'mean', 'max'])
        self.assertEqual(set(charts.entity_ids(band)), {'sensor.flow', 'sensor.return'})
        delta = next(c for c in cards if charts.chart_title(c) == 'Vorlauf − Rücklauf · ΔT')
        self.assertEqual(charts.entity_ids(delta), ['sensor.delta'])
        self.assertNotIn('sensor.outside', str(band))

    def test_distinct_apex_charts_and_custom_overview_survive_update(self):
        hass, registry = self.fixture()
        a = charts.chart(hass, registry, 'Puffer', self.rows(registry, ['sensor.flow']), apex=True)
        b = charts.chart(hass, registry, 'Außen', self.rows(registry, ['sensor.outside']), apex=True)
        a['graph_span'] = '48h'
        a['series'][0]['stroke_width'] = 1.2
        old = {'views': [{'path': 'overview', 'title': 'Meine Heizung', 'type': 'sections', 'max_columns': 3,
                          'sections': [{'type': 'grid', 'cards': [a, b]}]}]}
        generated = {'views': [{'path': 'overview', 'cards': [deepcopy(a), deepcopy(b)]}]}
        updated = controls.dashboard.merge_dashboard(old, generated)
        self.assertEqual(updated, old)
        self.assertEqual(organise_dashboard(updated, registry, preserve_overview=True)['views'][0], old['views'][0])
        self.assertEqual(charts.modernize_dashboard(hass, old, registry), old)

    def test_daily_starts_use_absolute_attributes_and_keep_unknown(self):
        card = charts.starts_chart([{'entity': 'sensor.starts', 'name': 'WP 1'}])
        self.assertEqual(card['series'][0]['type'], 'column')
        self.assertIn('daily_starts', card['series'][0]['data_generator'])
        self.assertIn('? null :', card['series'][0]['data_generator'])
        self.assertNotIn('statistics', card['series'][0])
        self.assertIn('Mindestzahlen', charts.starts_note([{'entity':'sensor.starts'}])['content'])

    def test_statistics_defaults_do_not_duplicate_custom_ranges(self):
        card = {'type':'statistics-graph', 'title':'Mein Verbrauch', 'period':'day', 'days_to_show':31,
                'chart_type':'bar', 'stat_types':['change'], 'entities':['sensor.energy']}
        old = {'views':[{'path':'energy-day','cards':[card]}]}
        generated = {'views':[{'path':'energy-day','cards':[{**card,'title':'Standard','days_to_show':7}]}]}
        self.assertEqual(controls.dashboard.merge_dashboard(old, generated), old)


class ChartMigrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_generator_explicit_update_is_idempotent_with_custom_sections(self):
        from homeassistant.components.lovelace.const import LOVELACE_DATA
        hass, registry = ChartTest().fixture()
        base = registry.entities['sensor.wp1_w']
        registry.entities['sensor.starts'] = SimpleNamespace(**{**vars(base), 'entity_id':'sensor.starts',
            'unique_id':'install|hp1|starts_today', 'original_name':'WP 1 · Starts heute', 'unit_of_measurement':None})
        overview = {'path':'overview','title':'Meine Heizung','type':'sections','max_columns':3,
                    'sections':[{'type':'grid','cards':[{'type':'markdown','content':'Meine Raumübersicht'}]}]}
        existing = {'title':'Mein Haus','views':[overview, {'path':'runtime','cards':[
            {'type':'history-graph','title':'Leistung während des Betriebs','hours_to_show':48,
             'entities':ChartTest().rows(registry,['sensor.wp1_w','sensor.wp2_kw','sensor.heat','sensor.outside'])},
            controls.dashboard.starts_table([{'entity':'sensor.starts','name':'WP 1'}])]}]}
        target = SimpleNamespace(mode='storage',async_load=AsyncMock(return_value=deepcopy(existing)),async_save=AsyncMock())
        hass.data[LOVELACE_DATA].dashboards = {'cascade':target}
        devices = SimpleNamespace(devices={'device':SimpleNamespace(name='WP',name_by_user=None)})
        with patch.object(controls.dashboard.er,'async_get',return_value=registry), patch.object(controls.dashboard.dr,'async_get',return_value=devices), patch.object(controls.dashboard,'save_dashboard_backup',new=AsyncMock()) as backup:
            await controls.dashboard.populate_dashboard(hass,'cascade',update=True)
            backup.assert_awaited_once()
            first = target.async_save.call_args.args[0]
            self.assertEqual(next(v for v in first['views'] if v['path']=='overview'),overview)
            self.assertIn('48h',str(first))
            self.assertIn(charts.STARTS_TITLE,str(first))
            target.async_load.return_value = deepcopy(first)
            target.async_save.reset_mock()
            backup.reset_mock()
            await controls.dashboard.populate_dashboard(hass,'cascade',update=True)
            target.async_save.assert_not_awaited()
            backup.assert_not_awaited()


class TemperatureDeltaTest(unittest.TestCase):
    def calculate(self, outlet=35, inlet=30, **changes):
        from custom_components.panasonic_cascade.calculated import add_water_temperature_deltas
        from custom_components.panasonic_cascade.zinc import Number, Ref, MARKER
        rows = {'hp': {'id':Ref('hp','WP 1'), 'heatPumpModelId':'_equip:heatPump', 'equip':MARKER}}
        for ident, model, value in [('out','outletWaterTemperature',outlet), ('in','inletWaterTemperature',inlet)]:
            rows[ident] = {'heatPumpAquareaModelId':'_point:'+model, 'heatPumpRef':Ref('hp'),
                           'curVal':Number(value,'°C') if value is not None else None, 'curStatus':'ok', 'unit':'°C'}
        rows['out'].update(changes)
        add_water_temperature_deltas(rows,'site')
        return rows

    def test_difference_signed_unknown_fault_and_fahrenheit(self):
        from custom_components.panasonic_cascade.zinc import Number
        self.assertEqual(self.calculate()['summary:unit:hp:waterDelta']['curVal'], Number(5,'K'))
        self.assertEqual(self.calculate(outlet=25)['summary:unit:hp:waterDelta']['curVal'], Number(-5,'K'))
        for rows in [self.calculate(inlet=None), self.calculate(curStatus='fault'),
                     self.calculate(outlet=float('nan')), self.calculate(unit='unknown')]:
            self.assertIsNone(rows['summary:unit:hp:waterDelta']['curVal'])
            self.assertEqual(rows['summary:unit:hp:waterDelta']['unit'],'K')
        row = self.calculate(curVal=Number(95,'°F'),unit='°F')['summary:unit:hp:waterDelta']
        self.assertEqual(row['curVal'], Number(5,'K'))

    def test_sensor_has_difference_unit_without_absolute_temperature_conversion(self):
        from custom_components.panasonic_cascade.sensor import CascadeSensor
        rows = self.calculate()
        coordinator = controls.coordinator()
        coordinator.data = rows
        sensor = CascadeSensor(coordinator,'summary:unit:hp:waterDelta')
        self.assertEqual(sensor.native_unit_of_measurement,'K')
        self.assertIsNone(sensor.device_class)
        self.assertEqual(sensor.native_value,5)
        self.assertEqual(str(sensor.state_class),'measurement')

    def test_ambiguous_pairs_and_other_pumps_are_never_combined(self):
        from custom_components.panasonic_cascade.calculated import add_water_temperature_deltas
        from custom_components.panasonic_cascade.zinc import Ref
        rows = self.calculate()
        rows['duplicate'] = deepcopy(rows['out'])
        add_water_temperature_deltas(rows,'site')
        self.assertIsNone(rows['summary:unit:hp:waterDelta']['curVal'])
        del rows['duplicate']
        rows['out']['heatPumpRef'] = Ref('other')
        add_water_temperature_deltas(rows,'site')
        self.assertIsNone(rows['summary:unit:hp:waterDelta']['curVal'])
