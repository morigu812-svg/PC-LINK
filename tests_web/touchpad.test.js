'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const TouchpadGesture=require('../web/touchpad.js');
function setup(){
  const events=[];
  const g=new TouchpadGesture({move:(x,y,d)=>events.push(['move',x,y,d]),click:b=>events.push(['click',b]),down:()=>{events.push(['down']);return true;},up:()=>events.push(['up']),scroll:(x,y)=>events.push(['scroll',x,y])});
  return {g,events};
}
test('one finger tap is a left click',()=>{
  const {g,events}=setup();g.down(1,10,10,0);g.up(1,10,10,100);
  assert.deepEqual(events,[['click','left']]);
});
test('one finger movement is relative and does not click',()=>{
  const {g,events}=setup();g.down(1,100,100,0);g.move(1,103,100);g.move(1,112,103);g.up(1,120,104,200);
  assert.deepEqual(events,[['move',12,3,false],['move',8,1,false]]);
});
test('two fingers tap produces exactly one right click',()=>{
  const {g,events}=setup();g.down(1,20,20,0);g.down(2,80,20,30);g.up(1,20,20,100);g.up(2,80,20,110);
  assert.deepEqual(events,[['click','right']]);
});
test('two fingers scroll without a click when lifted',()=>{
  const {g,events}=setup();g.down(1,0,0,0);g.down(2,50,0,10);g.move(1,0,32);g.move(2,50,32);g.up(1,0,32,200);g.up(2,50,32,210);
  assert.deepEqual(events,[['scroll',0,1],['scroll',0,1]]);
});
test('horizontal scroll',()=>{
  const {g,events}=setup();g.down(1,0,0,0);g.down(2,0,50,10);g.move(1,32,0);g.move(2,32,50);g.up(1,32,0,200);g.up(2,32,50,210);
  assert.deepEqual(events,[['scroll',1,0],['scroll',1,0]]);
});
test('long press moves while dragging, then releases',()=>{
  const {g,events}=setup();g.down(1,10,10,0);g.hold(430);g.move(1,30,25);g.up(1,30,25,600);
  assert.equal(events[0][0],'down');assert.deepEqual(events[1],['move',20,15,true]);assert.deepEqual(events.at(-1),['up']);assert.equal(events.filter(e=>e[0]==='click').length,0);
});
test('cancellation releases a drag and does not click',()=>{
  const {g,events}=setup();g.down(1,10,10,0);g.hold(430);g.cancel();g.up(1,10,10,600);
  assert.deepEqual(events,[['down'],['up']]);
});
test('adding a finger during drag releases and suppresses clicks',()=>{
  const {g,events}=setup();g.down(1,0,0,0);g.hold(430);g.down(2,30,0,440);g.up(1,0,0,500);g.up(2,30,0,510);
  assert.deepEqual(events,[['down'],['up']]);
});
test('three fingers are ignored',()=>{
  const {g,events}=setup();g.down(1,0,0,0);g.down(2,30,0,10);g.down(3,60,0,20);g.up(1,0,0,100);g.up(2,30,0,110);g.up(3,60,0,120);
  assert.deepEqual(events,[]);
});
test('one finger remaining after scroll cannot move or click',()=>{
  const {g,events}=setup();g.down(1,0,0,0);g.down(2,30,0,10);g.move(1,0,40);g.up(1,0,40,120);g.move(2,100,100);g.up(2,100,100,150);
  assert(events.every(e=>e[0]==='scroll'));
});

