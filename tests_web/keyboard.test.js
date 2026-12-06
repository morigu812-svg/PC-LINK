'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {keyPacket,shouldForward,prefersInPageFullscreen,isLocalEditor}=require('../web/keyboard.js');
const event=(key,extra={})=>({key,...extra});
test('iPad and iPad desktop user agent use in-page fullscreen',()=>{
  assert(prefersInPageFullscreen({maxTouchPoints:5,userAgent:'Mozilla/5.0 Macintosh Safari'}));
  assert(prefersInPageFullscreen({maxTouchPoints:0,userAgent:'iPad Safari'}));
  assert(prefersInPageFullscreen({maxTouchPoints:1,userAgent:'Android Chrome'}));
  assert(!prefersInPageFullscreen({maxTouchPoints:0,userAgent:'Macintosh Safari'}));
});
test('both viewers use viewport overlay on touch and clear scroll lock on exit',()=>{
  for(const file of ['app.js','direct.js']){
    const js=fs.readFileSync(path.join(__dirname,'../web',file),'utf8');
    assert.match(js,/if\(!RemoteKeyboard\.prefersInPageFullscreen\(navigator\)&&\w+\.requestFullscreen\)/);
    assert.match(js,/setExpanded\(true\)/);
    assert.match(js,/document\.documentElement\.classList\.toggle\('pc-link-expanded',on\)/);
    assert.match(js,/setExpanded\(false\)/);
  }
});
test('ordinary shifted characters, punctuation and Unicode use text',()=>{
  for(const text of ['A','!','あ','é','🙂',' ']){
    assert.deepEqual(keyPacket(event(text,{shiftKey:true&&text!==' '})),{type:'text',text});
  }
});
test('iPad Command maps to Windows Ctrl or Mac Meta',()=>{
  assert.deepEqual(keyPacket(event('c',{metaKey:true,code:'KeyC'})),{type:'key',key:'c',mods:['Ctrl']});
  assert.deepEqual(keyPacket(event('V',{metaKey:true,shiftKey:true}),{mapping:'meta'}),{type:'key',key:'v',mods:['Shift','Meta']});
  assert.deepEqual(keyPacket(event('a',{ctrlKey:true,metaKey:true})),{type:'key',key:'a',mods:['Ctrl']});
});
test('Escape goes to the PC and modified navigation and function keys work',()=>{
  assert.deepEqual(keyPacket(event('Escape')),{type:'key',key:'Escape',mods:[]});
  assert.deepEqual(keyPacket(event('Tab',{altKey:true})),{type:'key',key:'Tab',mods:['Alt']});
  assert.deepEqual(keyPacket(event('ArrowLeft',{ctrlKey:true,shiftKey:true})),{type:'key',key:'ArrowLeft',mods:['Ctrl','Shift']});
  assert.deepEqual(keyPacket(event('F4',{altKey:true})),{type:'key',key:'F4',mods:['Alt']});
  assert.equal(keyPacket(event('F13')),null);
  assert.deepEqual(keyPacket(event('F13'),{extended:true}),{type:'key',key:'F13',mods:[]});
});
test('old hosts receive only supported shortcuts; new hosts support punctuation',()=>{
  assert.equal(keyPacket(event('?',{ctrlKey:true,shiftKey:true,code:'Slash'})),null);
  assert.deepEqual(keyPacket(event('?',{ctrlKey:true,shiftKey:true,code:'Slash'}),{extended:true}),{type:'key',key:'/',mods:['Ctrl','Shift']});
});
test('composition is local and standalone modifiers do not become stuck',()=>{
  assert.equal(keyPacket(event('Process',{keyCode:229})),null);
  assert.equal(keyPacket(event('a',{isComposing:true})),null);
  assert.equal(keyPacket(event('Control',{ctrlKey:true})),null);
  assert.deepEqual(keyPacket(event('€',{ctrlKey:true,altKey:true,getModifierState:()=>true})),{type:'text',text:'€'});
});
test('capture is scoped to fullscreen connected foreground and not local editors',()=>{
  const good={full:true,enabled:true,ready:true,hidden:false,localEditor:false};
  assert(shouldForward(good));
  for(const [k,v] of Object.entries({full:false,enabled:false,ready:false,hidden:true,localEditor:true}))assert(!shouldForward({...good,[k]:v}));
  assert(isLocalEditor({closest:()=>({})}));
  assert(!isLocalEditor({closest:()=>null}));
});
