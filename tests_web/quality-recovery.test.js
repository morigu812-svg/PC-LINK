'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
const section=source.slice(source.indexOf('function syncFpsOptions(){'),source.indexOf('class RawFrameAssembler{'));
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
test('failed native quality command retains the chosen profile',()=>{
  const t=setup({ready:true,active:'native',fps:'15',send:false});
  t.run('setQuality()');
  assert.equal(t.qualitySelector.value,'native');
  assert.equal(t.saved['pc-link-quality'],undefined);
  assert.match(t.note.textContent,/設定は保持/);
});
test('unsupported quality keeps user selection without sending a different profile',()=>{
  const t=setup({ready:true,profile:'highfluid',fps:'30'});
  t.run('setQuality()');
  assert.equal(t.qualitySelector.value,'highfluid');
  assert.deepEqual(t.sent,[]);
  assert.match(t.note.textContent,/対応していません/);
});
test('legacy automatic selection resolves to a fixed standard profile',()=>{
  const t=setup({ready:true,profile:'auto',fps:'30'});
  t.run('setQuality()');
  assert.deepEqual(t.sent,[{type:'quality',profile:'balanced'}]);
});
test('no automatic downgrade rewrites or applies another profile',()=>{
  assert.doesNotMatch(source,/fallbackNative|poorSamples|goodSamples/);
  assert.doesNotMatch(source,/qualitySelector\.value\s*=\s*['"]smooth['"]/);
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
