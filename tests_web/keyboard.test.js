'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {keyPacket,realtimeKeyPacket,shouldForward,prefersInPageFullscreen,isLocalEditor}=require('../web/keyboard.js');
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
test('PC IME mode forwards roman keys, space and conversion keys immediately',()=>{
  assert.deepEqual(realtimeKeyPacket(event('n',{code:'KeyN'})),{type:'key',key:'n',mods:[]});
  assert.deepEqual(realtimeKeyPacket(event('A',{code:'KeyA',shiftKey:true})),{type:'key',key:'a',mods:['Shift']});
  assert.deepEqual(realtimeKeyPacket(event(' ',{code:'Space'})),{type:'key',key:' ',mods:[]});
  assert.deepEqual(realtimeKeyPacket(event('Backspace',{code:'Backspace'})),{type:'key',key:'Backspace',mods:[]});
  assert.deepEqual(realtimeKeyPacket(event('Enter',{code:'Enter'})),{type:'key',key:'Enter',mods:[]});
  assert.deepEqual(realtimeKeyPacket(event('あ',{code:'KeyA'})),{type:'text',text:'あ'});
  assert.equal(realtimeKeyPacket(event('Process',{keyCode:229,code:'KeyA'})),null);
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

const {NativeIme,isLanguageSwitch,isKanaKey}=require('../web/keyboard.js');
function imeSetup(){
  const field={value:'',classList:{toggle(){}}},sent=[],jobs=new Map();let now=0,seq=0,active=true;
  const ime=new NativeIme({field,active:()=>active,send:p=>{sent.push(p);return true;},schedule:fn=>{jobs.set(++seq,fn);return seq;},cancel:id=>jobs.delete(id),clock:()=>now});
  function tick(ms=0){now+=ms;for(const [id,fn] of [...jobs]){jobs.delete(id);fn();}}
  return {field,sent,ime,tick,setActive:v=>{active=v;}};
}
test('iPad IME keeps preedit local and sends only one confirmed Japanese string',()=>{
  const {ime,field,sent,tick}=imeSetup();
  ime.start();field.value='にほんご';ime.input({isComposing:true});tick(20);
  assert(ime.holdsKey(event(' ')));assert(ime.holdsKey(event('ArrowDown')));
  assert.deepEqual(sent,[]);
  field.value='日本語';ime.input({isComposing:true});ime.end({data:'日本語'});
  ime.input({isComposing:false});tick();
  assert.deepEqual(sent,[{type:'text',text:'日本語',committed:true}]);
  assert.equal(field.value,'');assert(ime.suppressConfirm(event('Enter')));
  tick(100);assert(!ime.suppressConfirm(event('Enter')));
});
test('switching languages naturally changes the committed input',()=>{
  const {ime,field,sent,tick}=imeSetup();
  field.value='hello';ime.input({});tick();
  ime.start();field.value='かな';ime.end({data:'かな'});tick();
  field.value=' ';ime.input({});tick();
  assert.deepEqual(sent.map(p=>p.text),['hello','かな',' ']);
});
test('language switch keys are reserved for iPad native input',()=>{
  assert(isLanguageSwitch(event(' ',{ctrlKey:true,code:'Space'})));
  assert(isLanguageSwitch(event('KanaMode')));assert(isLanguageSwitch(event('Eisu')));
  assert(isLanguageSwitch(event('Unidentified',{code:'Lang1'})));
  assert(isLanguageSwitch(event('Globe')));assert(isLanguageSwitch(event('CapsLock')));
  assert(!isLanguageSwitch(event(' ')));assert(!isLanguageSwitch(event('c',{ctrlKey:true})));
  assert(!isLanguageSwitch(event(' ',{metaKey:true})));
});
test('kana hardware keys can independently enable the Windows IME',()=>{
  for(const key of ['KanaMode','Hiragana','HiraganaKatakana'])assert(isKanaKey(event(key)));
  assert(isKanaKey(event('Unidentified',{code:'Lang1'})));
  assert(isKanaKey(event('かな',{code:'Lang1'})));
  assert(isKanaKey(event('Lang1')));
  for(const key of ['Eisu','Globe','CapsLock',' '])assert(!isKanaKey(event(key)));
});
test('cancelled composition and disconnected field cannot send unconfirmed text',()=>{
  const {ime,field,sent,tick,setActive}=imeSetup();
  ime.start();field.value='未確定';ime.end({data:''});tick();
  assert.deepEqual(sent,[]);
  ime.start();field.value='変換中';ime.clear();ime.end({data:'変換中'});tick();
  assert.deepEqual(sent,[]);
  field.value='old';ime.input({});setActive(false);tick();assert.deepEqual(sent,[]);
});
test('committed text is sent before subsequent remote shortcut and split safely',()=>{
  const {ime,field,sent,tick}=imeSetup();
  field.value='😀'.repeat(251);ime.input({});assert(ime.flush());tick();
  assert.equal(sent.length,2);assert.equal(Array.from(sent[0].text).length,250);assert.equal(sent[1].text,'😀');
});
test('both viewer pages provide a real editable native input field',()=>{
  for(const file of ['index.html','direct.html']){
    const html=fs.readFileSync(path.join(__dirname,'../web',file),'utf8');
    assert.match(html,/<textarea id="nativeKeyboardInput"[^>]+>/);
    assert.match(html,/<select id="inputRoute"[^>]*>/);
    assert.match(html,/<option value="language">/);
  }
});

test('compositionend data wins over stale preedit and late final input is not duplicated',()=>{
  const {ime,field,sent,tick}=imeSetup();
  ime.start();field.value='にほん';ime.end({data:'日本'});tick();
  assert.deepEqual(sent.map(p=>p.text),['日本']);
  field.value='日本';ime.input({inputType:'insertFromComposition'});tick();
  assert.deepEqual(sent.map(p=>p.text),['日本']);
  ime.start();field.value='日本';ime.end({data:'日本'});tick();
  assert.deepEqual(sent.map(p=>p.text),['日本','日本']);
});

