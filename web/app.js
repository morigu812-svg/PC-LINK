'use strict';
const $=id=>document.getElementById(id);
const status=$('status'), form=$('form'), video=$('video'), screen=$('screen');
let ws=null, pc=null, dc=null, generation=0, mode='tap', pointer=null, mods=new Set(), lastMove=0, timeout=null, offerSent=false;
let busy=false, httpAbort=null, probeSocket=null, videoReady=false, channelReady=false;
function setBusy(value){
  busy=value;
  $('connect').disabled=value;
  $('code').disabled=value;
  $('diagnose').disabled=value;
  $('cancelConnect').hidden=!value;
}
function markReady(g){
  if(!current(g)||!channelReady||!videoReady)return;
  $('sessionStatus').textContent='接続済み';
  $('connectionDot').classList.add('online');
  clearTimeout(timeout);
  timeout=setTimeout(()=>{if(current(g))finish('30分の接続期限が終了しました。');},30*60*1000);
}
const say=s=>{status.textContent=s;};
const wsUrl=()=> (location.protocol==='https:'?'wss:':'ws:')+'//'+location.host+'/ws';
async function checkHttps(){
  const controller=new AbortController();
  httpAbort=controller;
  const timer=setTimeout(()=>controller.abort(),90000);
  try{
    const r=await fetch('/health',{cache:'no-store',signal:controller.signal});
    if(!r.ok)throw new Error('HTTPS接続エラー (HTTP '+r.status+')');
    const data=await r.json();
    if(data.ok!==true)throw new Error('接続サーバーの応答を確認できません。');
  }catch(err){
    if(err.name==='AbortError')throw new Error('サーバーの起動待ちがタイムアウトしました。再試行してください。');
    throw err;
  }finally{clearTimeout(timer);if(httpAbort===controller)httpAbort=null;}
}
const signal=d=>{if(ws?.readyState===WebSocket.OPEN)ws.send(JSON.stringify(d));};
function send(d){if(dc?.readyState!=='open'||(!videoReady&&d.type!=='release'&&d.type!=='up'))return false;if(dc.bufferedAmount>65536 && d.type!=='release' && d.type!=='up')return false;try{dc.send(JSON.stringify(d));return true;}catch{return false;}}
function release(){if(pointer?.drag)send({type:'release'});pointer=null;}
function finish(message='切断しました。'){
  generation++;clearTimeout(timeout);release();offerSent=false;
  httpAbort?.abort();httpAbort=null;
  try{probeSocket?.close();}catch{}probeSocket=null;
  videoReady=false;channelReady=false;setBusy(false);
  const oldWs=ws, oldPc=pc, oldDc=dc;ws=pc=dc=null;
  if(oldWs?.readyState===WebSocket.OPEN){try{oldWs.send(JSON.stringify({type:'leave'}));}catch{}}
  try{oldWs?.close();}catch{}try{oldDc?.close();}catch{}try{oldPc?.close();}catch{}
  video.srcObject=null;screen.classList.remove('expanded');if(document.fullscreenElement)Promise.resolve(document.exitFullscreen?.()).catch(()=>{});
  $('workspace').hidden=true;$('pair').hidden=false;$('challengeBox').hidden=true;$('connect').disabled=false;$('code').disabled=false;
  $('screenPlaceholder').hidden=false;$('connectionDot').classList.remove('online');mods.clear();document.querySelectorAll('[data-mod]').forEach(b=>b.setAttribute('aria-pressed','false'));setMode('tap');say(message);
}
function current(g){return generation===g;}
function ensureGathered(conn){return new Promise((resolve,reject)=>{if(conn.iceGatheringState==='complete'){resolve();return;}const done=()=>{clearTimeout(timer);conn.removeEventListener('icegatheringstatechange',check);};const check=()=>{if(conn.iceGatheringState==='complete'){done();resolve();}};const timer=setTimeout(()=>{done();reject(new Error('接続候補の取得に失敗しました。'));},20000);conn.addEventListener('icegatheringstatechange',check);check();});}
async function startRtc(g){
  const response=await fetch('/config',{cache:'no-store'});if(!response.ok)throw new Error('設定の取得に失敗しました。');const config=await response.json();if(!current(g))return;
  const conn=new RTCPeerConnection({iceServers:config.iceServers});pc=conn;
  conn.addTransceiver('video',{direction:'recvonly'});
  dc=conn.createDataChannel('control',{ordered:true});
  dc.onopen=()=>{if(!current(g))return;channelReady=true;markReady(g);};
  dc.onclose=()=>{if(current(g))finish('操作接続が切断されました。');};
  dc.onerror=()=>{if(current(g))finish('操作通信でエラーが発生しました。');};
  conn.ontrack=e=>{if(!current(g))return;
    e.track.addEventListener('ended',()=>{if(current(g))finish('PCの映像が停止しました [RTC-VIDEO]。');},{once:true});
    video.srcObject=e.streams[0]||new MediaStream([e.track]);
    video.play().catch(()=>{if(current(g)){$('sessionStatus').textContent='映像の再生ボタンを押してください。';$('playVideo').hidden=false;}});
  };
  conn.onconnectionstatechange=()=>{if(!current(g))return;if(['failed','disconnected','closed'].includes(conn.connectionState))finish('端末間の通信が切断されました。接続環境を確認してください。');};
  await conn.setLocalDescription(await conn.createOffer());await ensureGathered(conn);if(!current(g))return;
  offerSent=true;signal({type:'offer',sdp:conn.localDescription.sdp});
}
form.addEventListener('submit',async e=>{
  e.preventDefault();if(busy)return;const code=$('code').value.replace(/[-\s]/g,'').toUpperCase();
  if(!/^[A-F0-9]{12}$/.test(code)){say('12桁の接続コードを確認してください。');return;}
  if(!window.RTCPeerConnection||!window.isSecureContext){say('HTTPSでサイトを開いてください。');return;}
  const g=++generation;setBusy(true);say('接続サーバーを確認しています…（初回は時間がかかる場合があります）');
  try{await checkHttps();}catch(err){if(current(g))finish('HTTPS接続に失敗しました [HTTP]：'+err.message);return;}
  if(!current(g))return;
  say('WebSocketに接続しています…');
  let opened=false;
  try{ws=new WebSocket(wsUrl());}catch(err){finish('WebSocketを開始できません [WS-INIT]：'+err.message);return;}
  ws.onopen=()=>{if(current(g)){opened=true;say('PCに接続リクエストを送信しています…');clearTimeout(timeout);timeout=setTimeout(()=>finish('PCからの応答がありません [PAIR-TIMEOUT]。新しい接続コードで再試行してください。'),60000);signal({type:'join',code});}};
  ws.onerror=()=>{if(current(g))finish(opened?'WebSocket通信が切断されました [WS-DISCONNECTED]。':'HTTPSには接続できましたがWebSocket接続に失敗しました [WS-HANDSHAKE]。許可されたネットワークで接続状態を確認してください。');};
  ws.onclose=e=>{if(current(g))finish((opened?'接続が終了しました':'WebSocketを開始できませんでした')+' [WS-'+e.code+']');};
  ws.onmessage=async e=>{if(!current(g))return;try{
    const d=JSON.parse(e.data);
    if(d.type==='pending'){$('challenge').textContent=d.challenge;$('challengeBox').hidden=false;say('PC側の許可を待っています。');}
    else if(d.type==='approved'&&!pc&&$('workspace').hidden){$('pair').hidden=true;$('workspace').hidden=false;$('sessionStatus').textContent='画面の接続中…';$('playVideo').hidden=true;clearTimeout(timeout);timeout=setTimeout(()=>{if(current(g))finish('端末間の映像・操作通信が成立しませんでした [RTC-TIMEOUT]。');},60000);await startRtc(g);}
    else if(d.type==='answer'&&offerSent&&pc)await pc.setRemoteDescription({type:'answer',sdp:d.sdp});
    else if(d.type==='ended'||d.type==='error')finish(d.reason||d.message||'接続終了');
  }catch(err){if(current(g))finish(err.message||'接続できませんでした。');}};
  timeout=setTimeout(()=>finish('WebSocket接続の応答がありません [WS-TIMEOUT]。'),30000);
});
$('diagnose').addEventListener('click',async()=>{
  if(busy)return;
  const g=++generation;setBusy(true);
  let probe=null;
  try{
    say('接続テスト：HTTPSを確認中…');
    await checkHttps();
    if(!current(g))return;
    say('接続テスト：HTTPS成功 / WebSocket確認中…');
    await new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>reject(new Error('WS-TIMEOUT')),15000);
      const done=(err)=>{clearTimeout(timer);err?reject(err):resolve();};
      probe=new WebSocket(wsUrl());probeSocket=probe;
      probe.onopen=()=>{if(current(g))probe.send(JSON.stringify({type:'probe'}));};
      probe.onmessage=e=>{try{if(JSON.parse(e.data).type==='ready')done();else done(new Error('WS-PROTOCOL'));}catch{done(new Error('WS-PROTOCOL'));}};
      probe.onerror=()=>done(new Error('WS-HANDSHAKE'));
      probe.onclose=e=>done(new Error('WS-'+e.code));
    });
    if(current(g))say('接続テスト成功：HTTPS・WebSocketともに利用できます。PC側の接続コードを入力してください。');
  }catch(err){if(current(g))say('接続テスト失敗：'+err.message);}
  finally{try{probe?.close();}catch{}if(probeSocket===probe)probeSocket=null;if(current(g))setBusy(false);}
});
video.addEventListener('playing',()=>{if(!pc||!video.srcObject)return;videoReady=true;$('screenPlaceholder').hidden=true;$('playVideo').hidden=true;markReady(generation);});
$('playVideo').addEventListener('click',()=>{const g=generation;video.play().catch(()=>{if(current(g))say('映像を再生できません [RTC-PLAY]。');});});
$('cancelConnect').addEventListener('click',()=>finish('接続をキャンセルしました。'));
$('disconnect').addEventListener('click',()=>finish());
$('cancel').addEventListener('click',()=>finish());
function pos(e,clamp=false){const r=video.getBoundingClientRect();if(!video.videoWidth||!video.videoHeight||!r.width||!r.height)return null;const scale=Math.min(r.width/video.videoWidth,r.height/video.videoHeight),w=video.videoWidth*scale,h=video.videoHeight*scale;let x=(e.clientX-r.left-(r.width-w)/2)/w,y=(e.clientY-r.top-(r.height-h)/2)/h;if(!clamp&&(x<0||x>1||y<0||y>1))return null;return {x:Math.max(0,Math.min(1,x)),y:Math.max(0,Math.min(1,y))};}
function setMode(m){release();mode=m;document.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===mode)));}
document.querySelectorAll('[data-mode]').forEach(b=>b.addEventListener('click',()=>setMode(b.dataset.mode)));
screen.addEventListener('pointerdown',e=>{
  if(e.target===$('exitFull')||e.target===$('playVideo')||pointer||!e.isPrimary||!videoReady||dc?.readyState!=='open')return;
  const p=pos(e);if(!p)return;e.preventDefault();screen.focus({preventScroll:true});screen.setPointerCapture(e.pointerId);
  pointer={id:e.pointerId,x:e.clientX,y:e.clientY,lastY:e.clientY,drag:mode==='drag',moved:false};
  if(mode==='drag'){pointer.drag=send({type:'down',...p});}else if(mode==='move'||mode==='scroll')send({type:'move',...p});
});
screen.addEventListener('pointermove',e=>{
  if(!pointer||pointer.id!==e.pointerId)return;
  if(Math.hypot(e.clientX-pointer.x,e.clientY-pointer.y)>7)pointer.moved=true;
  const now=performance.now();if(now-lastMove<25)return;lastMove=now;
  if(mode==='drag'||mode==='move'){const p=pos(e,true);if(p)send({type:'move',...p});}
  else if(mode==='scroll'){const delta=e.clientY-pointer.lastY;if(Math.abs(delta)>12){send({type:'scroll',dy:Math.max(-5,Math.min(5,Math.round(delta/20)||Math.sign(delta)))});pointer.lastY=e.clientY;}}
});
screen.addEventListener('pointerup',e=>{
  if(!pointer||pointer.id!==e.pointerId)return;const p=pos(e,true);
  if(pointer.drag){if(p)send({type:'up',...p});send({type:'release'});}
  else if(p&&!pointer.moved&&(mode==='tap'||mode==='right'))send({type:'click',button:mode==='right'?'right':'left',...p});
  pointer=null;
});
screen.addEventListener('pointercancel',release);screen.addEventListener('lostpointercapture',release);
screen.addEventListener('contextmenu',e=>e.preventDefault());
screen.addEventListener('wheel',e=>{if(!videoReady||dc?.readyState!=='open')return;const p=pos(e);if(!p)return;e.preventDefault();send({type:'move',...p});if(e.deltaY)send({type:'scroll',dy:-Math.max(-5,Math.min(5,Math.round(e.deltaY/50)||Math.sign(e.deltaY)))});},{passive:false});
async function exitFull(){if(document.fullscreenElement){try{await document.exitFullscreen();}catch{}}screen.classList.remove('expanded');}
$('exitFull').addEventListener('click',exitFull);
$('fullscreen').addEventListener('click',async()=>{if(document.fullscreenElement||screen.classList.contains('expanded')){await exitFull();return;}if(screen.requestFullscreen){try{await screen.requestFullscreen();return;}catch{}}screen.classList.add('expanded');});
function sendKey(key,extra=[]){send({type:'key',key,mods:[...new Set([...mods,...extra])]});mods.clear();document.querySelectorAll('[data-mod]').forEach(b=>b.setAttribute('aria-pressed','false'));}
document.querySelectorAll('[data-mod]').forEach(b=>b.addEventListener('click',()=>{const m=b.dataset.mod;mods.has(m)?mods.delete(m):mods.add(m);b.setAttribute('aria-pressed',String(mods.has(m)));}));
document.querySelectorAll('[data-key]').forEach(b=>b.addEventListener('click',()=>sendKey(b.dataset.key)));
$('textForm').addEventListener('submit',e=>{e.preventDefault();const t=$('text').value;if(t&&send({type:'text',text:t}))$('text').value='';});
screen.addEventListener('keydown',e=>{if(e.key==='Escape'&&(screen.classList.contains('expanded')||document.fullscreenElement)){exitFull();return;}if(e.isComposing||dc?.readyState!=='open')return;const m=[];if(e.ctrlKey)m.push('Ctrl');if(e.altKey)m.push('Alt');if(e.shiftKey)m.push('Shift');if(e.metaKey)m.push('Meta');if(/^(Enter|Backspace|Tab|Escape|Arrow(Up|Down|Left|Right)|Delete|Home|End|PageUp|PageDown|F([1-9]|1[0-2]))$/.test(e.key)||((e.ctrlKey||e.metaKey||e.altKey)&&/^[a-zA-Z0-9]$/.test(e.key))){e.preventDefault();sendKey(e.key,m);}else if(e.key.length===1&&!e.ctrlKey&&!e.metaKey&&!e.altKey){e.preventDefault();send({type:'text',text:e.key});}});
document.addEventListener('visibilitychange',()=>{if(document.hidden&&busy)finish('画面を離れたため接続を停止しました。');});
window.addEventListener('pagehide',()=>{if(busy)finish();});window.addEventListener('blur',release);