test('a second finger added after movement can scroll without right click',()=>{
  const {g,events}=setup();g.down(1,0,0,0);g.move(1,20,0);g.down(2,60,0,500);
  g.move(1,20,32);g.move(2,60,32);g.up(1,20,32,600);g.up(2,60,32,610);
  assert.deepEqual(events,[['move',20,0,false],['scroll',0,1],['scroll',0,1]]);
});
test('lost touch end cancels the stale gesture and next contact works',()=>{
  const {g,events}=setup();
  const contacts=new TouchpadGesture.TouchContacts(()=>g.cancel());
  contacts.add('touch:1');g.down(1,10,10,0);g.hold(430);
  assert.equal(contacts.reconcile([]),false);
  assert.equal(g.points.size,0);assert.equal(contacts.ids.size,0);
  contacts.add('touch:2');g.down(2,20,20,500);g.up(2,20,20,550);
  assert.deepEqual(events,[['down'],['up'],['click','left']]);
});
test('normal touchend is not interpreted as a lost contact',()=>{
  let cancelled=0;
  const contacts=new TouchpadGesture.TouchContacts(()=>cancelled++);
  contacts.add('touch:1');contacts.add('touch:2');
  assert.equal(contacts.reconcile(['touch:2'],['touch:1']),true);
  contacts.remove('touch:1');
  assert.equal(contacts.reconcile([],['touch:2']),true);
  assert.equal(cancelled,0);
});
test('cancel uses release-only action if provided',()=>{
  const events=[];
  const g=new TouchpadGesture({move:()=>{},click:()=>{},down:()=>true,up:()=>events.push('up'),cancel:()=>events.push('release'),scroll:()=>{}});
  g.down(1,10,10,0);g.hold(430);g.cancel();
  assert.deepEqual(events,['release']);
});

test('new native touch cancels orphaned mouse or drag state',()=>{
  let resets=0;
  const contacts=new TouchpadGesture.TouchContacts(()=>resets++);
  contacts.begin(['touch:2'],['touch:2']);
  assert.equal(resets,1);
  contacts.add('touch:2');
  contacts.begin(['touch:2','touch:3'],['touch:3']);
  assert.equal(resets,1);
  contacts.add('touch:3');
  contacts.begin(['touch:4'],['touch:4']);
  assert.equal(resets,2);
  assert.equal(contacts.ids.size,0);
});
test('reused touch identifier resets instead of blocking subsequent touches',()=>{
  let resets=0;
  const c=new TouchpadGesture.TouchContacts(()=>resets++);
  c.add('touch:1');c.begin(['touch:1'],['touch:1']);
  assert.equal(resets,1);assert.equal(c.ids.size,0);
});
const healthy={open:true,canProbe:true,bufferedAmount:0};
test('control heartbeat detects a half-open data channel even while video progresses',()=>{
  const h=new TouchpadGesture.InputHealth();
  h.frame(0);
  assert.equal(h.inspect(0,healthy).probeDue,true);
  h.sent(12,0);h.frame(6499);
  assert.equal(h.inspect(6499,healthy).restart,undefined);
  assert.equal(h.reply(11),false);
  h.frame(6500);assert.equal(h.inspect(6500,healthy).restart,'control');
});
test('matching heartbeat reply preserves the session',()=>{
  const h=new TouchpadGesture.InputHealth();
  h.frame(0);h.sent(10,0);
  assert.equal(h.reply(10),true);h.frame(7000);
  assert.deepEqual(h.inspect(7000,healthy),{videoStalled:false,probeDue:true});
});
test('video stall is temporary if playback resumes before the reconnect threshold',()=>{
  const h=new TouchpadGesture.InputHealth();
  h.frame(0);
  assert.equal(h.inspect(1799,healthy).videoStalled,false);
  assert.equal(h.inspect(1800,healthy).videoStalled,true);
  h.frame(2100);
  assert.equal(h.inspect(2100,healthy).videoStalled,false);
  assert.equal(h.inspect(11100,healthy).restart,'video');
});
test('persistent control backlog is detected without cursor capability',()=>{
  const h=new TouchpadGesture.InputHealth();
  const congested={open:true,canProbe:false,bufferedAmount:5000};
  h.frame(0);h.inspect(0,congested);h.frame(3000);
  assert.equal(h.inspect(3000,{...congested,bufferedAmount:0}).restart,undefined);
  h.inspect(3500,congested);h.frame(9999);
  assert.equal(h.inspect(9999,congested).restart,undefined);
  h.frame(10000);assert.equal(h.inspect(10000,congested).restart,'backlog');
});
test('old clients without heartbeat support are not falsely disconnected',()=>{
  const h=new TouchpadGesture.InputHealth();
  h.frame(100000);
  assert.deepEqual(h.inspect(100000,{...healthy,canProbe:false}),{videoStalled:false,probeDue:false});
});
test('reset prevents stale session heartbeats from affecting the next connection',()=>{
  const h=new TouchpadGesture.InputHealth();
  h.frame(0);h.sent(9,0);h.reset();
  assert.equal(h.reply(9),false);h.frame(10000);
  assert.equal(h.inspect(10000,healthy).restart,undefined);
});

