const fs=require('node:fs');const vm=require('node:vm');const assert=require('node:assert/strict');
let src=fs.readFileSync(require('node:path').join(__dirname,'../../custom_components/panasonic_cascade/www/heating-curve.js'),'utf8').replaceAll('export ','');
src=src.slice(src.indexOf('const KEYS'));
src+='\nglobalThis.exportsForTest={HeatingCurveCard,KEYS,temperatureAt};';
const context={HTMLElement:class{},customElements:{get(){return true},define(){}},window:{customCards:[]}};
vm.createContext(context);vm.runInContext(src,context);
const {HeatingCurveCard,KEYS,temperatureAt}=context.exportsForTest;
async function check(initial,desired,fail=false){
 const calls=[];const entities=Object.fromEntries(KEYS.map(k=>[k,'number.'+k]));
 const state=Object.fromEntries(KEYS.map(k=>['number.'+k,{state:String(initial[k])}]));
 const current={...initial};
 const o={_values:()=>({values:desired,valid:true}),_saving:false,_pending:{},_draft:Object.fromEntries(KEYS.filter(k=>desired[k]!==initial[k]).map(k=>[k,String(desired[k])])),_config:{entities},_t:{saved:'ok',failed:'failed'},_render(){},_hass:{states:state,async callService(domain,action,data){
  calls.push(data);if(fail)throw Error('rejected');
  const key=data.entity_id.slice(7);current[key]=data.value;
  assert.notEqual(temperatureAt(0,current),null,'each intermediate curve must be valid');
  state[data.entity_id].state=String(data.value);
 }}};
 await HeatingCurveCard.prototype._apply.call(o);
 if(fail){assert.equal(calls.length,1);assert.equal(o._error,true)}
 else {assert.deepEqual(current,desired);assert.equal(o._error,false)}
 return calls.map(c=>c.entity_id);
}
module.exports=(async()=>{
 const start={water_max:55,water_min:33,outdoor_min:-10,outdoor_max:15};
 assert.deepEqual(await check(start,{...start,water_max:30,water_min:20}),['number.water_min','number.water_max']);
 assert.deepEqual(await check(start,{...start,outdoor_min:-19,outdoor_max:-15}),['number.outdoor_min','number.outdoor_max']);
 assert.deepEqual(await check(start,{...start,water_min:60,water_max:65}),['number.water_max','number.water_min']);
 await check(start,{...start,water_max:56},true);
 console.log('4 editor scenarios passed; no physical service calls');
})();
