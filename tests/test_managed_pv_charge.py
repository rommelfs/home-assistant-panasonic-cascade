"""An update must preserve the installed central PV manager's authority."""
from datetime import datetime, UTC
from types import SimpleNamespace as S
import unittest
from custom_components.panasonic_cascade.buffer_charge import BufferCharge


class ManagedChargeTest(unittest.TestCase):
    def fixture(self):
        now = 1800000000
        states = {}
        options = {'pv_charge_export_positive':False, 'pv_charge_auto':False}
        for key,value,unit in [('export',-6000,'W'),('battery',0,'W'),('pv',12000,'W'),('temperature',40,'°C')]:
            options[f'pv_charge_{key}_sensor'] = f'sensor.{key}'
            states[f'sensor.{key}'] = S(state=str(value),attributes={'unit_of_measurement':unit},
                                       last_reported=datetime.fromtimestamp(now,UTC))
        owner = S(entry_id='manager',data={},options={'heat_pump_entry_id':'wp','heat_pump_start_w':5000,
                   'heat_pump_max_c':55,'heat_pump_dwell_s':180,'heat_pump_hold_min':45})
        shared = {'export':3000,'battery':0,'pv':12000,'available':1700,'reserve_w':1300}
        hass = S(states=S(get=states.get),data={'pv_buffer_control':{'manager':S(heat_pump=S(measurements=lambda:shared))}},
                 config_entries=S(async_entries=lambda domain:[owner] if domain=='pv_buffer_control' else []))
        coordinator = S(hass=hass,entry=S(entry_id='wp',options=options),_write_lock=None)
        return BufferCharge(coordinator,store=S(),clock=lambda:now), hass, shared

    def test_manager_overrides_limits_and_supplies_common_connection_balance(self):
        charge,hass,shared = self.fixture()
        self.assertEqual(charge.pv_manager_api,1)
        self.assertTrue(charge.options['pv_charge_auto'])
        self.assertEqual(charge.options['pv_charge_start_w'],5000)
        self.assertEqual(charge.options['pv_charge_max_c'],55)
        self.assertEqual(charge.options['pv_charge_dwell_s'],180)
        self.assertEqual(charge.options['pv_charge_min_hold_min'],45)
        reading = charge.readings()
        self.assertEqual((reading['export'],reading['available'],reading['reserve_w']),(3000,1700,1300))

    def test_manager_loss_cannot_fall_back_to_standalone_auto(self):
        charge,hass,shared = self.fixture()
        hass.data['pv_buffer_control'].clear()
        with self.assertRaisesRegex(ValueError,'manager unavailable'):
            charge.readings()

    def test_grid_guard_uses_both_meters_instead_of_raw_export(self):
        charge,hass,shared = self.fixture()
        shared.update(export=-4500,available=-4800)
        with self.assertRaisesRegex(ValueError,'Grid import'):
            charge.readings()
