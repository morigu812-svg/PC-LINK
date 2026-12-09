'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const source=require('node:fs').readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
const section=source.slice(source.indexOf('function sendBrowserIce('),source.indexOf('function screenroomNote('));
function setup(trickle=true){
  const sent=[],received=[];
  let valid=true;
  const peer={addIceCandidate:async c=>received.push(c)};
  const context=vm.createContext({peer,trickle,valid:()=>valid,dc:{readyState:'open',send:d=>sent.push(JSON.parse(d))}});
  vm.runInContext(section+";this.state=makeBrowserIce(peer,'link',trickle,valid);",context);
  return {context,peer,state:context.state,sent,received,run:s=>vm.runInContext(s,context),invalidate:()=>valid=false};
}
test('ICE is buffered before remote SDP and added in order',async()=>{
  const t=setup();
  t.run("queueBrowserIce(state,{candidate:'a'});queueBrowserIce(state,{candidate:'b'});");
  assert.equal(t.received.length,0);
  t.run("browserRemoteReady(state);queueBrowserIce(state,{candidate:'c'});");
  await t.state.chain;
  assert.deepEqual(t.received.map(c=>c.candidate),['a','b','c']);
});
test('local ICE is buffered until SDP is sent',()=>{
  const t=setup();
  t.peer.onicecandidate({candidate:{toJSON:()=>({candidate:'a'})}});
  assert.equal(t.sent.length,0);
  assert.equal(t.state.out.length,1);
  t.state.sent=true;
  t.peer.onicecandidate({candidate:{toJSON:()=>({candidate:'b'})}});
  assert.deepEqual(t.sent,[{type:'screenroom-ice',id:'link',candidate:{candidate:'b'}}]);
});
test('legacy hosts do not trickle ICE; closed generations ignore candidates',async()=>{
  const old=setup(false);
  assert.equal(old.peer.onicecandidate,undefined);
  old.run("queueBrowserIce(state,{candidate:'a'})");
  assert.equal(old.state.in.length,0);
  const t=setup();t.invalidate();
  t.run("queueBrowserIce(state,{candidate:'a'})");
  assert.equal(t.state.in.length,0);
});
