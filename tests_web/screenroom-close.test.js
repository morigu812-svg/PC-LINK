'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const python=fs.readFileSync(path.join(__dirname,'../browser_video.py'),'utf8');
const script=python.split('SCRIPT = r"""')[1].split('\n"""')[0];
function setup({denyCapture=false,denyClose=false,open=true}={}){
  const elements=Object.fromEntries(['start','stop','status'].map(id=>[id,{disabled:true,textContent:''}]));
  const calls=[],handlers={},trackEvents={};
  let socket,peer;
  class FakeSocket {
    static OPEN=1;
    constructor(){socket=this;this.readyState=0;}
    send(data){calls.push(['send',JSON.parse(data)]);}
    close(){calls.push(['socket.close']);this.readyState=3;this.onclose?.();}
  }
  const track={
    getSettings:()=>({displaySurface:'monitor'}),
    addEventListener:(name,fn)=>{trackEvents[name]=fn;},
    stop:()=>calls.push(['track.stop'])
  };
  const stream={getTracks:()=>[track],getVideoTracks:()=>[track]};
  class FakePeer {
    constructor(){peer=this;this.iceGatheringState='complete';}
    addTrack(){}
    async createOffer(){return {type:'offer',sdp:'v=0'};}
    async setLocalDescription(desc){this.localDescription=desc;}
    close(){calls.push(['peer.close']);this.connectionState='closed';this.onconnectionstatechange?.();}
  }
  const context=vm.createContext({
    document:{getElementById:id=>elements[id]},
    window:{addEventListener:(n,f)=>handlers[n]=f,close:()=>{calls.push(['window.close']);if(denyClose)throw Error('blocked');}},
    location:{href:'http://127.0.0.1:12345/token/'},URL,WebSocket:FakeSocket,
    RTCPeerConnection:FakePeer,crypto:{randomUUID:()=>'a1234567-1234-1234-1234-123456789012'},
    navigator:{mediaDevices:{getDisplayMedia:async()=>{if(denyCapture)throw Error('permission denied');return stream;}}},
    setTimeout,clearTimeout
  });
  vm.runInContext(script,context);
  if(open){socket.readyState=1;socket.onopen();}
  return {elements,calls,socket,trackEvents,handlers,start:()=>elements.start.onclick(),peer:()=>peer};
}
const count=(t,name)=>t.calls.filter(x=>x[0]===name).length;
function assertClosed(t,notify=true){
  assert.equal(count(t,'track.stop'),1);
  assert.equal(count(t,'peer.close'),1);
  assert.equal(count(t,'socket.close'),1);
  assert.equal(count(t,'window.close'),1);
  assert.equal(t.elements.start.disabled,true);
  assert.equal(t.elements.stop.disabled,true);
  const stop=t.calls.findIndex(x=>x[0]==='send'&&x[1].type==='stop');
  const close=t.calls.findIndex(x=>x[0]==='window.close');
  if(notify)assert.ok(stop>=0&&stop<close);
  else assert.equal(stop,-1);
  assert.ok(t.calls.findIndex(x=>x[0]==='track.stop')<close);
}
test('browser sharing toolbar stop releases capture and closes only the sharing page',async()=>{
  const t=setup();await t.start();
  t.trackEvents.ended();
  assertClosed(t);
  t.handlers.pagehide();t.socket.onclose();
  assert.equal(count(t,'window.close'),1);
});
test('local stop button releases capture before closing',async()=>{
  const t=setup();await t.start();t.elements.stop.onclick();assertClosed(t);
});
test('viewer stops browser video and local tab closes',async()=>{
  const t=setup();await t.start();
  await t.socket.onmessage({data:JSON.stringify({type:'stop',id:'a1234567-1234-1234-1234-123456789012'})});
  assertClosed(t,false);
});
test('an established session ending closes its dedicated page',async()=>{
  const t=setup();await t.start();t.socket.readyState=3;t.socket.onclose();assertClosed(t,false);
});
test('a session ending while waiting for sharing also closes its page',()=>{
  const t=setup();t.socket.readyState=3;t.socket.onclose();
  assert.equal(count(t,'window.close'),1);assert.equal(count(t,'track.stop'),0);
});
test('permission cancellation leaves page open for another attempt',async()=>{
  const t=setup({denyCapture:true});await t.start();
  assert.equal(count(t,'window.close'),0);assert.equal(t.elements.start.disabled,false);
});
test('initial socket failure leaves a readable error',()=>{
  const t=setup({open:false});t.socket.onclose();
  assert.equal(count(t,'window.close'),0);assert.match(t.elements.status.textContent,/失敗/);
});
test('blocked auto-close still stops sharing and displays manual instructions',async()=>{
  const t=setup({denyClose:true});await t.start();t.elements.stop.onclick();
  assertClosed(t);assert.match(t.elements.status.textContent,/手動で閉じて/);
});
test('page navigation cleans up without issuing another window close',async()=>{
  const t=setup();await t.start();t.handlers.pagehide();
  assert.equal(count(t,'track.stop'),1);assert.equal(count(t,'socket.close'),1);
  assert.equal(count(t,'window.close'),0);
});
