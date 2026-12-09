'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const source=require('node:fs').readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
function setup({fast=true,buffered=0,reliableBuffer=0}={}){
  const lossy=[],reliable=[],cursor=[];
  let cb;
  const context=vm.createContext({
    motionSupported:fast,motionDc:{readyState:'open',bufferedAmount:buffered,send:s=>lossy.push(JSON.parse(s))},
    dc:{readyState:'open',bufferedAmount:reliableBuffer,send:s=>reliable.push(JSON.parse(s))},
    updateCursor:p=>cursor.push(p),validPoint:p=>Number.isFinite(p.x)&&Number.isFinite(p.y),
    pointerSeq:0,videoReady:true,moveRaf:0,pendingMove:null,inputAckSupported:false,
    requestAnimationFrame:f=>{cb=f;return 1;},
    lastInputWarning:0,inputNote(){},performance:{now:()=>100}
  });
  vm.runInContext(source.slice(source.indexOf('function send(d,'),source.indexOf('function release(){')),context);
  return {lossy,reliable,cursor,context,run:s=>vm.runInContext(s,context),flush:()=>cb()};
}
test('touch motion coalesces and uses latest lossy coordinate',()=>{
  const t=setup();
  t.run('queueMotion({x:.1,y:.1},true);queueMotion({x:.8,y:.8},true)');
  t.flush();
  assert.deepEqual(t.lossy,[{type:'move',x:.8,y:.8,seq:1}]);
  assert.equal(t.reliable.length,0);
});
test('busy lossy channel never piles motion onto reliable click channel',()=>{
  const t=setup({buffered:1000});
  t.run('queueMotion({x:.2,y:.3},true)');t.flush();
  t.run("send({type:'click',x:.2,y:.3,button:'left'})");
  assert.equal(t.lossy.length,0);
  assert.deepEqual(t.reliable,[{type:'click',x:.2,y:.3,button:'left',seq:1}]);
});
test('drag movement stays reliable but backlog skips intermediate coordinates',()=>{
  const t=setup({reliableBuffer:1000});
  t.run('queueMotion({x:.5,y:.6},false)');t.flush();
  assert.equal(t.reliable.length,0);
  t.run("send({type:'up',x:.7,y:.8});send({type:'release'})");
  assert.deepEqual(t.reliable.map(x=>x.type),['up','release']);
});
test('older hosts retain reliable motion and final move can pass normal motion cap',()=>{
  const t=setup({fast:false});
  t.run('queueMotion({x:.1,y:.2},true)');t.flush();
  assert.equal(t.reliable.length,1);
  t.context.dc.bufferedAmount=1000;
  t.run("send({type:'move',x:.4,y:.5},{finalMove:true})");
  assert.equal(t.reliable.at(-1).x,.4);
});
test('receiver hint is optional and does not change encoding',()=>{
  const code=source.slice(source.indexOf('function preferLowLatency('),source.indexOf('function attachDisplay('));
  const context=vm.createContext({});
  vm.runInContext(code,context);
  const modern={jitterBufferTarget:200},legacy={playoutDelayHint:.2},unsupported={};
  context.preferLowLatency(modern);context.preferLowLatency(legacy);context.preferLowLatency(unsupported);
  assert.equal(modern.jitterBufferTarget,20);
  assert.equal(legacy.playoutDelayHint,.02);
  assert.deepEqual(unsupported,{});
});
