'use strict';
const $=id=>document.getElementById(id);
const status=$('status'),video=$('video'),screen=$('screen');
let ws=null,pc=null,dc=null,generation=0,mode='tap',pointer=null,mods=new Set(),lastMove=0,timeout=null,offerSent=false;
let busy=false,videoReady=false,channelReady=false,ready=false;
let activeTransport='websocket',pollId=null,pollAbort=null;
const transportSelector=$('transport');
try{if(localStorage.getItem('pc-link-transport')==='https')transportSelector.value='https';}catch{}
const transportLabel=()=>activeTransport==='https'?'HTTPS':'WebSocket';
let authenticated=false,configured=false,autoWanted=true,retryTimer=null,retryDelay=2,initializing=false,authGeneration=0,authBusy=false,stallTimer=null;
function setInputEnabled(on){
  document.querySelectorAll('#workspace .toolbar button:not(#fullscreen),#workspace .keyboard button,#workspace .keyboard input').forEach(el=>{el.disabled=!on;});
}
const say=s=>{status.textContent=s;};
const wsUrl=()=> (location.protocol==='https:'?'wss:':'ws:')+'//'+location.host+'/ws';
function showAuth(){
  $('loginForm').hidden=authenticated||!configured;
  $('loginButton').disabled=authBusy;
  $('connect').hidden=!authenticated;
  $('logout').hidden=!authenticated;
  $('logout').disabled=authBusy;
  $('setupHelp').hidden=configured;
  $('refreshStatus').hidden=authenticated||authBusy;
  $('connect').disabled=busy||!authenticated;
  $('cancelConnect').hidden=!authenticated||(!busy&&!retryTimer);
}
function setBusy(value){busy=value;showAuth();}
async function api(path,options={},ms=90000){
  const c=new AbortController();
  const timer=setTimeout(()=>c.abort(),ms);
  try{
    const r=await fetch(path,{cache:'no-store',credentials:'same-origin',...options,signal:c.signal});
    let data;
    try{data=await r.json();}catch{throw Object.assign(new Error('サーバー応答が不正です [HTTP '+r.status+']'),{status:r.status});}
    if(!r.ok)throw Object.assign(new Error(data?.message||('HTTP '+r.status)),{status:r.status,code:data?.code});
    return data;
  }finally{clearTimeout(timer);}
}
function pollPost(path,data,options={},ms=20000){
  return api('/signal/poll/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),...options},ms);
}
async function signal(d){
  if(activeTransport==='https'){
    if(!pollId)throw new Error('HTTPS接続が切断されました。');
    await pollPost('send',{...d,id:pollId});
    return;
  }
  if(ws?.readyState!==WebSocket.OPEN)throw new Error('シグナリング通信が切断されました。');
  ws.send(JSON.stringify(d));
}
function leavePoll(id){
  if(!id)return;
  fetch('/signal/poll/leave',{method:'POST',credentials:'same-origin',cache:'no-store',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({id}),keepalive:true}).catch(()=>{});
}
function send(d){
  if(dc?.readyState!=='open'||(!videoReady&&d.type!=='release'&&d.type!=='up'))return false;
  if(dc.bufferedAmount>65536&&d.type!=='release'&&d.type!=='up')return false;
  try{dc.send(JSON.stringify(d));return true;}catch{return false;}
}
function release(){if(pointer?.drag)send({type:'release'});pointer=null;}
function current(g){return g===generation;}
function markReady(g){
  if(!current(g)||!channelReady||!videoReady)return;
  clearTimeout(stallTimer);
  $('sessionStatus').textContent='接続済み · '+transportLabel();
  $('connectionDot').classList.add('online');
  setInputEnabled(true);
  if(!ready){
    ready=true;retryDelay=2;clearTimeout(timeout);
    timeout=setTimeout(()=>{if(current(g))finish('接続時間の上限に達しました。再接続します。',true);},30*60*1000);
  }
}
function scheduleRetry(){
  if(!authenticated||!autoWanted||document.hidden)return;
  clearTimeout(retryTimer);
  const delay=retryDelay;
  retryDelay=Math.min(retryDelay*2,15);
  retryTimer=setTimeout(()=>{retryTimer=null;showAuth();connect();},delay*1000);
  showAuth();
}
function finish(message='切断しました。',retry=false){
  generation++;clearTimeout(timeout);clearTimeout(retryTimer);clearTimeout(stallTimer);retryTimer=null;
  release();offerSent=false;setInputEnabled(false);
  videoReady=false;channelReady=false;ready=false;
  const oldWs=ws,oldPc=pc,oldDc=dc,oldPoll=pollId;ws=pc=dc=null;pollId=null;
  if(pollAbort)pollAbort.abort();pollAbort=null;
  leavePoll(oldPoll);
  if(oldWs?.readyState===WebSocket.OPEN){try{oldWs.send(JSON.stringify({type:'leave'}));}catch{}}
  try{oldWs?.close();}catch{}try{oldDc?.close();}catch{}try{oldPc?.close();}catch{}
  video.srcObject=null;screen.classList.remove('expanded');
  if(document.fullscreenElement)Promise.resolve(document.exitFullscreen?.()).catch(()=>{});
  $('workspace').hidden=true;$('pair').hidden=false;
  $('screenPlaceholder').hidden=false;$('playVideo').hidden=true;$('connectionDot').classList.remove('online');
  mods.clear();document.querySelectorAll('[data-mod]').forEach(b=>b.setAttribute('aria-pressed','false'));
  setMode('tap');setBusy(false);say(message);
  if(retry)scheduleRetry();
}
function ensureGathered(conn){
  return new Promise((resolve,reject)=>{
    if(conn.iceGatheringState==='complete'){resolve();return;}
    const done=()=>{clearTimeout(timer);conn.removeEventListener('icegatheringstatechange',check);};
    const check=()=>{if(conn.iceGatheringState==='complete'){done();resolve();}};
    const timer=setTimeout(()=>{done();reject(new Error('接続候補の取得に失敗しました。'));},20000);
    conn.addEventListener('icegatheringstatechange',check);check();
  });
}
async function startRtc(g){
  const config=await api('/config',{},20000);if(!current(g))return;
  const conn=new RTCPeerConnection({iceServers:config.iceServers});pc=conn;
  conn.addTransceiver('video',{direction:'recvonly'});
  dc=conn.createDataChannel('control',{ordered:true});
  dc.onopen=()=>{if(current(g)){channelReady=true;markReady(g);}};
  dc.onclose=()=>{if(current(g))finish('操作接続が切断されました。再接続します。',true);};
  dc.onerror=()=>{if(current(g))finish('操作通信でエラーが発生しました。',true);};
  conn.ontrack=e=>{
    if(!current(g))return;
    e.track.addEventListener('ended',()=>{if(current(g))finish('PCの映像が停止しました。',true);},{once:true});
    video.srcObject=e.streams[0]||new MediaStream([e.track]);
    video.play().catch(()=>{if(current(g)){$('sessionStatus').textContent='映像の再生ボタンを押してください。';$('playVideo').hidden=false;}});
  };
  conn.onconnectionstatechange=()=>{if(current(g)&&['failed','disconnected','closed'].includes(conn.connectionState))finish('端末間の通信が切断されました。',true);};
  await conn.setLocalDescription(await conn.createOffer());await ensureGathered(conn);
  if(!current(g))return;offerSent=true;await signal({type:'offer',sdp:conn.localDescription.sdp});
}
function handleSignalError(e,g){
  if(!current(g))return;
  if(e.status===401||e.code==='AUTH_REQUIRED'){authenticated=false;finish('本人認証が必要です。');}
  else if(e.code==='NOT_CONFIGURED'){configured=false;authenticated=false;finish(e.message);}
  else if(e.status===403){autoWanted=false;finish('接続が許可されていません [HTTP 403]。');}
  else finish(e.code==='HOST_OFFLINE'?'PCアプリの起動を待っています…':(e.message||'接続に失敗しました。'),true);
}
async function handleSignal(d,g){
  if(!current(g))return;
  if(d.type==='approved'&&!pc&&$('workspace').hidden){
    $('pair').hidden=true;$('workspace').hidden=false;
    $('sessionStatus').textContent='PCの画面に接続しています… · '+transportLabel();
    clearTimeout(timeout);timeout=setTimeout(()=>{if(current(g))finish('映像・操作通信の接続に失敗しました [WebRTC]。',true);},60000);
    await startRtc(g);
  }else if(d.type==='answer'&&offerSent&&pc){
    await pc.setRemoteDescription({type:'answer',sdp:d.sdp});
  }else if(d.type==='error'){
    handleSignalError(d,g);
  }else if(d.type==='ended'){
    finish(d.reason||'接続終了。再接続します。',true);
  }
}
async function startPoll(g){
  let id=null;
  try{
    const joined=await pollPost('join',{}, {},25000);
    id=joined.id;
    if(typeof id!=='string'||!id)throw new Error('HTTPS接続IDが無効です。');
    if(!current(g)){leavePoll(id);return;}
    pollId=id;
    let ack=0;
    while(current(g)&&pollId===id){
      const c=new AbortController();
      pollAbort=c;
      const timer=setTimeout(()=>c.abort(),20000);
      let data;
      try{
        const r=await fetch('/signal/poll/read',{method:'POST',credentials:'same-origin',cache:'no-store',
          headers:{'Content-Type':'application/json'},body:JSON.stringify({id,ack}),signal:c.signal});
        data=await r.json();
        if(!r.ok)throw Object.assign(new Error(data.message||('HTTP '+r.status)),{code:data.code,status:r.status});
      }finally{clearTimeout(timer);if(pollAbort===c)pollAbort=null;}
      if(!current(g))return;
      if(!Array.isArray(data.messages))throw new Error('HTTPS受信データが無効です。');
      for(const item of data.messages){
        if(!current(g))return;
        if(!Number.isInteger(item.seq)||item.seq!==ack+1)throw new Error('HTTPS受信順序が無効です。');
        // The connection setup can await ICE; continue the receive lease meanwhile.
        ack=item.seq;
        if(item.message?.type==='approved'){
          handleSignal(item.message,g).catch(e=>handleSignalError(e,g));
        }else{
          await handleSignal(item.message,g);
        }
      }
      if(data.closed&&current(g)){finish('HTTPS接続が終了しました。',true);return;}
    }
  }catch(e){if(current(g))handleSignalError(e,g);else if(id)leavePoll(id);}
}
function connect(){
  if(busy||!authenticated||!autoWanted||document.hidden)return;
  if(!window.RTCPeerConnection||!window.isSecureContext){say('HTTPS対応ブラウザで開いてください。');return;}
  clearTimeout(retryTimer);retryTimer=null;
  const g=++generation;
  activeTransport=transportSelector.value==='https'?'https':'websocket';
  setBusy(true);say('PCに接続しています… · '+transportLabel());
  if(activeTransport==='https'){
    timeout=setTimeout(()=>{if(current(g))finish('HTTPS接続の応答がありません。',true);},35000);
    startPoll(g);return;
  }
  let opened=false;
  try{ws=new WebSocket(wsUrl());}catch(e){finish('WebSocketを開始できません。',true);return;}
  ws.onopen=()=>{if(!current(g))return;opened=true;clearTimeout(timeout);timeout=setTimeout(()=>{if(current(g))finish('PCからの応答を待っています…',true);},30000);signal({type:'join'}).catch(e=>handleSignalError(e,g));};
  ws.onerror=()=>{if(current(g))finish(opened?'通信が切断されました。':'WebSocket接続に失敗しました。',true);};
  ws.onclose=()=>{if(current(g))finish('接続が終了しました。再接続します。',true);};
  ws.onmessage=e=>{if(!current(g))return;try{handleSignal(JSON.parse(e.data),g).catch(err=>handleSignalError(err,g));}catch(err){handleSignalError(err,g);}};
  timeout=setTimeout(()=>{if(current(g))finish('WebSocketの応答がありません。再試行します。',true);},35000);
}
transportSelector.addEventListener('change',()=>{
  try{localStorage.setItem('pc-link-transport',transportSelector.value);}catch{}
  if(!authenticated)return;
  const shouldConnect=autoWanted;
  finish('通信方式を変更しました。');
  retryDelay=2;
  if(shouldConnect)connect();
});
async function initialize(){
  if(initializing||authBusy)return;
  initializing=true;const g=++authGeneration;
  say('接続状態を確認しています…');
  try{
    const data=await api('/auth/status');
    if(g!==authGeneration)return;
    configured=data.configured===true;authenticated=data.authenticated===true;
    if(!configured&&data.version!==undefined)$('setupHelp').hidden=false;
    showAuth();
    if(!configured)say('初回設定が必要です。Renderで本人用パスワードを設定してください。');
    else if(authenticated){autoWanted=true;connect();}
    else say('最初に本人用パスワードを入力してください。');
  }catch(e){if(g===authGeneration)say('サーバーに接続できません [HTTP]。接続確認を押して再試行してください。');}
  finally{initializing=false;showAuth();}
}
$('loginForm').addEventListener('submit',async e=>{
  e.preventDefault();
  if(authBusy||authenticated)return;
  authBusy=true;showAuth();
  const password=$('password').value;const g=++authGeneration;
  try{
    say('本人認証中…');
    await api('/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password})});
    if(g!==authGeneration)return;
    const confirmed=await api('/auth/status',{},15000);
    if(g!==authGeneration)return;
    if(!confirmed.authenticated)throw new Error('認証Cookieを保存できません。Safariのサイトデータ設定を確認してください。');
    $('password').value='';authenticated=true;configured=true;autoWanted=true;retryDelay=2;showAuth();connect();
  }catch(e){if(g===authGeneration)say(e.message||'認証できませんでした。');}
  finally{authBusy=false;showAuth();}
});
$('logout').addEventListener('click',async()=>{
  if(authBusy)return;
  authBusy=true;const g=++authGeneration;autoWanted=false;authenticated=false;finish('ログアウトしています…');
  try{await api('/auth/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'},15000);if(g===authGeneration)say('ログアウトしました。');}
  catch{if(g===authGeneration)say('ログアウトを確認できませんでした。接続確認から認証状態を確認してください。');}
  finally{authBusy=false;showAuth();}
});
$('refreshStatus').addEventListener('click',()=>initialize());
$('connect').addEventListener('click',()=>{autoWanted=true;retryDelay=2;connect();});
$('disconnect').addEventListener('click',()=>{autoWanted=false;finish('切断しました。');});
$('cancelConnect').addEventListener('click',()=>{autoWanted=false;finish('自動接続を中止しました。');});
video.addEventListener('playing',()=>{if(!pc||!video.srcObject)return;videoReady=true;$('screenPlaceholder').hidden=true;$('playVideo').hidden=true;markReady(generation);});
video.addEventListener('waiting',()=>{
  if(!pc||!video.srcObject)return;
  release();videoReady=false;setInputEnabled(false);
  $('connectionDot').classList.remove('online');
  $('sessionStatus').textContent='映像を受信しています…';
  clearTimeout(stallTimer);const g=generation;
  stallTimer=setTimeout(()=>{if(current(g)&&!videoReady)finish('映像の受信が停止しました。再接続します。',true);},15000);
});
$('playVideo').addEventListener('click',()=>{const g=generation;video.play().catch(()=>{if(current(g))$('sessionStatus').textContent='映像を再生できません [RTC-PLAY]。';});});
function pos(e,clamp=false){const r=video.getBoundingClientRect();if(!video.videoWidth||!video.videoHeight||!r.width||!r.height)return null;const scale=Math.min(r.width/video.videoWidth,r.height/video.videoHeight),w=video.videoWidth*scale,h=video.videoHeight*scale;let x=(e.clientX-r.left-(r.width-w)/2)/w,y=(e.clientY-r.top-(r.height-h)/2)/h;if(!clamp&&(x<0||x>1||y<0||y>1))return null;return {x:Math.max(0,Math.min(1,x)),y:Math.max(0,Math.min(1,y))};}
function setMode(m){release();mode=m;document.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===mode)));}
document.querySelectorAll('[data-mode]').forEach(b=>b.addEventListener('click',()=>setMode(b.dataset.mode)));
screen.addEventListener('pointerdown',e=>{
  if(e.target===$('exitFull')||e.target===$('playVideo')||pointer||!e.isPrimary||!videoReady||dc?.readyState!=='open')return;
  if(e.pointerType==='mouse'&&e.button!==0&&e.button!==2)return;
  const p=pos(e);if(!p)return;e.preventDefault();screen.focus({preventScroll:true});
  try{screen.setPointerCapture(e.pointerId);}catch{}
  pointer={id:e.pointerId,x:e.clientX,y:e.clientY,lastY:e.clientY,drag:mode==='drag'&&e.button!==2,right:e.button===2,moved:false};
  if(pointer.drag){pointer.drag=send({type:'down',...p});}else if(!pointer.right&&(mode==='move'||mode==='scroll'))send({type:'move',...p});
});
screen.addEventListener('pointermove',e=>{
  if(!pointer||pointer.id!==e.pointerId)return;
  if(Math.hypot(e.clientX-pointer.x,e.clientY-pointer.y)>7)pointer.moved=true;
  const now=performance.now();if(now-lastMove<25)return;lastMove=now;
  if(pointer.drag||(!pointer.right&&mode==='move')){const p=pos(e,true);if(p)send({type:'move',...p});}
  else if(mode==='scroll'){const delta=e.clientY-pointer.lastY;if(Math.abs(delta)>12){send({type:'scroll',dy:Math.max(-5,Math.min(5,Math.round(delta/20)||Math.sign(delta)))});pointer.lastY=e.clientY;}}
});
screen.addEventListener('pointerup',e=>{
  if(!pointer||pointer.id!==e.pointerId)return;const p=pos(e,pointer.drag);
  if(pointer.drag){if(p)send({type:'up',...p});send({type:'release'});}
  else if(p&&!pointer.moved&&(pointer.right||mode==='tap'||mode==='right'))send({type:'click',button:pointer.right||mode==='right'?'right':'left',...p});
  pointer=null;
});
screen.addEventListener('pointercancel',e=>{if(pointer?.id===e.pointerId)release();});screen.addEventListener('lostpointercapture',e=>{if(pointer?.id===e.pointerId)release();});
window.addEventListener('blur',release);
screen.addEventListener('contextmenu',e=>e.preventDefault());
screen.addEventListener('wheel',e=>{if(!videoReady||dc?.readyState!=='open')return;const p=pos(e);if(!p)return;e.preventDefault();send({type:'move',...p});if(e.deltaY)send({type:'scroll',dy:-Math.max(-5,Math.min(5,Math.round(e.deltaY/50)||Math.sign(e.deltaY)))});},{passive:false});
async function exitFull(){if(document.fullscreenElement){try{await document.exitFullscreen();}catch{}}screen.classList.remove('expanded');}
$('exitFull').addEventListener('click',exitFull);
$('fullscreen').addEventListener('click',async()=>{if(document.fullscreenElement||screen.classList.contains('expanded')){await exitFull();return;}if(screen.requestFullscreen){try{await screen.requestFullscreen();return;}catch{}}screen.classList.add('expanded');});
function sendKey(key,extra=[]){if(!send({type:'key',key,mods:[...new Set([...mods,...extra])]}))return;mods.clear();document.querySelectorAll('[data-mod]').forEach(b=>b.setAttribute('aria-pressed','false'));}
document.querySelectorAll('[data-mod]').forEach(b=>b.addEventListener('click',()=>{const m=b.dataset.mod;mods.has(m)?mods.delete(m):mods.add(m);b.setAttribute('aria-pressed',String(mods.has(m)));}));
document.querySelectorAll('[data-key]').forEach(b=>b.addEventListener('click',()=>sendKey(b.dataset.key)));
$('textForm').addEventListener('submit',e=>{e.preventDefault();const t=$('text').value;if(t&&send({type:'text',text:t}))$('text').value='';});
screen.addEventListener('keydown',e=>{if(e.key==='Escape'&&(screen.classList.contains('expanded')||document.fullscreenElement)){exitFull();return;}if(e.isComposing||!videoReady||dc?.readyState!=='open')return;const m=[];if(e.ctrlKey)m.push('Ctrl');if(e.altKey)m.push('Alt');if(e.shiftKey)m.push('Shift');if(e.metaKey)m.push('Meta');if(/^(Enter|Backspace|Tab|Escape|Arrow(Up|Down|Left|Right)|Delete|Home|End|PageUp|PageDown|F([1-9]|1[0-2]))$/.test(e.key)||((e.ctrlKey||e.metaKey||e.altKey)&&/^[a-zA-Z0-9]$/.test(e.key))){e.preventDefault();sendKey(e.key,m);}else if(e.key.length===1&&!e.ctrlKey&&!e.metaKey&&!e.altKey){e.preventDefault();send({type:'text',text:e.key});}});
document.addEventListener('visibilitychange',()=>{
  if(document.hidden){finish('画面を離れたため接続を停止しました。');}
  else if(authenticated&&autoWanted)connect();
});
window.addEventListener('pagehide',()=>finish());
window.addEventListener('pageshow',e=>{if(e.persisted)initialize();});

setInputEnabled(false);initialize();
