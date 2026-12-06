'use strict';
const $=id=>document.getElementById(id);
const screen=$('screen'),image=$('desktopImage'),surface=$('remoteSurface'),padArea=$('padArea');
let id=null,generation=0,authenticated=false,wanted=true,connecting=false,retry=null,ready=false,frameUrl=null;
let queue=[],sending=false,seq=0,revision=0,lastCommand=0,cursor={x:.5,y:.5};
let mode='tap',padVisible=true,manual=false,size=100,contact=null,padSurface=null,holdTimer=null;
let audioSupported=false,audioOn=false,audioEpoch=0,context=null,gain=null,audioNext=0,audioSources=new Set();
let keyboardForwarder=null,keyboardExtended=false,remotePlatform='',fullscreenControls=null;
let directHoldTimer=null;
const clamp=v=>Math.max(0,Math.min(1,v));
const valid=p=>p&&Number.isFinite(p.x)&&Number.isFinite(p.y)&&p.x>=0&&p.x<=1&&p.y>=0&&p.y<=1;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function note(text,error=false){$('inputStatus').textContent=text;$('inputStatus').classList.toggle('input-warning',error);}
function say(text){$('status').textContent=text;}
function live(g){return g===generation;}
function pref(key,value){try{localStorage.setItem('direct-'+key,String(value));}catch{}}
function read(key,fallback){try{return localStorage.getItem('direct-'+key)??fallback;}catch{return fallback;}}
async function request(path,{body,session=id,ms=8000,raw=false,keepalive=false}={}){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),ms);
  const headers={};
  if(session)headers['X-PC-Link-Session']=session;
  if(body!==undefined){headers['Content-Type']='application/json';headers['X-PC-Link']='1';}
  try{
    const response=await fetch(path,{method:body===undefined?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body),credentials:'same-origin',cache:'no-store',signal:controller.signal,keepalive});
    if(!response.ok){
      const data=await response.json().catch(()=>({}));
      throw Object.assign(new Error(data.code||('HTTP '+response.status)),{code:data.code,status:response.status});
    }
    return raw?await response.blob():await response.json();
  }finally{clearTimeout(timer);}
}
function renderAuth(){
  $('loginForm').hidden=authenticated;$('logout').hidden=!authenticated;
  $('connect').hidden=!authenticated||!!id;$('connect').disabled=connecting;
  $('cancel').hidden=!authenticated||(!connecting&&!retry);
}
function setReady(value){
  ready=value;$('connectionDot').classList.toggle('online',value);
  $('screenPlaceholder').hidden=value;
  for(const el of document.querySelectorAll('[data-mode],[data-key],[data-mod],#padLeft,#padRight,#textForm input,#textForm button'))el.disabled=!value;
  $('audioToggle').disabled=!value||!audioSupported;
  padArea.setAttribute('aria-disabled',String(!value));drawCursor();keyboardForwarder?.update();
}
function schedule(){
  if(!authenticated||!wanted||document.hidden)return;
  clearTimeout(retry);retry=setTimeout(()=>{retry=null;connect();},2500);renderAuth();
}
function end(message='切断しました。',again=false){
  const previous=id;generation++;id=null;clearTimeout(retry);retry=null;connecting=false;
  queue=[];sending=false;seq=0;revision=0;lastCommand=0;resetGesture(false);stopAudio(false);setReady(false);
  if(frameUrl)URL.revokeObjectURL(frameUrl);frameUrl=null;image.removeAttribute('src');image.hidden=true;
  if(previous)request('/direct/stop',{body:{},session:previous,ms:3500,keepalive:true}).catch(()=>{});
  setExpanded(false);if(document.fullscreenElement)Promise.resolve(document.exitFullscreen?.()).catch(()=>{});
  $('workspace').hidden=true;$('pair').hidden=false;keyboardExtended=false;remotePlatform='';keyboardForwarder?.reset();renderAuth();say(message);
  if(again)schedule();
}
async function connect(){
  if(connecting||id||!authenticated||!wanted||document.hidden)return;
  connecting=true;renderAuth();say('自宅PCに接続しています…');const g=++generation;
  try{
    const data=await request('/direct/start',{body:{},session:null,ms:15000});
    if(!live(g)){if(data.id)request('/direct/stop',{body:{},session:data.id,keepalive:true}).catch(()=>{});return;}
    if(typeof data.id!=='string'||!data.id)throw Error('invalid session');
    id=data.id;audioSupported=data.audio===true;keyboardExtended=data.keyboardExtended===true;remotePlatform=typeof data.platform==='string'?data.platform:'';cursor=valid(data.cursor)?data.cursor:{x:.5,y:.5};
    connecting=false;queue=[];seq=0;revision=0;lastCommand=performance.now();
    $('pair').hidden=true;$('workspace').hidden=false;$('sessionStatus').textContent='直接HTTPS · 接続済み';
    setReady(false);renderAuth();note('画面を取得しています…');
    $('audioStatus').textContent=audioSupported?'音声はオフ':'このPCでは音声非対応です';
    frames(g);heartbeat(g);
  }catch(e){
    if(!live(g))return;
    connecting=false;
    if(e.status===401){authenticated=false;renderAuth();say('本人認証が必要です。');return;}
    say(e.code==='BUSY'?'前の接続の終了を待っています…':'PCに接続できません。再試行します。');schedule();
  }
}
async function frames(g){
  let count=0,bytes=0,base=performance.now();
  try{
    while(live(g)&&id){
      const blob=await request('/direct/frame',{raw:true,ms:10000});
      if(!live(g))return;
      if(blob.type!=='image/jpeg'||blob.size>8*1024*1024)throw Error('invalid frame');
      const url=URL.createObjectURL(blob),old=frameUrl;frameUrl=url;
      image.hidden=false;image.src=url;
      try{await image.decode();}finally{if(old)URL.revokeObjectURL(old);}
      if(!live(g))return;
      if(!image.naturalWidth||!image.naturalHeight)throw Error('empty frame');
      surface.style.setProperty('--display-ratio',image.naturalWidth+' / '+image.naturalHeight);
      if(!ready){setReady(true);note('操作通信：直接HTTPS');enqueue({type:'quality',profile:$('quality').value});enqueue({type:'fps',value:$('fpsLimit').value==='auto'?'auto':Number($('fpsLimit').value)});}
      drawCursor();count++;bytes+=blob.size;
      const now=performance.now(),elapsed=(now-base)/1000;
      if(elapsed>=2){
        $('streamStats').textContent=image.naturalWidth+'×'+image.naturalHeight+' · '+(count/elapsed).toFixed(1)+' fps · '+(bytes*8/elapsed/1e6).toFixed(1)+' Mbps';
        count=bytes=0;base=now;
      }
    }
  }catch(e){if(live(g))end('映像通信が停止しました。再接続します。',true);}
}
function enqueue(item){
  if(!id||(!ready&&!['quality','fps','ping','release','audio'].includes(item.type)))return false;
  if(queue.length&&item.type==='move'&&queue.at(-1).type==='move')queue[queue.length-1]=item;
  else{
    if(queue.length>=32){
      queue=queue.filter(x=>x.type!=='move'&&x.type!=='ping');
      if(queue.length>=32){end('操作通信が混雑しています。再接続します。',true);return false;}
    }
    queue.push(item);
  }
  revision++;
  if(!sending){sending=true;const g=generation;setTimeout(()=>flush(g),20);}
  return true;
}
async function flush(g){
  if(!live(g)||!id)return;
  try{
    while(live(g)&&id&&queue.length){
      const items=queue.splice(0,16),number=++seq,at=revision;
      const data=await request('/direct/control',{body:{seq:number,items},ms:6500});
      if(!live(g))return;
      if(data.seq!==number||!Array.isArray(data.results)||data.results.length!==items.length)throw Error('invalid acknowledgment');
      const problem=data.results.find(x=>x!=='ok');
      if(problem)note('PC側の入力処理：'+({'os-error':'失敗しました。PCの権限を確認してください。','held':'ドラッグが残っています。操作を復旧してください。','busy':'混雑しています。','invalid':'入力を受け付けませんでした。'}[problem]||problem),true);
      else if(items.some(x=>!['move','ping','release'].includes(x.type)))note('操作通信：PCから応答あり');
      if(at===revision&&!contact&&!pad.points.size&&!directTouch.points.size&&valid(data.cursor)){cursor=data.cursor;drawCursor();}
      lastCommand=performance.now();
    }
  }catch(e){if(live(g))end('操作通信の応答が途切れました。再接続します。',true);}
  finally{if(live(g)){sending=false;if(queue.length){sending=true;setTimeout(()=>flush(g),0);}}}
}
async function heartbeat(g){
  while(live(g)&&id){
    await sleep(2000);
    if(!live(g)||!id)return;
    if(!sending&&performance.now()-lastCommand>1800)enqueue({type:'ping'});
  }
}
function geometry(){return TouchpadGesture.fitVideoRect(image.getBoundingClientRect(),image.naturalWidth,image.naturalHeight);}
function point(x,y,clipped=false){return TouchpadGesture.videoPoint(geometry(),x,y,clipped);}
function drawCursor(){
  const r=geometry(),el=$('remoteCursor');el.hidden=!ready||!r||(!padVisible&&mode!=='trackpad');
  if(el.hidden)return;
  const b=screen.getBoundingClientRect();
  el.style.left=(r.left-b.left-screen.clientLeft+cursor.x*r.w)+'px';el.style.top=(r.top-b.top-screen.clientTop+cursor.y*r.h)+'px';
}
function move(p){if(!valid(p))return;cursor=p;drawCursor();enqueue({type:'move',...p});}
function click(button,p=cursor){if(valid(p))enqueue({type:'click',button,...p});}
const pad=new TouchpadGesture({
  move:(x,y)=>{const r=geometry();if(r){const k=Number($('sensitivity').value)||1.5;move({x:clamp(cursor.x+x*k/r.w),y:clamp(cursor.y+y*k/r.h)});}},
  click:b=>click(b),down:()=>enqueue({type:'down',...cursor}),up:()=>enqueue({type:'up',...cursor}),
  cancel:()=>enqueue({type:'release'}),scroll:(dx,dy)=>enqueue({type:'scroll',dx,dy})
});
function isFull(){return document.fullscreenElement===surface||document.webkitFullscreenElement===surface||surface.classList.contains('expanded');}
const directTouch=new TouchpadGesture.DirectTouchGesture({
  point:(x,y)=>point(x,y),
  down:(x,y)=>{const p=point(x,y);if(!p)return false;cursor=p;drawCursor();return enqueue({type:'down',...p});},
  move:(x,y)=>move(point(x,y,true)),
  up:(x,y)=>{const p=point(x,y,true);if(p){cursor=p;drawCursor();enqueue({type:'up',...p});}else enqueue({type:'release'});},
  release:()=>enqueue({type:'release'}),
  anchor:(x,y)=>move(point(x,y,true)),
  scroll:(dx,dy)=>enqueue({type:'scroll',dx,dy}),
  click:(b,x,y)=>{const p=point(x,y);if(p){cursor=p;drawCursor();click(b,p);}}
});
function resetGesture(send=true){
  clearTimeout(holdTimer);holdTimer=null;clearTimeout(directHoldTimer);directHoldTimer=null;contacts.clear();
  const directIds=[...directTouch.points.keys()];if(send)directTouch.cancel();else directTouch.reset();
  const active=contact,oldSurface=padSurface,ids=[...pad.points.keys()];
  contact=null;padSurface=null;
  if(send)pad.cancel();else pad.reset();
  if(send&&id)enqueue({type:'release'});
  for(const [el,pid] of [[screen,active?.id],...ids.map(x=>[oldSurface,x]),...directIds.map(x=>[screen,x])]){
    if(el&&typeof pid==='number'&&el.hasPointerCapture?.(pid)){try{el.releasePointerCapture(pid);}catch{}}
  }
  padArea.classList.remove('active');
}
const contacts=new TouchpadGesture.TouchContacts(()=>resetGesture());
function down(e,area){
  if(!ready||!id||e.target.closest?.('button'))return false;
  if(e.pointerType==='mouse'&&e.button!==0&&e.button!==2)return false;
  if(typeof e.pointerId==='number'&&e.isPrimary&&!contacts.ids.size)resetGesture();
  if(area===screen&&e.pointerType==='touch'&&(directTouch.points.size||isFull()&&mode!=='trackpad')){
    if(contact||pad.points.size)return false;
    if(!directTouch.down(e.pointerId,e.clientX,e.clientY,performance.now(),mode))return false;
    e.preventDefault();
    if(typeof e.pointerId==='number'){try{area.setPointerCapture(e.pointerId);}catch{}}
    clearTimeout(directHoldTimer);directHoldTimer=null;
    if(directTouch.points.size===1&&mode==='tap')directHoldTimer=setTimeout(()=>{
      directHoldTimer=null;if(ready&&isFull())directTouch.hold(performance.now());
    },430);
    return true;
  }
  if(directTouch.points.size)return false;
  const relative=area===padArea||mode==='trackpad';
  if(relative){
    if(contact||(padSurface&&padSurface!==area))return false;
    if(e.pointerType==='mouse'&&e.button===2){click('right');return false;}
    e.preventDefault();padSurface=area;
    pad.down(e.pointerId,e.clientX,e.clientY,performance.now());padArea.classList.add('active');
    clearTimeout(holdTimer);holdTimer=null;
    if(pad.points.size===1&&!pad.multi)holdTimer=setTimeout(()=>pad.hold(performance.now()),430);
  }else{
    if(contact||pad.points.size)return false;
    const p=point(e.clientX,e.clientY);if(!p)return false;
    e.preventDefault();cursor=p;drawCursor();
    contact={id:e.pointerId,x:e.clientX,y:e.clientY,lastY:e.clientY,moved:false,right:e.button===2||mode==='right',drag:false,mouse:e.pointerType==='mouse'};
    if(e.pointerType==='mouse'||mode==='drag'&&!contact.right){
      contact.drag=enqueue({type:'down',button:contact.right?'right':'left',...p});
      if(!contact.drag){contact=null;return false;}
    }
  }
  if(typeof e.pointerId==='number'){try{area.setPointerCapture(e.pointerId);}catch{}}
  return true;
}
function motion(e){
  if(!ready)return;
  if(directTouch.points.has(e.pointerId)){e.preventDefault();directTouch.move(e.pointerId,e.clientX,e.clientY);return;}
  if(pad.points.has(e.pointerId)){
    if(e.pointerType==='mouse'&&!e.buttons){resetGesture();return;}
    e.preventDefault();pad.move(e.pointerId,e.clientX,e.clientY);return;
  }
  if(contact?.id!==e.pointerId)return;
  if(e.pointerType==='mouse'&&!e.buttons){resetGesture();return;}
  e.preventDefault();
  if(Math.hypot(e.clientX-contact.x,e.clientY-contact.y)>7)contact.moved=true;
  if(contact.drag){const p=point(e.clientX,e.clientY,true);if(p)move(p);}
  else if(mode==='scroll'){
    const delta=e.clientY-contact.lastY;
    if(Math.abs(delta)>12){enqueue({type:'scroll',dx:0,dy:Math.max(-5,Math.min(5,Math.round(delta/20)||Math.sign(delta)))});contact.lastY=e.clientY;}
  }
}
function up(e){
  if(directTouch.points.has(e.pointerId)){
    clearTimeout(directHoldTimer);directHoldTimer=null;e.preventDefault();
    directTouch.up(e.pointerId,e.clientX,e.clientY,performance.now());return;
  }
  if(pad.points.has(e.pointerId)){
    clearTimeout(holdTimer);holdTimer=null;e.preventDefault();
    pad.up(e.pointerId,e.clientX,e.clientY,performance.now());
    if(!pad.points.size){padSurface=null;padArea.classList.remove('active');}
    return;
  }
  if(contact?.id!==e.pointerId)return;
  const old=contact;contact=null;e.preventDefault();
  const p=point(e.clientX,e.clientY,old.drag);
  if(old.drag){if(p){cursor=p;drawCursor();enqueue({type:'up',...p});}else enqueue({type:'release'});}
  else if(!old.moved&&mode!=='scroll'&&p){cursor=p;drawCursor();click(old.right?'right':'left',p);}
}
function cancelPointer(e){if(directTouch.points.has(e.pointerId)||contact?.id===e.pointerId||pad.points.has(e.pointerId))resetGesture();}
const nativeTouch='ontouchstart' in window;
const pointerOnly=fn=>e=>{if(!(nativeTouch&&(e.pointerType==='touch'||e.sourceCapabilities?.firesTouchEvents)))fn(e);};
for(const area of [screen,padArea]){
  area.addEventListener('pointerdown',pointerOnly(e=>down(e,area)));
  area.addEventListener('lostpointercapture',pointerOnly(cancelPointer));
  area.addEventListener('contextmenu',e=>e.preventDefault());
  area.addEventListener('wheel',e=>{
    if(!ready)return;const p=area===screen?point(e.clientX,e.clientY):cursor;if(!p)return;
    e.preventDefault();move(p);const d=v=>v?-Math.max(-5,Math.min(5,Math.round(v/50)||Math.sign(v))):0;
    enqueue({type:'scroll',dx:d(e.deltaX),dy:d(e.deltaY)});
  },{passive:false});
}
window.addEventListener('pointermove',pointerOnly(motion),true);
window.addEventListener('pointerup',pointerOnly(up),true);
setInterval(()=>{if(contact?.mouse&&contact.drag&&ready)enqueue({type:'hold'});},2000);
window.addEventListener('pointercancel',pointerOnly(cancelPointer),true);
screen.addEventListener('pointermove',pointerOnly(e=>{if(ready&&e.pointerType==='mouse'&&!e.buttons&&!contact&&!pad.points.size&&!directTouch.points.size)move(point(e.clientX,e.clientY));}));
if(nativeTouch){
  const list=t=>Array.from(t||[]),tid=t=>'touch:'+t.identifier,ids=t=>list(t).map(tid);
  const adapt=(e,t)=>({pointerId:tid(t),pointerType:'touch',button:0,buttons:1,clientX:t.clientX,clientY:t.clientY,target:t.target||e.target,preventDefault:()=>e.preventDefault()});
  for(const area of [screen,padArea])area.addEventListener('touchstart',e=>{
    if(!ready||e.target.closest?.('button'))return;
    const changed=list(e.changedTouches).filter(t=>area.contains(t.target||e.target));if(!changed.length)return;
    contacts.begin(ids(e.touches),ids(changed));e.preventDefault();
    for(const t of changed)if(down(adapt(e,t),area))contacts.add(tid(t));
  },{passive:false});
  window.addEventListener('touchmove',e=>{
    if(!contacts.ids.size||!contacts.reconcile(ids(e.touches)))return;
    for(const t of list(e.changedTouches))if(contacts.has(tid(t)))motion(adapt(e,t));
  },{capture:true,passive:false});
  window.addEventListener('touchend',e=>{
    const ended=list(e.changedTouches).filter(t=>contacts.has(tid(t)));
    if(!contacts.ids.size||!contacts.reconcile(ids(e.touches),ids(ended)))return;
    for(const t of ended){up(adapt(e,t));contacts.remove(tid(t));}
    if(!contacts.ids.size&&(contact||pad.points.size||directTouch.points.size))resetGesture();
  },{capture:true,passive:false});
  window.addEventListener('touchcancel',e=>{if(contacts.ids.size)resetGesture();},{capture:true,passive:false});
}
window.addEventListener('blur',()=>resetGesture());
function chooseMode(m){resetGesture();mode=m;document.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===m)));drawCursor();}
document.querySelectorAll('[data-mode]').forEach(b=>b.addEventListener('click',()=>chooseMode(b.dataset.mode)));
function showPad(value,save=true){resetGesture();padVisible=value;$('dedicatedPad').hidden=!value;surface.classList.toggle('has-pad',value);for(const k of ['togglePad','togglePadFull']){$(k).textContent=value?'パッドを隠す':'パッドを表示';$(k).setAttribute('aria-expanded',String(value));}if(save)pref('pad',value);drawCursor();}
for(const k of ['togglePad','togglePadFull'])$(k).addEventListener('click',()=>showPad(!padVisible,!fullscreenControls?.active()));$('hidePad').addEventListener('click',()=>showPad(false,!fullscreenControls?.active()));
for(const [k,b] of [['padLeft','left'],['padRight','right']])$(k).addEventListener('click',()=>{resetGesture();click(b);});
$('recoverInput').addEventListener('click',()=>{if(!id)return;resetGesture();chooseMode('tap');note('操作状態をリセットしました。');});
$('reloadPage').addEventListener('click',()=>window.location.reload());
function applySize(n,m){resetGesture();size=TouchpadGesture.displaySize(n);manual=m;surface.classList.toggle('manual-display',m);surface.style.setProperty('--display-size',size+'%');$('displaySize').value=String(size);$('displaySizeValue').textContent=m?size+'%':'自動';$('sizeAuto').setAttribute('aria-pressed',String(!m));pref('size',m?size:'auto');drawCursor();}
$('displaySize').addEventListener('input',()=>applySize($('displaySize').value,true));
$('sizeSmaller').addEventListener('click',()=>applySize(size-5,true));$('sizeLarger').addEventListener('click',()=>applySize(size+5,true));$('sizeAuto').addEventListener('click',()=>applySize(100,false));
function setExpanded(on){surface.classList.toggle('expanded',on);document.documentElement.classList.toggle('pc-link-expanded',on);if(on)fullscreenControls?.enter();else fullscreenControls?.leave();drawCursor();keyboardForwarder?.update();}
async function exitFull(){resetGesture();if(document.fullscreenElement){try{await document.exitFullscreen();}catch{}}setExpanded(false);}
$('exitFull').addEventListener('click',exitFull);$('fullscreen').addEventListener('click',async()=>{if(document.fullscreenElement||surface.classList.contains('expanded')){await exitFull();return;}resetGesture();fullscreenControls?.enter();if(!RemoteKeyboard.prefersInPageFullscreen(navigator)&&surface.requestFullscreen){try{await surface.requestFullscreen();keyboardForwarder?.update();return;}catch{}}setExpanded(true);});
document.addEventListener('fullscreenchange',()=>{resetGesture();drawCursor();});window.addEventListener('resize',drawCursor);if(typeof ResizeObserver!=='undefined')new ResizeObserver(drawCursor).observe(screen);
const mods=new Set();
document.querySelectorAll('[data-mod]').forEach(b=>b.addEventListener('click',()=>{const k=b.dataset.mod;mods.has(k)?mods.delete(k):mods.add(k);b.setAttribute('aria-pressed',String(mods.has(k)));}));
function key(k){enqueue({type:'key',key:k,mods:[...mods]});mods.clear();document.querySelectorAll('[data-mod]').forEach(b=>b.setAttribute('aria-pressed','false'));}
document.querySelectorAll('[data-key]').forEach(b=>b.addEventListener('click',()=>key(b.dataset.key)));
$('textForm').addEventListener('submit',e=>{e.preventDefault();const text=$('text').value;if(text&&enqueue({type:'text',text}))$('text').value='';});
keyboardForwarder=RemoteKeyboard.install({
  surface,screen,canSend:()=>authenticated&&!!id&&ready&&!$('workspace').hidden,
  send:enqueue,extended:()=>keyboardExtended,hostPlatform:()=>remotePlatform,
  report:message=>note(message,true)
});
fullscreenControls=TouchpadGesture.installFullscreenControls({surface,getPad:()=>padVisible,setPad:showPad,keyboard:()=>keyboardForwarder});
$('quality').addEventListener('change',()=>{pref('quality',$('quality').value);enqueue({type:'quality',profile:$('quality').value});});
$('fpsLimit').addEventListener('change',()=>{pref('fps',$('fpsLimit').value);enqueue({type:'fps',value:$('fpsLimit').value==='auto'?'auto':Number($('fpsLimit').value)});});
function audioLabel(text){$('audioToggle').textContent=audioOn?'音声をオフ':'音声をオン';$('audioToggle').setAttribute('aria-pressed',String(audioOn));$('audioStatus').textContent=text;}
function stopAudio(send=true){
  audioEpoch++;audioOn=false;for(const s of audioSources){try{s.stop();}catch{}}audioSources.clear();audioNext=0;
  if(context)context.suspend().catch(()=>{});
  if(send&&id)enqueue({type:'audio',enabled:false});audioLabel('音声はオフ');
}
async function audioLoop(g,epoch){
  try{
    while(live(g)&&id&&audioOn&&epoch===audioEpoch){
      const blob=await request('/direct/audio',{raw:true,ms:5000});
      if(!live(g)||!audioOn||epoch!==audioEpoch)return;
      const pcm=new DataView(await blob.arrayBuffer());
      if(!live(g)||!audioOn||epoch!==audioEpoch)return;
      if(pcm.byteLength!==19200)throw Error('audio format');
      const buffer=context.createBuffer(2,4800,48000);
      for(let c=0;c<2;c++){const out=buffer.getChannelData(c);for(let i=0;i<4800;i++)out[i]=pcm.getInt16((i*2+c)*2,true)/32768;}
      const now=context.currentTime;
      if(audioNext>now+.3){continue;}
      const source=context.createBufferSource();source.buffer=buffer;source.connect(gain);audioSources.add(source);source.onended=()=>audioSources.delete(source);
      audioNext=Math.max(now+.03,audioNext);source.start(audioNext);audioNext+=.1;audioLabel('PC音声を受信中');
    }
  }catch(e){if(live(g)&&epoch===audioEpoch){stopAudio();audioLabel('PC音声を取得できませんでした。');}}
}
$('audioToggle').addEventListener('click',async()=>{
  if(audioOn){stopAudio();return;}
  if(!ready||!audioSupported)return;
  const g=generation,epoch=++audioEpoch;
  try{
    if(!context){const AC=window.AudioContext||window.webkitAudioContext;if(!AC)throw Error('unsupported');context=new AC();gain=context.createGain();gain.connect(context.destination);}
    await context.resume();if(!live(g)||epoch!==audioEpoch)return;
    gain.gain.value=Number($('audioVolume').value)/100;audioOn=true;audioLabel('音声を開始しています…');
    if(!enqueue({type:'audio',enabled:true})){stopAudio();return;}
    // Wait for the serialized enable request before requesting PCM.
    for(let i=0;i<100&&sending&&live(g)&&epoch===audioEpoch;i++)await sleep(50);
    if(live(g)&&audioOn&&epoch===audioEpoch)audioLoop(g,epoch);
  }catch{stopAudio();audioLabel('音声を再生できません。');}
});
$('audioVolume').addEventListener('input',()=>{if(gain)gain.gain.value=Number($('audioVolume').value)/100;});
$('loginForm').addEventListener('submit',async e=>{
  e.preventDefault();$('loginButton').disabled=true;
  try{await request('/auth/login',{body:{password:$('password').value},session:null});$('password').value='';authenticated=true;wanted=true;renderAuth();connect();}
  catch(e){say(e.status===429?'認証回数が上限に達しました。1分後に再試行してください。':'本人認証できませんでした。');}
  finally{$('loginButton').disabled=false;}
});
$('logout').addEventListener('click',async()=>{wanted=false;end();authenticated=false;renderAuth();try{await request('/auth/logout',{body:{},session:null});say('ログアウトしました。');}catch{say('ログアウトの確認ができませんでした。');}});
$('disconnect').addEventListener('click',()=>{wanted=false;end();});
$('cancel').addEventListener('click',()=>{wanted=false;end('自動接続を中止しました。');});
$('connect').addEventListener('click',()=>{wanted=true;connect();});
document.addEventListener('visibilitychange',()=>{if(document.hidden)end('画面を離れたため共有を停止しました。');else if(authenticated&&wanted)connect();});
window.addEventListener('pagehide',()=>end());
(async()=>{
  showPad(read('pad','true')!=='false');const n=read('size','auto');applySize(n==='auto'?100:n,n!=='auto');
  const q=read('quality','balanced');if(['smooth','balanced','detail'].includes(q))$('quality').value=q;
  const fps=read('fps','auto');if(fps==='auto'||/^(?:[12][05]|30|5)$/.test(fps))$('fpsLimit').value=fps;
  setReady(false);
  try{const data=await request('/auth/status',{session:null});authenticated=data.authenticated===true;renderAuth();if(authenticated)connect();else say('本人用パスワードを入力してください。');}
  catch{say('PCのHTTPSサーバーに接続できません。');}
})();

