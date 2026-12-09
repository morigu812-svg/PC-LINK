'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
const section=source.slice(source.indexOf('function syncFpsOptions(){'),source.indexOf('function clearMotion(){'));
function setup({ready=false,profile='native',active='balanced',fps='60',send=true}={}){
  const sent=[],saved={},note={};
  const qualitySelector={value:profile,addEventListener(){}};
  const fpsSelector={value:fps,options:['auto','15','30','35','60'].map(value=>({value,disabled:false})),addEventListener(){}};
  const context=vm.createContext({qualitySelector,fpsSelector,qualitySupported:true,fpsSupported:true,
    qualityProfiles:['balanced','native'],qualityProfile:active,ready,poorSamples:0,goodSamples:0,
    dc:{readyState:'open',bufferedAmount:0,send(value){if(!send)throw Error('closed');sent.push(JSON.parse(value));}},
    localStorage:{setItem(k,v){saved[k]=v;}},$:()=>note});
  vm.runInContext(section,context);
  return {context,qualitySelector,fpsSelector,sent,saved,note,run:code=>vm.runInContext(code,context)};
}
test('native waits for working video and controls',()=>{
  const t=setup();t.run('setQuality()');
  assert.equal(t.sent.at(-1).profile,'balanced');
  t.context.ready=true;t.run('setQuality()');
  assert.equal(t.sent.at(-1).profile,'native');
});
test('native FPS options match the host cap',()=>{
  const t=setup({ready:true});t.run('setQuality();applyFps()');
  assert.equal(t.fpsSelector.value,'auto');
  assert.equal(t.fpsSelector.options.find(o=>o.value==='60').disabled,true);
  assert.equal(t.sent.at(-1).value,'auto');
  t.qualitySelector.value='balanced';t.run('setQuality()');
  assert.equal(t.fpsSelector.options.find(o=>o.value==='60').disabled,false);
});
test('native failure switches and persists standard profile',()=>{
  const t=setup({ready:true,active:'native',fps:'15'});
  assert.equal(t.run('fallbackNative()'),true);
  assert.equal(t.qualitySelector.value,'balanced');
  assert.equal(t.saved['pc-link-quality'],'balanced');
  assert.equal(t.sent[0].profile,'balanced');
  assert.match(t.note.textContent,/1080p/);
});
test('failed quality send still prevents a native reconnect loop',()=>{
  const t=setup({ready:true,active:'native',send:false});
  assert.equal(t.run('fallbackNative()'),false);
  assert.equal(t.saved['pc-link-quality'],'balanced');
  assert.equal(t.qualitySelector.value,'balanced');
});
test('optional browser video requires confirmed regular connection and support',()=>{
  const t=setup({ready:false});
  t.context.browserVideoSupported=true;t.context.browserVideoRequested=false;
  t.run('requestOptionalVideo()');assert.equal(t.sent.length,0);
  t.context.ready=true;t.context.browserVideoSupported=false;
  t.run('requestOptionalVideo()');assert.equal(t.sent.length,0);
  t.context.browserVideoSupported=true;
  t.run('requestOptionalVideo();requestOptionalVideo()');
  assert.deepEqual(t.sent,[{type:'screenroom-hello'}]);
});
test('saved 60fps settings do not affect initial connection',()=>{
  const t=setup({ready:false,profile:'highfluid',fps:'60'});
  t.context.qualityProfiles.push('highfluid');
  t.run('setQuality();applyFps()');
  assert.deepEqual(t.sent,[{type:'quality',profile:'balanced'},{type:'fps',value:'auto'}]);
  t.context.ready=true;t.run('setQuality();applyFps()');
  assert.deepEqual(t.sent.slice(-2),[{type:'quality',profile:'highfluid'},{type:'fps',value:60}]);
});
