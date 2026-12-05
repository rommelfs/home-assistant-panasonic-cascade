"""Upgrade regressions using invented controller data; never contact hardware."""
import asyncio
from types import SimpleNamespace as S
import unittest
from unittest.mock import AsyncMock, Mock, patch
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from custom_components.panasonic_cascade import model, zinc, coordinator, api, select, visibility, dashboard
from custom_components.panasonic_cascade.energy_sources import SourceAccounting

KEYS=dict(water_max='compensationCurveHeatZone1MaxTemperature',water_min='compensationCurveHeatZone1MinTemperature',
          outdoor_max='compensationCurveHeatZone1OutdoorAirMaxTemperature',outdoor_min='compensationCurveHeatZone1OutdoorAirMinTemperature')

def curve():
    return {key:dict(id=zinc.Ref('p:demo:r:'+key),bufferModelId='_equip:buffer_equip:zoneGroup_equip:compCurve_point:'+KEYS[key],
        compensationCurve=zinc.MARKER,equipRef=zinc.Ref('p:demo:r:curve'),zoneRef=zinc.Ref('p:demo:r:zone'),
        kind='Number',unit='°C',writable=zinc.MARKER,curTracksWrite=zinc.MARKER,curStatus='ok',writeLevel=zinc.Number(17),
        curVal=zinc.Number(value,'°C'),writeDef=zinc.Number(value,'°C'),actions='pointSetDef($self,$val)',
        minVal=zinc.Number(20 if key.startswith('water') else -20,'°C'),maxVal=zinc.Number(75 if key.startswith('water') else 20,'°C'))
        for key,value in dict(water_max=55,water_min=32,outdoor_min=-10,outdoor_max=15).items()}

def quiet():
    return dict(id=zinc.Ref('p:demo:r:quiet'),siteModelId='_site:site_floor:siteInfo_equip:quietMode_point:quietModeRequest',
        kind='Str',writable=zinc.MARKER,curStatus='ok',enum=',Off,Level 1,Level 2,Level 3',curVal='Level 2',writeDef='Level 1',
        actions='pointSetDef($self,$val);pointOverride($self,$val,$duration);pointAuto($self)')

def make(rows):
    c=object.__new__(coordinator.CascadeCoordinator);c.data=rows
    c.entry=S(unique_id='install',entry_id='entry',title='Demo',options={'enable_controls':True},data={'site_id':'site'})
    c.hass=Mock();c.last_update_success=True;c._write_lock=asyncio.Lock();c.async_request_refresh=AsyncMock()
    c.client=S(read_point=AsyncMock(side_effect=lambda ident,site:rows[ident]),set_default=AsyncMock(),set_quiet_mode=AsyncMock(),url='https://controller.invalid',project='demo')
    return c

class CurveUpgradeTest(unittest.IsolatedAsyncioTestCase):
    def test_complete_profile_and_guards(self):
        rows=curve()
        for i,r in rows.items():
            self.assertEqual(model.control_kind(r),'number');model.validate_heating_curve(rows,i,zinc.value(r['writeDef']))
        for invalid in [True,float('nan'),float('inf'),55.5,76,'55']:
            with self.subTest(value=invalid),self.assertRaises(ValueError):model.validate_heating_curve(rows,'water_max',invalid)
        for key,value in [('outdoor_min',15),('outdoor_max',-10),('water_min',56),('water_max',31)]:
            with self.assertRaises(ValueError):model.validate_heating_curve(rows,key,value)
        for changes in [{'writeLevel':zinc.Number(8)},{'curVal':zinc.Number(54,'°C')},{'curStatus':'fault'},{'curVal':zinc.Number(55,'°F')},{'writable':None}]:
            changed=curve();changed['water_max'].update(changes)
            with self.assertRaises(ValueError):model.validate_heating_curve(changed,'water_max',56)
        for mode in ('missing','duplicate','other_group','other_zone'):
            changed=curve()
            if mode=='missing':changed.pop('water_min')
            if mode=='duplicate':changed['duplicate']=changed['water_min'].copy()
            if mode=='other_group':changed['water_min']['equipRef']=zinc.Ref('other')
            if mode=='other_zone':changed['water_min']['zoneRef']=zinc.Ref('other')
            with self.assertRaises(ValueError):model.validate_heating_curve(changed,'water_max',56)

    async def test_one_write_four_fresh_reads_and_confirmed_readback(self):
        c=make(curve())
        async def write(row,value):row.update(curVal=zinc.Number(value,'°C'),writeDef=zinc.Number(value,'°C'))
        c.client.set_default.side_effect=write;await c.write('water_max',56)
        self.assertEqual(c.client.read_point.await_count,5);c.client.set_default.assert_awaited_once();c.async_request_refresh.assert_awaited_once()
        self.assertEqual({call.args[0] for call in c.client.read_point.await_args_list[:4]},set(c.data))

    async def test_uncertain_write_is_never_replayed(self):
        c=make(curve())
        with patch.object(coordinator.asyncio,'sleep',new=AsyncMock()):
            with self.assertRaisesRegex(HomeAssistantError,'not confirmed'):await c.write('water_max',56)
        c.client.set_default.assert_awaited_once()

    async def test_override_offline_and_opt_out_never_write(self):
        for situation in ('override','offline','disabled'):
            c=make(curve())
            if situation=='override':c.data['water_min']['writeLevel']=zinc.Number(8)
            elif situation=='offline':c.last_update_success=False
            else:c.entry.options['enable_controls']=False
            with self.assertRaises(HomeAssistantError):await c.write('water_max',56)
            c.client.set_default.assert_not_awaited()

    def test_dashboard_uses_complete_controls_or_falls_back_to_sensors(self):
        c=make(curve());c.entry.runtime_data=c;entities=[]
        for ident in c.data:
            for domain in ('number','sensor'):
                entities.append(S(entity_id=f'{domain}.{ident}',domain=domain,config_entry_id='entry',unique_id='install|'+ident+'|curVal'+('|control' if domain=='number' else ''),disabled_by=None,hidden_by=None))
        cards=dashboard.heating_curve_cards([c.entry],entities)
        self.assertTrue(all(v.startswith('number.') for v in cards[0]['entities'].values()))
        entities[0].disabled_by=er.RegistryEntryDisabler.USER
        cards=dashboard.heating_curve_cards([c.entry],entities)
        self.assertTrue(all(v.startswith('sensor.') for v in cards[0]['entities'].values()))

