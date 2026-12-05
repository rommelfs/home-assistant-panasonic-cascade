"""Heating-curve control boundaries, real number entities and installation isolation."""
import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
import unittest

from test_api import Session, Response, client, number_point
from test_protocol import zinc, model

MODELS = {
    'water_max': 'compensationCurveHeatZone1MaxTemperature',
    'water_min': 'compensationCurveHeatZone1MinTemperature',
    'outdoor_max': 'compensationCurveHeatZone1OutdoorAirMaxTemperature',
    'outdoor_min': 'compensationCurveHeatZone1OutdoorAirMinTemperature',
}


def point(key):
    row = number_point()
    row['bufferModelId'] = '_equip:buffer_equip:zoneGroup_equip:compCurve_point:' + MODELS[key]
    row.update(minVal=zinc.Number(20 if key.startswith('water') else -20, '°C'),
               maxVal=zinc.Number(75 if key.startswith('water') else 15, '°C'))
    return row


class HeatingCurveProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def test_all_four_unverified_curve_controls_are_read_only(self):
        for key in MODELS:
            with self.subTest(key=key):
                row=point(key)
                self.assertIsNone(model.control_kind(row))
                s=Session(); c=client(s)
                for value in (20,40,-10):
                    with self.assertRaisesRegex(ValueError,'not supported'):
                        await c.set_default(row,value)
                self.assertEqual(s.calls,[])


    def test_tighter_limits_and_permissions(self):
        for key in MODELS:
            row = point(key)
            row['minVal'] = zinc.Number(25 if key.startswith('water') else -15, '°C')
            row['maxVal'] = zinc.Number(50 if key.startswith('water') else 10, '°C')
            # Water setpoint metadata must not constrain an outdoor axis.
            row['hotSpMin'] = zinc.Number(20, '°C')
            self.assertEqual(model.bounds(row), (25, 50) if key.startswith('water') else (-15, 10))
            row['bacnetServerReadOnly'] = zinc.MARKER
            self.assertIsNone(model.control_kind(row))
            del row['bacnetServerReadOnly']; row['actions'] = 'pointOverride($self,$val,$duration)'
            self.assertIsNone(model.control_kind(row))


try:
    from test_controls_dashboard import coordinator, HomeAssistantError
    numbers = importlib.import_module('custom_components.panasonic_cascade.number')
    dashboard = importlib.import_module('custom_components.panasonic_cascade.dashboard')
    frontend = importlib.import_module('custom_components.panasonic_cascade.frontend')
except ImportError:
    numbers = None


@unittest.skipIf(numbers is None, 'Home Assistant required')
class HeatingCurveHATest(unittest.IsolatedAsyncioTestCase):
    async def test_unverified_numbers_are_not_created_even_with_controls_enabled(self):
        c=coordinator()
        z=importlib.import_module('custom_components.panasonic_cascade.zinc')
        c.data={key:{**point(key),'writable':z.MARKER} for key in MODELS}
        c.entry.runtime_data=c; add=Mock()
        await numbers.async_setup_entry(c.hass,c.entry,add)
        self.assertEqual(list(add.call_args.args[0]),[])
        for ident in c.data:
            with self.assertRaises(HomeAssistantError):
                await c.write(ident,40)
        c.client.set_default.assert_not_awaited()


    def test_curve_uses_actual_ids_and_never_mixes_installations(self):
        entries = []; entities = []
        for index in range(2):
            rows = {key: point(key) for key in MODELS}
            entry = SimpleNamespace(entry_id=str(index),unique_id=f'install{index}',options={'enable_controls':True},runtime_data=SimpleNamespace(data=rows))
            entries.append(entry)
            for key in MODELS:
                for domain in ('sensor','number'):
                    entities.append(SimpleNamespace(config_entry_id=str(index),domain=domain,
                        entity_id=f'{domain}.renamed_{index}_{key}_2', disabled_by=None, hidden_by=None,
                        unique_id=f'install{index}|{key}|curVal'+('|control' if domain=='number' else '')))
        for i, entry in enumerate(entries):
            entry.runtime_data.data['outside'] = {'siteModelId': '_site:outdoorActualTemperature'}
            entities.append(SimpleNamespace(config_entry_id=str(i), domain='sensor', entity_id=f'sensor.outside_{i}', disabled_by=None, hidden_by=None, unique_id=f'install{i}|outside|curVal'))
        cards = dashboard.heating_curve_cards(entries,entities)
        self.assertEqual(len(cards),2)
        for i, card in enumerate(cards):
            self.assertEqual(card['outdoor_temperature_entity'], f'sensor.outside_{i}')
            self.assertEqual(card['entities'], {key:f'sensor.renamed_{i}_{key}_2' for key in MODELS})
        sensors = [e for e in entities if e.domain=='sensor']
        self.assertTrue(all(e.startswith('sensor.') for e in dashboard.heating_curve_cards(entries,sensors)[0]['entities'].values()))
        # Missing one axis in one installation must not borrow another installation's value.
        filtered = [e for e in entities if not (e.config_entry_id=='0' and 'outdoor_min' in e.entity_id)]
        self.assertEqual(len(dashboard.heating_curve_cards(entries,filtered)),1)

    async def test_frontend_registration_is_idempotent_and_yaml_independent(self):
        hass = SimpleNamespace(data={frontend.frontend.DATA_EXTRA_MODULE_URL:Mock()},
                               http=SimpleNamespace(async_register_static_paths=AsyncMock()))
        with patch.object(frontend.frontend,'add_extra_js_url') as add:
            await frontend.async_setup_frontend(hass)
            await frontend.async_setup_frontend(hass)
            hass.http.async_register_static_paths.assert_awaited_once()
            add.assert_not_called()
        # Headless installations without the frontend still load core entities.
        await frontend.async_setup_frontend(SimpleNamespace(data={}))

    def test_explicit_curve_update_replaces_only_matching_legacy_number_ids(self):
        from copy import deepcopy
        entries=[]; entities={}
        for domain in ('number','sensor'):
            for key in MODELS:
                ident=f'{domain}.renamed_{key}'
                entities[ident]=SimpleNamespace(entity_id=ident,domain=domain,platform='panasonic_cascade',config_entry_id='one',
                    unique_id=f'installation|{key}|curVal'+('|control' if domain=='number' else ''))
        registry=SimpleNamespace(entities=entities)
        card={'type':'custom:panasonic-cascade-heating-curve','title':'My curve',
              'entities':{key:f'number.renamed_{key}' for key in MODELS},'custom_option':'keep'}
        generated={'views':[{'path':'overview','cards':[]},{'path':'settings','cards':[{'type':card['type'],
            'entities':{key:f'sensor.renamed_{key}' for key in MODELS}}]}]}
        original={'views':[{'path':'overview','cards':[card]}]}
        result=dashboard.refresh_generated_cards(deepcopy(original),generated,registry)
        self.assertEqual(result['views'][0]['cards'][0]['entities'],generated['views'][1]['cards'][0]['entities'])
        self.assertEqual(result['views'][0]['cards'][0]['title'],'My curve')
        self.assertEqual(result['views'][0]['cards'][0]['custom_option'],'keep')
        self.assertTrue(all(i.startswith('number.') for i in original['views'][0]['cards'][0]['entities'].values()))
