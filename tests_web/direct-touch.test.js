'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const T=require('../web/touchpad.js');
function setup({accept=true}={}){
  const events=[];
  const g=new T.DirectTouchGesture({
    point:(x,y)=>x>=0&&y>=0&&x<=400&&y<=300,
    down:(x,y)=>{events.push(['down',x,y]);return accept;},
    move:(x,y)=>events.push(['move',x,y]),
    up:(x,y)=>events.push(['up',x,y]),
    release:()=>events.push(['release']),
    anchor:(x,y)=>events.push(['anchor',x,y]),
    scroll:(dx,dy)=>events.push(['scroll',dx,dy]),
    click:(b,x,y)=>events.push(['click',b,x,y])
  });
  return {g,events};
}
test('single finger direct tap remains a click',()=>{
  const {g,events}=setup();
  assert(g.down(1,50,70,0));g.up(1,50,70,100);
  assert.deepEqual(events,[['click','left',50,70]]);
});
test('long hold anchors a left drag at the original text, then releases',()=>{
  const {g,events}=setup();
  g.down(1,60,70,0);g.move(1,62,72);g.hold(399);assert.deepEqual(events,[]);
  g.hold(430);g.move(1,190,70);g.up(1,220,70,700);
  assert.deepEqual(events[0],['down',60,70]);
  assert.deepEqual(events.at(-1),['up',220,70]);
  assert(events.some(e=>e[0]==='move'&&e[1]===190));
  assert(!events.some(e=>e[0]==='click'));
});
test('two fingers scroll vertically and horizontally; no stray mouse click',()=>{
  const {g,events}=setup();
  g.down(1,20,20,0);g.down(2,80,20,40);
  g.hold(430);
  g.move(1,52,52);g.move(2,112,52);
  g.up(1,52,52,500);g.move(2,200,200);g.up(2,200,200,600);
  assert.equal(events[0][0],'anchor');
  assert.deepEqual(events.filter(e=>e[0]==='scroll'),[['scroll',1,1],['scroll',1,1]]);
  assert(events.every(e=>['anchor','scroll'].includes(e[0])));
});
test('two finger tap does not click on direct screen',()=>{
  const {g,events}=setup();
  g.down(1,20,20,0);g.down(2,80,20,10);g.up(1,20,20,100);g.up(2,80,20,120);
  assert.deepEqual(events,[]);
});
test('second finger after hold releases first, then scrolls',()=>{
  const {g,events}=setup();
  g.down(1,30,30,0);g.hold(430);g.move(1,60,30);
  g.down(2,90,30,500);g.move(1,60,62);g.move(2,90,62);
  g.up(2,90,62,600);g.up(1,60,62,620);
  assert.equal(events[0][0],'down');
  assert.equal(events[2][0],'release');
  assert.equal(events[3][0],'anchor');
  assert(!events.some(e=>['up','click'].includes(e[0])));
});
test('fast single finger swipe does not turn into a hold or click',()=>{
  const {g,events}=setup();
  g.down(1,20,20,0);g.move(1,80,20);g.hold(430);g.up(1,90,20,550);
  assert.deepEqual(events,[]);
});
test('touch cancellation releases drag, prevents delayed hold and permits new tap',()=>{
  const {g,events}=setup();
  g.down(1,10,10,0);g.hold(430);g.cancel();g.hold(500);g.up(1,50,50,600);
  g.down(2,90,90,700);g.up(2,90,90,750);
  assert.deepEqual(events,[['down',10,10],['release'],['click','left',90,90]]);
});
test('third finger blocks the gesture until all fingers are lifted',()=>{
  const {g,events}=setup();
  g.down(1,20,20,0);g.down(2,80,20,10);g.down(3,140,20,15);
  g.move(1,20,100);g.up(3,140,20,200);g.move(1,20,120);g.up(2,80,20,300);g.up(1,20,120,310);
  assert.deepEqual(events,[]);
});
test('failed down never produces a ghost click',()=>{
  const {g,events}=setup({accept:false});
  g.down(1,20,20,0);g.hold(430);g.up(1,20,20,500);
  assert.deepEqual(events,[['down',20,20]]);
});
test('letterbox cannot click; explicit right click and move modes still work',()=>{
  const {g,events}=setup();
  assert.equal(g.down(1,-10,20,0),false);
  g.down(2,20,20,0,'right');g.up(2,20,20,100);
  assert.deepEqual(events,[['click','right',20,20]]);
});
test('touch gestures and independent control overlays wired into both viewers',()=>{
  for(const file of ['app.js','direct.js']){
    const js=fs.readFileSync(path.join(__dirname,'../web',file),'utf8');
    assert.match(js,/new TouchpadGesture\.DirectTouchGesture/);
    assert.match(js,/directTouch\.down\(e\.pointerId/);
    assert.match(js,/directTouch\.hold\(performance\.now\(\)\)/);
    assert.match(js,/directTouch\.up\(e\.pointerId/);
    assert.match(js,/directTouch\.cancel\(\)/);
    assert.match(js,/TouchpadGesture\.installFullscreenControls/);
    assert.match(js,/fullscreenControls\?\.enter\(\)/);
    assert.match(js,/fullscreenControls\?\.leave\(\)/);
  }
  const css=fs.readFileSync(path.join(__dirname,'../web/style.css'),'utf8');
  assert.match(css,/\.remote-surface\.expanded \.display-size-bar\{position:absolute/);
  assert.match(css,/\.remote-surface\.expanded:not\(\.controls-open\) \.display-size-bar/);
});
test('fullscreen temporarily hides pad and restores prior preference on exit',()=>{
  const classes=new Set();let pad=true,focus=0,reset=0;
  const calls=[],listeners={};
  const button={textContent:'',setAttribute(k,v){this[k]=v;},addEventListener(k,fn){listeners[k]=fn;}};
  const surface={classList:{toggle(k,v){if(v)classes.add(k);else classes.delete(k);},contains:k=>classes.has(k)}};
  const old=global.document;
  global.document={getElementById:()=>button,addEventListener:(k,fn)=>{listeners[k]=fn;}};
  try{
    const c=T.installFullscreenControls({surface,getPad:()=>pad,setPad:(v,save)=>{pad=v;calls.push([v,save]);},keyboard:()=>({reset:()=>reset++,focusScreen:()=>focus++})});
    c.enter();c.enter();assert.equal(pad,false);assert(c.active());
    listeners.click();assert(classes.has('controls-open'));
    listeners.click();assert(!classes.has('controls-open'));
    c.leave();c.leave();assert.equal(pad,true);assert(!c.active());
    assert.deepEqual(calls,[[false,false],[true,false]]);
    assert(focus>0&&reset>0);
    pad=false;c.enter();c.leave();assert.equal(pad,false);
  }finally{global.document=old;}
});