class QuietUpgradeTest(unittest.IsolatedAsyncioTestCase):
    async def test_manual_priority_and_release_wire_format(self):
        client=api.CascadeClient(None,{'url':'https://controller.invalid','username':'demo'});client.eval=AsyncMock()
        for option in ('Off','Level 1','Level 2','Level 3','Zeitplan'):
            client.eval.reset_mock();await client.set_quiet_mode(quiet(),option)
            expected='pointAuto(@p:demo:r:quiet)' if option=='Zeitplan' else f'pointOverride(@p:demo:r:quiet, "{option}", null)'
            client.eval.assert_awaited_once_with(expected)
        for changes in ({'curStatus':'fault'},{'siteModelId':'other'},{'actions':'pointSetDef($self,$val)'}):
            row=quiet();row.update(changes);client.eval.reset_mock()
            with self.assertRaises(ValueError):await client.set_quiet_mode(row,'Off')
            client.eval.assert_not_awaited()
        with self.assertRaises(ValueError):await client.set_quiet_mode(quiet(),'invalid')

    async def test_confirm_manual_slot_and_release_without_replaying(self):
        for option in ('Level 1','Zeitplan'):
            c=make({'quiet':quiet()});c.data['quiet']['write8']='Off'
            async def write(row,value):row['write8']=None if value=='Zeitplan' else value
            c.client.set_quiet_mode.side_effect=write;await c.write('quiet',option)
            c.client.set_quiet_mode.assert_awaited_once();c.client.set_default.assert_not_awaited();self.assertEqual(c.client.read_point.await_count,2)
        c=make({'quiet':quiet()})
        with patch.object(coordinator.asyncio,'sleep',new=AsyncMock()):
            with self.assertRaisesRegex(HomeAssistantError,'not confirmed'):await c.write('quiet','Level 1')
        c.client.set_quiet_mode.assert_awaited_once()

    def test_select_does_not_bounce_with_delayed_effective_feedback(self):
        c=make({'quiet':quiet()});entity=select.CascadeSelect(c,'quiet');self.assertEqual(entity.current_option,'Zeitplan')
        c.data['quiet']['write8']='Level 1';self.assertEqual(entity.current_option,'Level 1');self.assertEqual(entity.extra_state_attributes['effective_level'],'Level 2')
        self.assertEqual(entity.unique_id,'install|quiet|curVal|control');self.assertEqual(entity.options,['Off','Level 1','Level 2','Level 3','Zeitplan'])
        feedback=quiet();feedback['heatPumpModelId']=feedback.pop('siteModelId');self.assertIsNone(model.control_kind(feedback))

class RegistryUpgradeTest(unittest.IsolatedAsyncioTestCase):
    async def test_restore_only_integration_flags_and_keep_user_opt_out(self):
        rows={**curve(),'quiet':quiet(),'legacy':{'bufferModelId':'x:zone1Zone2OnOffSetpoint'}}
        for enabled in (True,False):
            entries={}
            for ident in rows:
                domain='select' if ident=='quiet' else 'number'
                for owner in ('integration','user'):
                    key=ident+'_'+owner
                    entries[key]=S(entity_id=domain+'.'+key,domain=domain,platform='panasonic_cascade',config_entry_id='entry',unique_id='install|'+ident+'|curVal|control',disabled_by=er.RegistryEntryDisabler(owner),hidden_by=er.RegistryEntryHider(owner))
            registry=Mock(entities=entries);entry=S(unique_id='install',entry_id='entry',options={'enable_controls':enabled})
            with patch.object(visibility.er,'async_get',return_value=registry):await visibility.async_disable_unverified_controls(None,entry,rows)
            changed={call.args[0] for call in registry.async_update_entity.call_args_list}
            expected={v.entity_id for k,v in entries.items() if not k.startswith('legacy') and k.endswith('_integration')} if enabled else set()
            self.assertEqual(changed,expected)
            for call in registry.async_update_entity.call_args_list:self.assertEqual(call.kwargs,dict(disabled_by=None,hidden_by=None))

class AccountingShutdownTest(unittest.IsolatedAsyncioTestCase):
    def accounting(self):
        obj=object.__new__(SourceAccounting);obj.closed=False;obj.tick=Mock();obj.unsub=[Mock()];obj.unsub_stop=Mock();obj.ledger=S(dump=lambda:{'test':True});obj.store=S(async_save=AsyncMock());return obj
    async def test_stop_listener_already_removed_by_ha(self):
        obj=self.accounting();unsub=obj.unsub_stop;await obj._async_stop(None);await obj.close()
        unsub.assert_not_called();obj.tick.assert_called_once();obj.store.async_save.assert_awaited_once()
    async def test_unload_removes_stop_listener_once(self):
        obj=self.accounting();unsub=obj.unsub_stop;await obj.close();await obj.close();unsub.assert_called_once();obj.store.async_save.assert_awaited_once()
