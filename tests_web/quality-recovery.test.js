'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
const section=source.slice(source.indexOf('function syncFpsOptions(){'),source.indexOf('class RawFrameAssembler{'));
function setup({ready=false,profile='native',active='balanced',fps='60',send=true}={}){
  const sent=[],saved={},note={},fpsNote={};
  const qualitySelector={value:profile,addEventListener(){}};
  const fpsSelector={value:fps,options:['auto','15','30','35','60'].map(value=>({value,disabled:false})),addEventListener(){}};
  const context=vm.createContext({qualitySelector,fpsSelector,qualitySupported:true,fpsSupported:true,
    qualityProfiles:['balanced','native'],qualityProfile:active,ready,channelReady:ready,rawWanted:false,browserVideoActive:false,browserVideoPeer:null,
    capabilitiesReceived:true,capabilityAttempts:0,capabilityNextAt:0,qualityAckSupported:false,qualityPending:null,qualityRequest:0,nativeMaxFps:60,performance:{now:()=>100},
    dc:{readyState:'open',bufferedAmount:0,send(value){if(!send)throw Error('closed');sent.push(JSON.parse(value));}},
    localStorage:{setItem(k,v){saved[k]=v;}},$:id=>id==='fpsNote'?fpsNote:note});
  vm.runInContext(section,context);
  return {context,qualitySelector,fpsSelector,sent,saved,note,fpsNote,run:code=>vm.runInContext(code,context)};
}
test('native waits for working video and controls',()=>{
  const t=setup();t.run('setQuality()');
  assert.equal(t.sent.at(-1).profile,'balanced');
  t.context.ready=true;t.run('setQuality()');
  assert.equal(t.sent.at(-1).profile,'native');
});
test('native preserves manual 60fps selection across profile changes',()=>{
  const t=setup({ready:true});t.run('setQuality();applyFps()');
  assert.equal(t.fpsSelector.value,'60');
  assert.equal(t.fpsSelector.options.find(o=>o.value==='60').disabled,false);
  assert.equal(t.sent.at(-1).value,60);
  t.qualitySelector.value='balanced';t.run('setQuality();applyFps()');
  assert.equal(t.sent.at(-1).value,60);
});
test('older host limit is reported without discarding a saved FPS selection',()=>{
  const t=setup({ready:true});
  t.context.nativeMaxFps=30;t.run('syncFpsOptions()');
  assert.equal(t.fpsSelector.value,'60');
  assert.match(t.fpsNote.textContent,/最大30fps/);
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
test('optional browser video requires authenticated control connection but not first native frame',()=>{
  const t=setup({ready:false});
  t.context.browserVideoSupported=true;t.context.browserVideoRequested=false;
  t.run('requestOptionalVideo()');assert.equal(t.sent.length,0);
  t.context.channelReady=true;t.context.browserVideoSupported=false;
  t.run('requestOptionalVideo()');assert.equal(t.sent.length,0);
  t.context.browserVideoSupported=true;
  t.run('requestOptionalVideo();requestOptionalVideo()');
  assert.deepEqual(t.sent,[{type:'screenroom-hello',trickle:true}]);
});
test('saved 60fps settings do not affect initial connection',()=>{
  const t=setup({ready:false,profile:'highfluid',fps:'60'});
  t.context.qualityProfiles.push('highfluid');
  t.run('setQuality();applyFps()');
  assert.deepEqual(t.sent,[{type:'quality',profile:'balanced'},{type:'fps',value:'auto'}]);
  t.context.ready=true;t.run('setQuality();applyFps()');
  assert.deepEqual(t.sent.slice(-2),[{type:'quality',profile:'highfluid'},{type:'fps',value:60}]);
});
test('congested control channel retries native instead of changing selection',()=>{
  const t=setup({ready:true});
  t.context.dc.bufferedAmount=5000;
  t.run('setQuality()');
  assert.equal(t.sent.length,0);
  assert.equal(t.qualitySelector.value,'native');
  t.context.dc.bufferedAmount=0;
  t.run('flushQuality(1700)');
  assert.deepEqual(t.sent,[{type:'quality',profile:'native'}]);
});
test('only matching acknowledgement confirms newest quality request',()=>{
  const t=setup({ready:true});
  t.context.qualityAckSupported=true;t.run('setQuality()');
  const id=t.sent[0].request;
  t.run('handleQualityAck({request:0,profile:"native",accepted:true})');
  assert.equal(t.context.qualityProfile,'balanced');
  t.run('handleQualityAck({request:'+id+',profile:"native",accepted:true})');
  assert.equal(t.context.qualityProfile,'native');
  assert.equal(t.context.qualityPending,null);
});
test('missing capability announcement can be requested again',()=>{
  const t=setup({ready:true});
  t.context.capabilitiesReceived=false;
  t.run('requestCapabilities(100);requestCapabilities(200);requestCapabilities(1400)');
  assert.deepEqual(t.sent,[{type:'capabilities-request'},{type:'capabilities-request'}]);
});
test('Screenroom is not silently replaced by changing selected profile',()=>{
  const t=setup({ready:true});t.context.browserVideoActive=true;
  t.run('setQuality()');assert.equal(t.sent.length,0);
  assert.equal(t.qualitySelector.value,'native');assert.match(t.note.textContent,/画質を適用/);
});
