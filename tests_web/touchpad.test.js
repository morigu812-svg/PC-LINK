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