test('display size is bounded and snapped to slider steps',()=>{
  const size=TouchpadGesture.displaySize;
  assert.equal(size('65'),65);assert.equal(size(67),65);
  assert.equal(size(-10),35);assert.equal(size(150),100);
  assert.equal(size('invalid'),100);
});
test('same remote coordinates after resizing a 16:9 display',()=>{
  const {fitVideoRect,videoPoint}=TouchpadGesture;
  const large=fitVideoRect({left:0,top:0,width:800,height:450},1920,1080);
  const small=fitVideoRect({left:200,top:40,width:400,height:225},1920,1080);
  assert.deepEqual(videoPoint(large,200,337.5),{x:.25,y:.75});
  assert.deepEqual(videoPoint(small,300,208.75),{x:.25,y:.75});
});
test('letterbox margins do not send clicks when fullscreen is scaled',()=>{
  const {fitVideoRect,videoPoint}=TouchpadGesture;
  const r=fitVideoRect({left:100,top:20,width:600,height:600},1920,1080);
  assert.equal(r.w,600);assert.equal(r.h,337.5);
  assert.equal(videoPoint(r,400,30),null);
  assert.deepEqual(videoPoint(r,400,30,true),{x:.5,y:0});
  assert.deepEqual(videoPoint(r,400,320),{x:.5,y:.5});
});
test('portrait frames fit without stretching',()=>{
  const r=TouchpadGesture.fitVideoRect({left:10,top:20,width:500,height:500},1080,1920);
  assert(Math.abs(r.h-500)<1e-9);assert(Math.abs(r.w-281.25)<1e-9);
  const point=TouchpadGesture.videoPoint(r,260,270);assert(Math.abs(point.x-.5)<1e-9);assert(Math.abs(point.y-.5)<1e-9);
  assert.equal(TouchpadGesture.fitVideoRect({left:0,top:0,width:0,height:100},1920,1080),null);
});

test('input receipts time out only for unacknowledged commands',()=>{
  const r=new TouchpadGesture.InputReceipts();
  const id=r.reserve('click',0);
  assert.equal(r.overdue(6499),false);
  assert.equal(r.overdue(6500),true);
  assert.equal(r.reply(id).kind,'click');
  assert.equal(r.overdue(9000),false);
});
test('move receipt sampling and cancellation are bounded',()=>{
  const r=new TouchpadGesture.InputReceipts();
  const id=r.reserve('move',0);
  assert.equal(r.reserve('move',10),null);
  assert.notEqual(r.reserve('move',350),null);
  r.remove(id);r.reset();
  assert.equal(r.pending.size,0);assert.equal(r.overdue(10000),false);
});
test('receipts cannot accumulate without bound',()=>{
  const r=new TouchpadGesture.InputReceipts();
  for(let i=0;i<128;i++)assert.notEqual(r.reserve('click',i),null);
  assert.equal(r.reserve('click',129),null);
  assert.equal(r.pending.size,128);
});

test('manual recovery never reuses IDs of old in-flight commands',()=>{
  const r=new TouchpadGesture.InputReceipts();
  const first=r.reserve('click',0);r.clear();
  const next=r.reserve('click',20);
  assert.notEqual(next,first);assert.equal(r.reply(first),null);
  assert.equal(r.reply(next).kind,'click');
});
