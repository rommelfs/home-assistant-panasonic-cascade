"""Context labels, display-only precision, and honest compressor status presentation."""
import importlib
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch
import test_controls_dashboard as controls
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from custom_components.panasonic_cascade.labels import display_label
from custom_components.panasonic_cascade.sensor import CascadeSensor
from custom_components.panasonic_cascade.zinc import Ref, Number, MARKER

class ReadabilityTest(unittest.TestCase):
    def test_device_context_cannot_remove_identity_from_other_cards(self):
        hass,registry,devices=controls.DashboardTest().fixture()
        entity=registry.entities['sensor.power']
        entity.original_name='HP 01 - Main – Elektrische Leistung'
        devices.devices['device'].name='HP 01 - Main'
        with patch.object(controls.dashboard.er,'async_get',return_value=registry),patch.object(controls.dashboard.dr,'async_get',return_value=devices):
            config=controls.dashboard.build_dashboard(hass)
        overview=config['views'][0]
        power=next(c for v in config['views'] if v['path']=='energy' for c in v['cards'] if c.get('title')=='Leistung')
        self.assertEqual(power['entities'][0]['name'],'WP 1 · Strom')
        history=next(c for v in config['views'] if v['path']=='runtime' for c in v['cards'] if c.get('title','').startswith('Elektrische Leistung'))
        self.assertEqual(history['entities'][0]['name'],'WP 1 · Strom')
        details=next(v for v in config['views'] if v['path']=='details')
        detail=next(c for c in details['cards'] if c.get('title')=='WP 1')
        self.assertEqual(next(r for r in detail['entities'] if r['entity']=='sensor.power')['name'],'Strom')
        old=deepcopy(config)
        next(c for v in old['views'] if v['path']=='energy' for c in v['cards'] if c.get('title')=='Leistung')['entities'][0]['name']='Strom'
        refreshed=controls.dashboard.refresh_generated_cards(old,config,registry)
        self.assertEqual(next(c for v in refreshed['views'] if v['path']=='energy' for c in v['cards'] if c.get('title')=='Leistung')['entities'][0]['name'],'WP 1 · Strom')
    def test_context_replaces_paths_without_removing_measurement_identity(self):
        self.assertEqual(display_label('HP 02 - Sub Unit – Point Group – Water Temperature - Outlet','WP 2'),'Vorlauf')
        self.assertEqual(display_label('HP 01 - Main – Heizen – Aufgenommene Energie'),'WP 1 Heizen · Strom')
        self.assertEqual(display_label('Zone 1 – Heizkurve – Max. Außentemperatur – Standardwert','Zone 1 · Heizkurve'),'Außen max.')
        self.assertEqual(display_label('a - b - c - d','a · b · c'),'c · d')
        self.assertEqual(display_label('My personal name'),'My personal name')
    def test_precision_affects_display_but_retains_raw_values(self):
        for unit,precision in [('kW',2),('W',0),('kWh',1),('°C',1),('h',0),('',2)]:
            c=controls.coordinator()
            c.data={'p':{'id':Ref('p','Measurement'),'point':MARKER,'kind':'Number',
                         'unit':unit,'curVal':Number(1.234567,unit),'curStatus':'ok'}}
            entity=CascadeSensor(c,'p')
            self.assertEqual(entity.suggested_display_precision,precision)
            self.assertEqual(entity.native_value,1.234567)
    def test_advanced_controls_move_out_of_overview_and_details_are_read_only(self):
        hass,registry,devices=controls.DashboardTest().fixture()
        with patch.object(controls.dashboard.er,'async_get',return_value=registry),patch.object(controls.dashboard.dr,'async_get',return_value=devices):
            config=controls.dashboard.build_dashboard(hass)
        details=next(v for v in config['views'] if v['path']=='details')
        self.assertNotIn('switch.zone_one',str(details))
        self.assertIn('switch.zone_one',str(next(v for v in config['views'] if v['path']=='settings')))

class MissingCompressorTest(unittest.IsolatedAsyncioTestCase):
    async def test_absent_verified_signal_shows_explanation_without_a_fake_zero_table(self):
        with tempfile.TemporaryDirectory() as directory:
            hass=HomeAssistant(directory)
            hass.states.async_set('sensor.starts','unavailable',{'daily_starts':[]})
            config=controls.dashboard.starts_table([{'entity':'sensor.starts'}])
            text=Template(config['content'],hass).async_render(parse_result=False)
            self.assertIn('Es fehlen gespeicherte elektrische Leistungswerte',text)
            self.assertIn('Betriebsfreigabe wird nicht als Verdichterstatus',text)
            self.assertNotIn('| Heute |',text)
            await hass.async_stop()
