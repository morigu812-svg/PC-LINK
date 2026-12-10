'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const source=require('node:fs').readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
test('cursor updates coalesce before layout and use transforms',()=>{
  const el={hidden:false,style:{}};
  let reads=0,callbacks=[];
  const context=vm.createContext({
    $:()=>el,cursor:{x:.5,y:.5},cursorDrawRaf:0,cursorEpoch:0,padVisible:true,mode:'tap',videoReady:true,
    validPoint:()=>true,requestAnimationFrame:fn=>{callbacks.push(fn);return callbacks.length;},cancelAnimationFrame(){},
    videoGeometry:()=>{reads++;return {left:10,top:20,w:100,h:100};},
    screen:{clientLeft:0,clientTop:0,getBoundingClientRect:()=>({left:10,top:20})}
  });
  vm.runInContext(source.slice(source.indexOf('function updateCursor('),source.indexOf('function requestCursor(')),context);
  vm.runInContext(source.slice(source.indexOf('function scheduleCursorDraw('),source.indexOf('function padMove(')),context);
  context.updateCursor({x:.2,y:.2});context.updateCursor({x:.8,y:.7});
  assert.equal(reads,0);assert.equal(callbacks.length,1);
  callbacks[0]();assert.equal(reads,1);
  assert.equal(el.style.transform,'translate3d(78px,69px,0)');
  context.videoReady=false;context.drawCursor();
  assert.equal(el.hidden,true);assert.equal(reads,1);
});
