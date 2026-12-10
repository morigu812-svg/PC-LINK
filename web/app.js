'use strict';
const $=id=>document.getElementById(id);
const status=$('status'),video=$('video'),screen=$('screen'),remoteAudio=$('remoteAudio');
let audioCap=false,audioRemote=false,audioOn=false,audioAttempt=0;
function renderAudio(note){
  const button=$('audioToggle');
  button.disabled=!audioCap||!audioRemote||dc?.readyState!=='open';
  button.setAttribute('aria-pressed',String(audioOn));
  button.textContent=audioOn?'音声をオフ':'音声をオン';
  $('audioStatus').textContent=note||(audioCap?(audioOn?'PCの音声を受信中':'音声はオフ'):'PCアプリが音声非対応です');
}
function audioCommand(enabled){
  if(dc?.readyState!=='open'||dc.bufferedAmount>16384)return false;
  try{dc.send(JSON.stringify({type:'audio',enabled}));return true;}catch{return false;}
}
function resetAudio(){
  audioAttempt++;audioOn=false;audioCap=false;audioRemote=false;
  remoteAudio.pause();remoteAudio.muted=true;remoteAudio.srcObject=null;
  renderAudio('音声を接続中…');
}
$('audioToggle').addEventListener('click',()=>{
  if(!audioCap||!audioRemote||dc?.readyState!=='open')return;
  const attempt=++audioAttempt,g=generation;
  if(audioOn){
    audioOn=false;remoteAudio.muted=true;remoteAudio.pause();
    if(!audioCommand(false)){
      // Do not leave capture enabled when a stop command cannot be delivered.
      finish('音声停止のため接続を終了しました。',true);return;
    }
    renderAudio();return;
  }
  remoteAudio.muted=false;
  audioOn=true;
  renderAudio('音声を開始しています…');
  if(!audioCommand(true)){
    audioOn=false;remoteAudio.muted=true;renderAudio('通信が混雑しています。再試行してください。');return;
  }
  Promise.resolve(remoteAudio.play()).catch(()=>{
    if(!current(g)||attempt!==audioAttempt)return;
    audioOn=false;remoteAudio.muted=true;
    if(!audioCommand(false)){finish('音声停止のため接続を終了しました。',true);return;}
    renderAudio('音声の再生が許可されませんでした。もう一度押してください。');
  });
});
const volume=$('audioVolume');
try{
  remoteAudio.volume=.5;
  const adjustable=Math.abs(remoteAudio.volume-.5)<.01;
  remoteAudio.volume=1;
  volume.hidden=!adjustable;
}catch{volume.hidden=true;}
volume.addEventListener('input',()=>{try{remoteAudio.volume=Number(volume.value)/100;}catch{}});
let ws=null,pc=null,dc=null,motionDc=null,generation=0,mode='tap',pointer=null,mods=new Set(),lastMove=0,timeout=null,offerSent=false;
let busy=false,videoReady=false,channelReady=false,ready=false;
let preferredMode='tap',cursor={x:.5,y:.5},cursorEpoch=0,cursorSupported=false,cursorQuery=null,cursorRequest=0,padTimer=null;
let frameWatch=null,frameWatchVideo=null,lastFrameTime=-1,lastFrameCount=null,lastPresentedAt=-Infinity;
let inputTimer=null,lastPlayAttempt=-Infinity;
const inputHealth=new TouchpadGesture.InputHealth();
const inputReceipts=new TouchpadGesture.InputReceipts();
let inputAckSupported=false,lastInputWarning=-Infinity,inputLatency=null,inputLatencyAt=-Infinity,videoLatency=null,videoLatencyAt=-Infinity;
let keyboardForwarder=null,keyboardExtended=false,remotePlatform='',fullscreenControls=null;
let directHoldTimer=null,cursorDrawRaf=0;
function inputNote(message,error=false){
  const el=$('inputStatus');
  el.textContent=message;el.classList.toggle('input-warning',error);
}
const remoteSurface=$('remoteSurface'),padArea=$('padArea');
let padVisible=true,padSurface=null,padRightPointer=null;
try{padVisible=localStorage.getItem('pc-link-dedicated-pad')!=='hidden';}catch{}
const nativeTouch='ontouchstart' in window;
const touchContacts=new TouchpadGesture.TouchContacts(()=>release());
try{if(localStorage.getItem('pc-link-pointer-mode')==='trackpad')preferredMode='trackpad';}catch{}
const clamp01=v=>Math.max(0,Math.min(1,v));
function validPoint(p){return p&&Number.isFinite(p.x)&&Number.isFinite(p.y)&&p.x>=0&&p.x<=1&&p.y>=0&&p.y<=1;}
function updateCursor(p,local=true){
  if(!validPoint(p))return;
  cursor={x:p.x,y:p.y};if(local)cursorEpoch++;scheduleCursorDraw();
}
function requestCursor(){
  if(!cursorSupported||!videoReady||dc?.readyState!=='open')return;
  const request=++cursorRequest;cursorQuery={request,epoch:cursorEpoch,seq:pointerSeq};
  try{dc.send(JSON.stringify({type:'cursor',request}));}catch{cursorQuery=null;}
}
let activeTransport='websocket',pollId=null,pollAbort=null;
const transportSelector=$('transport');
const qualitySelector=$('quality');
const fpsSelector=$('fpsLimit');
let rawChannel=null,rawSupported=false,rawWanted=false,rawActive=false,rawFrozen=false,rawTimer=null,rawNext=null,rawLastFrame=0;
let browserVideoPeer=null,browserVideoIce=null,browserVideoId=null,browserVideoActive=false,browserVideoAwaiting=false,browserVideoTimer=null,mainVideoStream=null,browserVideoSupported=false,browserVideoRequested=false;
let capabilitiesReceived=false,capabilityAttempts=0,capabilityNextAt=0,qualityAckSupported=false,qualityPending=null,qualityRequest=0,nativeMaxFps=30;
let motionSupported=false,qualitySupported=false,fpsSupported=false,qualityProfiles=[],qualityProfile='balanced',statsTimer=null,statsPrevious=null,statsBusy=false,pointerSeq=0,moveRaf=0,pendingMove=null;
try{
  const pref=localStorage.getItem('pc-link-quality');
  if(['smooth','fluid','balanced','highfluid','detail','native'].includes(pref))qualitySelector.value=pref;
  else qualitySelector.value='balanced';
}catch{}
try{const value=localStorage.getItem('pc-link-fps');if(value==='auto'||/^(?:[1-5][05]|60)$/.test(value||''))fpsSelector.value=value;}catch{}
function syncFpsOptions(){
  // Never rewrite a manually selected FPS because the resolution changed.
  for(const option of fpsSelector.options)option.disabled=false;
  const hint=$('fpsNote');
  if(hint)hint.textContent=qualitySelector.value==='native'&&capabilitiesReceived&&nativeMaxFps<60
    ?'現在のPCアプリは原画質で最大'+nativeMaxFps+'fps。60fps対応版に更新してください。設定値は保持します。'
    :'目標の上限です。実際のFPSは通信とPCの処理速度で変わります。';
}
function applyFps(){
  syncFpsOptions();
  if(alternateVideoSelected()||!fpsSupported||dc?.readyState!=='open')return;
  const value=!ready||fpsSelector.value==='auto'?'auto':Number(fpsSelector.value);
  try{dc.send(JSON.stringify({type:'fps',value}));}catch{}
}
fpsSelector.addEventListener('change',()=>{try{localStorage.setItem('pc-link-fps',fpsSelector.value);}catch{}applyFps();});
function requestCapabilities(now=performance.now()){
  if(capabilitiesReceived||capabilityAttempts>=5||now<capabilityNextAt||dc?.readyState!=='open'||dc.bufferedAmount>4096)return;
  capabilityNextAt=now+1200;
  try{dc.send(JSON.stringify({type:'capabilities-request'}));capabilityAttempts++;}catch{}
}
function alternateVideoSelected(){
  return rawWanted||browserVideoActive||Boolean(browserVideoPeer);
}
function appliedQualityNote(profile){
  return profile==='native'?'原画質優先（最大4K）の設定を適用しました。':'選択した画質設定を維持します。';
}
function applyQuality(profile,request=null){
  if(!qualitySupported||dc?.readyState!=='open'||!qualityProfiles.includes(profile)||dc.bufferedAmount>4096)return false;
  try{
    const command={type:'quality',profile};
    if(request!==null)command.request=request;
    dc.send(JSON.stringify(command));
    if(request===null)qualityProfile=profile;
    return true;
  }catch{return false;}
}
function flushQuality(now=performance.now()){
  const pending=qualityPending;
  if(!pending||!ready||alternateVideoSelected()||now<pending.nextAt)return;
  if(pending.attempts>=5){
    qualityPending=null;
    $('qualityNote').textContent='画質の適用を確認できませんでした。設定は保持しています。「画質を適用」で再試行してください。';
    return;
  }
  pending.attempts++;
  pending.nextAt=now+1500;
  if(!applyQuality(pending.profile,qualityAckSupported?pending.request:null)){
    $('qualityNote').textContent='画質変更を再試行中です。設定は保持しています。';
    return;
  }
  if(qualityAckSupported){
    $('qualityNote').textContent='PCアプリの画質変更を確認中…';
  }else{
    qualityPending=null;
    $('qualityNote').textContent=appliedQualityNote(pending.profile);
  }
}
function handleQualityAck(data){
  const pending=qualityPending;
  if(!pending||data.request!==pending.request||data.profile!==pending.profile)return;
  qualityPending=null;
  if(data.accepted===true){
    qualityProfile=pending.profile;
    $('qualityNote').textContent=appliedQualityNote(pending.profile);
  }else{
    $('qualityNote').textContent='PCアプリが画質設定を適用できませんでした。設定は保持しています。';
  }
}
function setQuality(){
  syncFpsOptions();
  const requested=qualitySelector.value==='auto'?'balanced':qualitySelector.value;
  qualityPending=null;
  if(alternateVideoSelected()){
    $('qualityNote').textContent='別の映像方式を使用中です。「画質を適用」で通常映像へ戻して選択画質を使えます。';
    return;
  }
  if(!qualitySupported){
    if(ready)$('qualityNote').textContent=capabilitiesReceived?'このPCアプリは画質変更に対応していません。PCアプリを更新してください。':'PCアプリの画質対応情報を確認中です。';
    return;
  }
  if(!ready){
    applyQuality('balanced');
    $('qualityNote').textContent='接続後に選択した画質を適用します。';
    return;
  }
  if(!qualityProfiles.includes(requested)){
    $('qualityNote').textContent='選択した画質にPCアプリが対応していません。設定は保持しています。PCアプリを更新してください。';
    return;
  }
  qualityPending={profile:requested,request:++qualityRequest,attempts:0,nextAt:0};
  flushQuality();
}
qualitySelector.addEventListener('change',()=>{
  try{localStorage.setItem('pc-link-quality',qualitySelector.value);}catch{}
  setQuality();applyFps();
});
function applySelectedQuality(){
  if(!ready)return;
  if(rawWanted)closeRawVideo();
  if(browserVideoPeer||browserVideoActive)closeBrowserVideo();
  setQuality();applyFps();
}
function requestOptionalVideo(){
  // Only the authenticated control channel is required for independent browser video.
  if(!channelReady||!browserVideoSupported||browserVideoRequested||dc?.readyState!=='open')return;
  try{dc.send(JSON.stringify({type:'screenroom-hello',trickle:true}));browserVideoRequested=true;}catch{}
}
function sendBrowserVideo(type,id,sdp){
  if(dc?.readyState!=='open')return false;
  try{dc.send(JSON.stringify({type,id,...(sdp?{sdp}:{})}));return true;}catch{return false;}
}
function sendBrowserIce(id,candidate){
  if(dc?.readyState!=='open')return false;
  try{dc.send(JSON.stringify({type:'screenroom-ice',id,candidate}));return true;}catch{return false;}
}
function makeBrowserIce(peer,id,trickle,valid){
  const state={peer,id,trickle,valid,sent:false,remote:false,out:[],in:[],sentCount:0,receivedCount:0,chain:Promise.resolve()};
  if(trickle)peer.onicecandidate=({candidate})=>{
    if(!candidate||!valid()||state.sentCount>=128)return;
    state.sentCount++;
    const data=candidate.toJSON();
    if(state.sent)sendBrowserIce(id,data);
    else state.out.push(data);
  };
  return state;
}
function queueBrowserIce(state,candidate){
  if(!state||!state.trickle||!state.valid()||!candidate||state.receivedCount>=128)return;
  state.receivedCount++;
  if(!state.remote){state.in.push(candidate);return;}
  state.chain=state.chain.then(()=>state.valid()?state.peer.addIceCandidate(candidate):undefined).catch(()=>{});
}
function browserRemoteReady(state){
  if(!state.valid())return;
  state.remote=true;
  for(const candidate of state.in.splice(0)){
    state.chain=state.chain.then(()=>state.valid()?state.peer.addIceCandidate(candidate):undefined).catch(()=>{});
  }
}
function screenroomNote(message){
  const note=$('screenroomModeNote');if(note)note.textContent=message;
}
function displayPeer(){return browserVideoActive&&browserVideoPeer?browserVideoPeer:pc;}
function preferLowLatency(receiver){
  // This is a playback preference, not a mandatory delay or a quality change.
  if(!receiver)return;
  try{if('jitterBufferTarget' in receiver)receiver.jitterBufferTarget=20;}catch{}
  try{if(!('jitterBufferTarget' in receiver)&&'playoutDelayHint' in receiver)receiver.playoutDelayHint=.02;}catch{}
}
function attachDisplay(stream,g){
  if(videoReady){release();videoReady=false;setInputEnabled(false);}
  video.srcObject=stream;
  statsPrevious=null;
  startFrameWatch(g);
  video.play().catch(()=>{if(current(g)&&video.srcObject===stream){$('sessionStatus').textContent='映像の再生ボタンを押してください。';$('playVideo').hidden=false;}});
}
function closeBrowserVideo(notify=true,restore=true){
  clearTimeout(browserVideoTimer);browserVideoTimer=null;
  const peer=browserVideoPeer,id=browserVideoId,wasActive=browserVideoActive;
  if(!peer&&!id&&!wasActive)return;
  browserVideoPeer=browserVideoId=browserVideoIce=null;browserVideoActive=browserVideoAwaiting=false;
  if(notify&&id)sendBrowserVideo('screenroom-stop',id);
  if(restore)screenroomNote(wasActive?'Screenroom映像を終了し、通常映像に戻りました。':'Screenroom映像の接続を終了しました。通常映像を継続しています。');
  try{peer?.close();}catch{}
  qualitySelector.disabled=false;fpsSelector.disabled=!fpsSupported;
  if(restore&&wasActive&&!mainVideoStream){
    video.srcObject=null;videoReady=false;setInputEnabled(false);stopFrameWatch();
    $('screenPlaceholder').hidden=false;
    if(ready)finish('通常映像がまだ届いていません。再接続します。',true);
    return;
  }
  if(restore&&wasActive&&mainVideoStream){
    const g=generation;
    attachDisplay(mainVideoStream,g);
    setQuality();applyFps();
    browserVideoTimer=setTimeout(()=>{if(current(g)&&!videoReady)finish('映像の再開に失敗しました。再接続します。',true);},12000);
  }
}
async function startBrowserVideo(data,g){
  if(!current(g)||!channelReady||dc?.readyState!=='open'||rawWanted||!browserVideoSupported||browserVideoPeer||
      typeof data.id!=='string'||!/^[0-9a-f-]{36}$/.test(data.id)||
      typeof data.sdp!=='string'||data.sdp.length>32000||!data.sdp.startsWith('v=0')){
    if(typeof data.id==='string'&&/^[0-9a-f-]{36}$/.test(data.id))sendBrowserVideo('screenroom-stop',data.id);
    return;
  }
  let peer;
  try{peer=new RTCPeerConnection({iceServers:[{urls:'stun:stun.l.google.com:19302'}]});}
  catch{sendBrowserVideo('screenroom-stop',data.id);return;}
  browserVideoPeer=peer;browserVideoId=data.id;
  const valid=()=>current(g)&&browserVideoPeer===peer;
  const ice=browserVideoIce=makeBrowserIce(peer,data.id,data.trickle===true,valid);
  screenroomNote('Screenroom映像に接続中…');
  browserVideoTimer=setTimeout(()=>{if(valid())closeBrowserVideo();},30000);
  peer.onconnectionstatechange=()=>{if(valid()&&['failed','closed'].includes(peer.connectionState))closeBrowserVideo();};
  peer.ontrack=event=>{
    if(!valid()||event.track.kind!=='video')return;
    preferLowLatency(event.receiver);
    const stream=event.streams[0]||new MediaStream([event.track]);
    const show=()=>{
      if(!valid()||browserVideoActive)return;
      browserVideoActive=browserVideoAwaiting=true;
      qualityPending=null;qualitySelector.disabled=false;fpsSelector.disabled=true;
      $('qualityNote').textContent='Screenroom方式を使用中。「画質を適用」で通常映像へ戻せます。';
      screenroomNote('Screenroom方式：ブラウザからの映像をWebRTCで直接受信中');
      attachDisplay(stream,g);
      clearTimeout(browserVideoTimer);
      browserVideoTimer=setTimeout(()=>{if(valid()&&browserVideoAwaiting)closeBrowserVideo();},12000);
    };
    event.track.addEventListener('ended',()=>{if(valid())closeBrowserVideo();},{once:true});
    if(event.track.muted)event.track.addEventListener('unmute',show,{once:true});
    else show();
  };
  try{
    await peer.setRemoteDescription({type:'offer',sdp:data.sdp});
    if(!valid())return;
    browserRemoteReady(ice);
    const answer=await peer.createAnswer();
    await peer.setLocalDescription(answer);
    if(!ice.trickle)await ensureGathered(peer); // compatibility with older PC app
    if(!valid())return;
    if(!sendBrowserVideo('screenroom-answer',data.id,peer.localDescription.sdp)){closeBrowserVideo();return;}
    ice.sent=true;
    for(const candidate of ice.out.splice(0))sendBrowserIce(data.id,candidate);
  }catch{if(valid())closeBrowserVideo();}
}

// Raw RGB24 frames are assembled separately from the existing video decoder.
class RawFrameAssembler{
  constructor(){this.reset();}
  reset(){this.frame=null;this.offset=0;}
  begin(info){
    if(this.frame)throw Error('unfinished frame');
    const {width,height,bytes}=info;
    if(!Number.isInteger(width)||!Number.isInteger(height)||width<1||height<1||
       width>4096||height>4096||width*height>3840*2160||bytes!==width*height*3)
      throw Error('invalid raw frame');
    this.frame={width,height,pixels:new Uint8Array(bytes)};this.offset=0;
  }
  append(data){
    if(!this.frame||!(data instanceof ArrayBuffer)||data.byteLength<1||
       data.byteLength>16384||this.offset+data.byteLength>this.frame.pixels.length)
      throw Error('invalid raw chunk');
    this.frame.pixels.set(new Uint8Array(data),this.offset);this.offset+=data.byteLength;
    if(this.offset!==this.frame.pixels.length)return null;
    const frame=this.frame;this.reset();return frame;
  }
}
function rawCanvas(){return $('rawCanvas');}
function rawButton(){return $('rawVideoToggle');}
function updateRawButton(){
  const button=rawButton();if(!button)return;
  button.disabled=!ready||!rawSupported;
  button.textContent=rawWanted?'通常映像に戻す':'非圧縮（RGB・最大1fps）に切替';
  button.setAttribute('aria-pressed',String(rawWanted));
}
function closeRawVideo({restore=true,failed=false,message=''}={}){
  clearTimeout(rawTimer);rawTimer=null;clearTimeout(rawNext);rawNext=null;
  const ch=rawChannel,wasActive=rawActive||rawFrozen;
  rawChannel=null;rawActive=false;
  if(ch){try{if(ch.readyState==='open')ch.send('stop');}catch{}try{ch.close();}catch{}}
  const canvas=rawCanvas(),note=$('rawVideoNote');
  if(failed&&rawWanted){
    // Keep selection and last raw frame; do not silently downgrade.
    if(wasActive&&canvas){
      canvas.hidden=false;video.hidden=true;rawFrozen=true;
      release();videoReady=false;setInputEnabled(false);drawCursor();
    }
    if(note)note.textContent=message||'非圧縮映像が停止しました。「通常映像に戻す」で復帰できます。';
    updateRawButton();return;
  }
  rawWanted=rawFrozen=false;
  if(canvas){canvas.hidden=true;canvas.width=1;canvas.height=1;}
  video.hidden=false;
  if(restore&&wasActive&&mainVideoStream){
    attachDisplay(mainVideoStream,generation);
    syncDisplayRatio();
    const g=generation;
    rawTimer=setTimeout(()=>{if(current(g)&&!videoReady&&!rawWanted)finish('通常映像の再開に失敗しました。再接続します。',true);},12000);
  }
  if(note)note.textContent='通常映像（WebRTC圧縮）';
  if(restore){setQuality();applyFps();}
  updateRawButton();
}
function startRawVideo(){
  if(!ready||!rawSupported||!pc||rawWanted||!rawCanvas())return;
  clearTimeout(rawTimer);rawTimer=null;
  if(browserVideoPeer)closeBrowserVideo();
  rawWanted=true;rawFrozen=false;qualityPending=null;updateRawButton();
  $('qualityNote').textContent='非圧縮映像を使用中。「画質を適用」で通常映像へ戻せます。';
  const note=$('rawVideoNote'),g=generation,assembler=new RawFrameAssembler();
  if(note)note.textContent='非圧縮映像を接続中（表示開始までは通常映像）';
  let ch;
  try{ch=pc.createDataChannel('raw-video',{ordered:true});ch.binaryType='arraybuffer';rawChannel=ch;}
  catch{closeRawVideo({failed:true,message:'非圧縮チャンネルを作成できませんでした。'});return;}
  const valid=()=>current(g)&&rawChannel===ch&&rawWanted;
  const fail=message=>{if(valid())closeRawVideo({failed:true,message});};
  const request=()=>{
    if(!valid()||ch.readyState!=='open')return;
    clearTimeout(rawTimer);rawTimer=setTimeout(()=>fail('非圧縮フレームの受信がタイムアウトしました。'),40000);
    try{ch.send('frame');}catch{fail('非圧縮映像の要求を送れませんでした。');}
  };
  rawTimer=setTimeout(()=>fail('非圧縮チャンネルを開けませんでした。'),10000);
  ch.onopen=request;
  ch.onclose=()=>fail('非圧縮映像が停止しました。「通常映像に戻す」で復帰できます。');
  ch.onerror=()=>fail('非圧縮通信でエラーが発生しました。');
  ch.onmessage=event=>{
    if(!valid())return;
    try{
      if(typeof event.data==='string'){
        const info=JSON.parse(event.data);
        if(info.type==='error'){fail(info.message);return;}
        if(info.type!=='frame')throw Error('bad raw header');
        assembler.begin(info);return;
      }
      const frame=assembler.append(event.data);if(!frame)return;
      clearTimeout(rawTimer);rawTimer=null;
      const canvas=rawCanvas(),context=canvas.getContext('2d',{alpha:false});
      if(!context)throw Error('canvas unavailable');
      if(canvas.width!==frame.width||canvas.height!==frame.height){canvas.width=frame.width;canvas.height=frame.height;}
      const rgba=context.createImageData(frame.width,frame.height);
      for(let i=0,j=0;i<frame.pixels.length;i+=3,j+=4){
        rgba.data[j]=frame.pixels[i];rgba.data[j+1]=frame.pixels[i+1];rgba.data[j+2]=frame.pixels[i+2];rgba.data[j+3]=255;
      }
      context.putImageData(rgba,0,0);
      const now=performance.now();
      if(!rawActive){
        rawActive=true;stopFrameWatch();video.hidden=true;canvas.hidden=false;
        $('screenPlaceholder').hidden=true;$('playVideo').hidden=true;
        ch.send('ready');syncDisplayRatio();
      }
      rawLastFrame=now;inputHealth.frame(now);
      videoReady=true;markReady(g);
      $('streamStats').textContent=frame.width+'×'+frame.height+' · 非圧縮RGB24 · '+(frame.pixels.length/1000000).toFixed(1)+' MB/枚';
      if(note)note.textContent='非圧縮（RGB24） · 原寸画素・1枚ずつ送信';
      rawNext=setTimeout(request,250);
    }catch{fail('非圧縮フレームを表示できませんでした。');}
  };
}
rawButton()?.addEventListener('click',()=>{if(rawWanted)closeRawVideo();else startRawVideo();});
$('applyQualityButton')?.addEventListener('click',applySelectedQuality);

function clearMotion(){
  if(moveRaf)cancelAnimationFrame(moveRaf);
  moveRaf=0;pendingMove=null;
}
function updateStats(g){
  if(!current(g)||!pc||statsBusy||rawActive||rawFrozen)return;
  const conn=displayPeer();statsBusy=true;
  (async()=>{
    try{
      const report=await conn.getStats();
      if(!current(g)||displayPeer()!==conn||rawActive||rawFrozen)return;
      let inbound=null,pair=null,transport=null;
      report.forEach(r=>{
        if(r.type==='inbound-rtp'&&(r.kind==='video'||r.mediaType==='video'))inbound=r;
        if(r.type==='transport'&&r.selectedCandidatePairId)transport=r;
        if(r.type==='candidate-pair'&&r.state==='succeeded'&&(r.selected||r.nominated))pair=r;
      });
      if(transport)pair=report.get(transport.selectedCandidatePairId)||pair;
      const width=video.videoWidth,height=video.videoHeight;
      const parts=[];
      if(browserVideoActive)parts.push('Screenroom方式');
      if(width&&height)parts.push(width+'×'+height);
      const rtt=pair?.currentRoundTripTime;
      if(Number.isFinite(rtt)&&rtt>=0)parts.push('RTT '+Math.round(rtt*1000)+' ms');
      let fps=inbound?.framesPerSecond,loss=null,buffer=null,rate=null;
      if(inbound&&statsPrevious?.id===inbound.id){
        const elapsed=(inbound.timestamp-statsPrevious.timestamp)/1000;
        const frames=inbound.framesDecoded-statsPrevious.framesDecoded;
        const received=inbound.packetsReceived-statsPrevious.packetsReceived;
        const lost=Math.max(0,inbound.packetsLost-statsPrevious.packetsLost);
        const emitted=inbound.jitterBufferEmittedCount-statsPrevious.jitterBufferEmittedCount;
        if(elapsed>0){
          if(!Number.isFinite(fps)&&Number.isFinite(frames)&&frames>=0)fps=frames/elapsed;
          if(Number.isFinite(received)&&received>0&&Number.isFinite(lost))loss=lost/(received+lost);
          if(emitted>0)buffer=(inbound.jitterBufferDelay-statsPrevious.jitterBufferDelay)/emitted;
          const bytes=inbound.bytesReceived-statsPrevious.bytesReceived;
          if(Number.isFinite(bytes)&&bytes>=0)rate=bytes*8/elapsed/1e6;
        }
      }
      statsPrevious=inbound;
      if(Number.isFinite(fps))parts.push(Math.round(fps)+' fps');
      if(Number.isFinite(rate))parts.push(rate.toFixed(1)+' Mbps');
      if(Number.isFinite(buffer)&&buffer>=0)parts.push('受信待ち '+Math.round(buffer*1000)+' ms');
      if(Number.isFinite(loss)&&loss>0.005)parts.push('損失 '+(loss*100).toFixed(1)+'%');
      const now=performance.now();
      if(inputLatency!==null&&now-inputLatencyAt<10000)parts.push('操作応答 '+Math.round(inputLatency)+' ms');
      if(videoLatency!==null&&now-videoLatencyAt<3000)parts.push('映像遅延(推定) '+Math.round(videoLatency)+' ms');
      const localType=pair?.localCandidateId?report.get(pair.localCandidateId)?.candidateType:null;
      const remoteType=pair?.remoteCandidateId?report.get(pair.remoteCandidateId)?.candidateType:null;
      if(localType==='relay'||remoteType==='relay')parts.push('TURN中継');
      else if(['host','srflx','prflx'].includes(localType)&&['host','srflx','prflx'].includes(remoteType))parts.push('P2P直接通信');
      const summary=parts.join(' · ')||'映像を計測中…';
      const stats=$('streamStats');if(stats.textContent!==summary)stats.textContent=summary;

    }catch{}finally{if(current(g))statsBusy=false;}
  })();
}
try{if(localStorage.getItem('pc-link-transport')==='https')transportSelector.value='https';}catch{}
const transportLabel=()=>activeTransport==='https'?'HTTPS':'WebSocket';
let authenticated=false,configured=false,autoWanted=true,retryTimer=null,retryDelay=2,initializing=false,authGeneration=0,authBusy=false;
function setInputEnabled(on){
  document.querySelectorAll('#workspace .toolbar button:not(#fullscreen):not(#togglePad):not(#recoverInput),#workspace .keyboard button,#workspace .keyboard input').forEach(el=>{el.disabled=!on;});
  $('padLeft').disabled=!on;$('padRight').disabled=!on;
  padArea.setAttribute('aria-disabled',String(!on));
  keyboardForwarder?.update();
}
const say=s=>{status.textContent=s;};
let connectionStep='本人認証';
function rtcDetail(){return pc?'（WebRTC '+pc.connectionState+' / ICE '+pc.iceConnectionState+' / 操作 '+(dc?.readyState||'未接続')+' / 映像 '+video.readyState+'）':'';}
function connectionProgress(step){connectionStep=step;if(!$('workspace').hidden)$('sessionStatus').textContent=step+'… · '+transportLabel();}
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
function send(d,{finalMove=false,localCursor=true}={}){
  if(dc?.readyState!=='open'||(!videoReady&&d.type!=='release'&&d.type!=='up'))return false;
  const critical=['up','release'].includes(d.type);
  if(!critical&&dc.bufferedAmount>(d.type==='move'&&!finalMove?512:16384)){
    if(d.type!=='move'){lastInputWarning=performance.now();inputNote('操作通信が混雑しています。入力を再試行してください。',true);}
    return false;
  }
  if(['move','click','down','up'].includes(d.type))d={...d,seq:++pointerSeq};
  const ack=inputAckSupported&&d.type!=='release'?inputReceipts.reserve(d.type,performance.now()):null;
  if(ack!==null)d={...d,ack};
  try{dc.send(JSON.stringify(d));if(localCursor&&validPoint(d))updateCursor(d);return true;}
  catch{
    if(ack!==null)inputReceipts.remove(ack);
    lastInputWarning=performance.now();inputNote('操作信号を送信できませんでした。',true);
    return false;
  }
}
function queueMotion(p,fast){
  updateCursor(p);
  pendingMove={p,fast};
  if(moveRaf)return;
  moveRaf=requestAnimationFrame(()=>{
    moveRaf=0;
    const next=pendingMove;pendingMove=null;
    if(!next||!videoReady)return;
    if(next.fast&&motionSupported&&motionDc?.readyState==='open'){
      // If this lossy channel is busy, skip intermediate coordinates instead
      // of filling the reliable channel with old motion before the next click.
      if(motionDc.bufferedAmount<=512){
        try{motionDc.send(JSON.stringify({type:'move',...next.p,seq:++pointerSeq}));}catch{}
      }
      return;
    }
    send({type:'move',...next.p},{localCursor:false});
  });
}
function release(){
  clearMotion();clearTimeout(padTimer);padTimer=null;clearTimeout(directHoldTimer);directHoldTimer=null;
  const directIds=[...directTouch.points.keys()];directTouch.cancel();
  touchContacts.clear();
  const oldPad=padSurface,oldPadIds=[...pad.points.keys()];
  const oldRight=padRightPointer;
  padSurface=null;padRightPointer=null;pad.cancel();
  const oldPointer=pointer;pointer=null;
  // Always release a possibly orphaned host button, even if local state was lost.
  send({type:'release'});
  for(const [surface,id] of [...oldPadIds.map(id=>[oldPad,id]),...directIds.map(id=>[screen,id]),[padArea,oldRight?.id],[screen,oldPointer?.id]]){
    if(surface&&typeof id==='number'&&surface.hasPointerCapture?.(id)){
      try{surface.releasePointerCapture(id);}catch{}
    }
  }
  padArea.classList.remove('active');
}
function current(g){return g===generation;}
function markReady(g){
  if(!current(g)||!channelReady||!videoReady)return;
  $('sessionStatus').textContent='接続済み · '+transportLabel();
  $('connectionDot').classList.add('online');
  setInputEnabled(true);drawCursor();
  if(!ready){
    inputNote(inputAckSupported?'操作通信：応答確認に対応':'操作通信：接続済み');
    if(mode==='trackpad'||padVisible)requestCursor();
    ready=true;retryDelay=2;clearTimeout(timeout);
    requestCapabilities();setQuality();applyFps();
    requestOptionalVideo();
    updateRawButton();
    connectionStep='接続完了';
    const failure=$('lastConnectionError');if(failure)failure.hidden=true;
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
  if(retry){
    const failure=$('lastConnectionError');
    if(failure){failure.textContent='前回の接続結果：'+connectionStep+' — '+message+rtcDetail();failure.hidden=false;}
  }
  closeRawVideo({restore:false});rawSupported=false;updateRawButton();
  closeBrowserVideo(false,false);mainVideoStream=null;browserVideoSupported=browserVideoRequested=false;
  screenroomNote('Webページ方式（優先）。画面共有の許可までは通常映像を使用します。');
  generation++;clearTimeout(timeout);clearTimeout(retryTimer);retryTimer=null;
  clearInterval(inputTimer);inputTimer=null;inputHealth.reset();inputReceipts.reset();inputAckSupported=false;lastInputWarning=-Infinity;lastPlayAttempt=-Infinity;inputLatency=null;inputLatencyAt=-Infinity;
  inputNote('操作通信を準備しています…');
  release();offerSent=false;setInputEnabled(false);
  resetAudio();
  stopFrameWatch();
  videoReady=false;channelReady=false;ready=false;keyboardExtended=false;remotePlatform='';
  clearInterval(statsTimer);statsTimer=null;statsPrevious=null;statsBusy=false;
  capabilitiesReceived=qualityAckSupported=false;capabilityAttempts=capabilityNextAt=0;qualityPending=null;qualityRequest=0;nativeMaxFps=30;
  qualitySupported=motionSupported=cursorSupported=fpsSupported=false;fpsSelector.disabled=true;qualityProfiles=[];qualityProfile='balanced';pointerSeq=0;
  cursor={x:.5,y:.5};cursorEpoch=0;cursorQuery=null;drawCursor();
  $('streamStats').textContent='';$('qualityNote').textContent='映像の解像度と速度を選択できます。';
  const oldWs=ws,oldPc=pc,oldDc=dc,oldMotion=motionDc,oldPoll=pollId;ws=pc=dc=motionDc=null;pollId=null;
  if(pollAbort)pollAbort.abort();pollAbort=null;
  leavePoll(oldPoll);
  if(oldWs?.readyState===WebSocket.OPEN){try{oldWs.send(JSON.stringify({type:'leave'}));}catch{}}
  try{oldWs?.close();}catch{}try{oldMotion?.close();}catch{}try{oldDc?.close();}catch{}try{oldPc?.close();}catch{}
  video.srcObject=null;setExpanded(false);
  if(document.fullscreenElement)Promise.resolve(document.exitFullscreen?.()).catch(()=>{});
  $('workspace').hidden=true;$('pair').hidden=false;keyboardForwarder?.reset();
  $('screenPlaceholder').hidden=false;$('playVideo').hidden=true;$('connectionDot').classList.remove('online');
  mods.clear();document.querySelectorAll('[data-mod]').forEach(b=>b.setAttribute('aria-pressed','false'));
  setMode(preferredMode);setBusy(false);say(message);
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
  connectionProgress('WebRTC設定を取得中');
  const config=await api('/config',{},20000);if(!current(g))return;
  const conn=new RTCPeerConnection({iceServers:config.iceServers});pc=conn;
  let disconnectTimer=null;
  const transceiver=conn.addTransceiver('video',{direction:'recvonly'});
  conn.addTransceiver('audio',{direction:'recvonly'});
  // Prefer H.264 where advertised; preserve the remaining negotiated codecs.
  try{
    const codecs=RTCRtpReceiver.getCapabilities('video')?.codecs||[];
    const preferred=codecs.filter(c=>c.mimeType.toLowerCase()==='video/h264');
    if(preferred.length&&transceiver.setCodecPreferences)transceiver.setCodecPreferences([...preferred,...codecs.filter(c=>c.mimeType.toLowerCase()!=='video/h264')]);
  }catch{}
  dc=conn.createDataChannel('control',{ordered:true});
  // Old hosts safely reject this optional channel. Reliable control still works.
  try{
    motionDc=conn.createDataChannel('motion',{ordered:false,maxRetransmits:0});
    motionDc.onclose=motionDc.onerror=()=>{if(current(g))motionSupported=false;};
  }catch{}
  dc.onopen=()=>{if(current(g)){channelReady=true;requestCapabilities();requestOptionalVideo();if(!videoReady)connectionProgress('映像の最初のフレームを待機中');markReady(g);renderAudio();}};
  dc.onmessage=e=>{
    if(!current(g)||typeof e.data!=='string'||e.data.length>64000)return;
    try{
      const data=JSON.parse(e.data);
      if(data.type==='screenroom-offer'){startBrowserVideo(data,g).catch(()=>closeBrowserVideo());return;}
      if(data.type==='screenroom-ice'){if(data.id===browserVideoId)queueBrowserIce(browserVideoIce,data.candidate);return;}
      if(data.type==='screenroom-available'){if(!browserVideoPeer&&!rawWanted){screenroomNote('Webページ方式（優先）：PCで開いた共有ページから画面全体を許可してください。自動で開かない場合はPCアプリの共有ボタンを押してください。');if(!videoReady)connectionProgress('操作通信接続済み・映像待機中');}return;}
      if(data.type==='screenroom-unavailable'){screenroomNote('Screenroom映像を開始できません。通常映像は利用できます。');return;}
      if(data.type==='screenroom-stop'){if(data.id===browserVideoId)closeBrowserVideo(false);return;}
      if(e.data.length>1024)return;
      if(data.type==='capabilities'){
        browserVideoSupported=data.screenroomVideo===true;
        if(!browserVideoSupported&&!browserVideoPeer)screenroomNote('Screenroom方式には対応PCアプリと単一ディスプレイが必要です。');
        rawSupported=data.rawVideo===true;updateRawButton();
        requestOptionalVideo();
        capabilitiesReceived=true;qualityAckSupported=data.qualityAck===true;
        nativeMaxFps=data.nativeMaxFps===60?60:30;
        qualityProfiles=Array.isArray(data.quality)?data.quality:[];
        qualitySupported=qualityProfiles.includes('balanced');
        fpsSupported=data.fpsControl===true;fpsSelector.disabled=!fpsSupported||alternateVideoSelected();
        // Profiles stay selectable; unsupported hosts are reported without resetting preferences.
        qualitySelector.disabled=false;
        // Keep the selected profile even when an older host cannot apply it.
        motionSupported=data.motion===true;
        audioCap=data.audio===true;renderAudio();
        cursorSupported=data.cursorSync===true;
        inputAckSupported=data.inputAck===true;keyboardExtended=data.keyboardExtended===true;remotePlatform=typeof data.platform==='string'?data.platform:'';keyboardForwarder?.update();
        if(inputAckSupported)inputNote('操作通信：応答確認に対応');
        if(cursorEpoch===0&&validPoint(data.cursor))updateCursor(data.cursor,false);
        if(mode==='trackpad'||padVisible)requestCursor();
        $('qualityNote').textContent=qualitySupported?'選択した画質は接続中に変更できます。':'PCアプリを更新すると画質を変更できます。';
        setQuality();
        applyFps();
      }else if(data.type==='quality-ack'){
        handleQualityAck(data);
      }else if(data.type==='input-ack'){
        const info=inputReceipts.reply(data.ack);
        if(!info)return;
        if(data.result==='ignored'&&info.kind==='move')return;
        if(data.result==='ok'){
          const now=performance.now(),elapsed=now-info.at;
          if(Number.isFinite(elapsed)&&elapsed>=0){inputLatency=inputLatency===null?elapsed:inputLatency*.7+elapsed*.3;inputLatencyAt=now;}
          if(now-lastInputWarning>2500&&$('inputStatus').textContent!=='操作通信：PCの入力処理が応答')inputNote('操作通信：PCの入力処理が応答');
        }else{
          lastInputWarning=performance.now();
          const messages={'busy':'PC側の入力処理が混雑しています。','held':'ドラッグ状態が残っています。「操作を復旧」を押してください。','os-error':'PC側で入力処理に失敗しました。Windowsの許可状態を確認してください。','closed':'PC側の操作セッションが終了しています。','invalid':'PC側が入力を受け付けませんでした。','ignored':'操作信号が処理されませんでした。'};
          inputNote(messages[data.result]||'PCの入力処理でエラーが発生しました。',true);
          if(data.result==='closed')finish('PC側の操作セッションが終了しました。再接続します。',true);
        }
      }else if(data.type==='audio-state'){
        if(data.state==='error'){
          audioAttempt++;audioOn=false;remoteAudio.muted=true;remoteAudio.pause();
          renderAudio('PCのスピーカー音声を取得できません。再試行できます。');
        }else if(data.state==='on'&&audioOn)renderAudio('PCの音声を受信中');
        else if(data.state==='off'&&!audioOn)renderAudio();
      }else if(data.type==='cursor'){
        if(inputHealth.reply(data.request))return;
        if(cursorQuery&&data.request===cursorQuery.request){
          if(cursorQuery.epoch===cursorEpoch&&cursorQuery.seq===pointerSeq&&validPoint(data.cursor))updateCursor(data.cursor,false);
          cursorQuery=null;
        }
      }
    }catch{}
  };
  statsTimer=setInterval(()=>updateStats(g),1000);
  inputTimer=setInterval(()=>watchInput(g),500);
  dc.onclose=()=>{if(current(g))finish('操作接続が切断されました。再接続します。',true);};
  dc.onerror=()=>{if(current(g))finish('操作通信でエラーが発生しました。',true);};
  conn.ontrack=e=>{
    if(!current(g))return;
    if(e.track.kind==='audio'){
      // Separate media elements keep autoplay restrictions from interrupting video.
      remoteAudio.srcObject=new MediaStream([e.track]);
      remoteAudio.muted=true;audioRemote=true;renderAudio();
      e.track.addEventListener('ended',()=>{
        if(!current(g))return;
        if(audioOn&&!audioCommand(false)){finish('音声停止のため接続を終了しました。',true);return;}
        resetAudio();renderAudio('PC音声が停止しました。映像と操作は継続します。');
      },{once:true});
      return;
    }
    if(e.track.kind!=='video')return;
    e.track.addEventListener('ended',()=>{if(!current(g))return;mainVideoStream=null;if(!browserVideoActive&&!rawActive&&!rawFrozen)finish('PCの映像が停止しました。',true);},{once:true});
    // A supported receiver may reduce buffering; never depend on this experimental setting.
    preferLowLatency(e.receiver);
    // The default connection keeps the original PC-LINK playback path.
    mainVideoStream=new MediaStream([e.track]);
    if(browserVideoActive||rawActive||rawFrozen)return;
    connectionProgress('映像を受信中');
    video.muted=true;video.playsInline=true;
    video.srcObject=mainVideoStream;
    startFrameWatch(g);
    Promise.resolve(video.play()).catch(()=>{if(current(g)&&video.srcObject===mainVideoStream){$('sessionStatus').textContent='映像の再生ボタンを押してください。';$('playVideo').hidden=false;}});
  };
  conn.oniceconnectionstatechange=()=>{
    if(!current(g)||ready)return;
    if(conn.iceConnectionState==='checking')connectionProgress('端末間ICE接続を確認中');
    else if(['connected','completed'].includes(conn.iceConnectionState)&&!channelReady)connectionProgress('ICE接続済み・操作通信を待機中');
    else if(conn.iceConnectionState==='failed')finish('端末間ICE接続に失敗しました。ネットワークの接続状態を確認してください [RTC-ICE]。',true);
  };
  conn.onconnectionstatechange=()=>{
    clearTimeout(disconnectTimer);disconnectTimer=null;
    if(!current(g))return;
    if(conn.connectionState==='disconnected'){
      // ICE can briefly disconnect on iPad when the network path changes.
      disconnectTimer=setTimeout(()=>{if(current(g)&&conn.connectionState==='disconnected')finish('端末間の通信が切断されました。',true);},8000);
    }else if(['failed','closed'].includes(conn.connectionState))finish('端末間の通信が切断されました。',true);
  };
  connectionProgress('端末間の接続候補を取得中');
  await conn.setLocalDescription(await conn.createOffer());await ensureGathered(conn);
  if(!current(g))return;offerSent=true;connectionProgress('PCの接続応答を待機中');await signal({type:'offer',sdp:conn.localDescription.sdp});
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
    connectionProgress('端末間WebRTC接続中');
    try{await pc.setRemoteDescription({type:'answer',sdp:d.sdp});}
    catch{throw new Error('接続情報を読み取れませんでした [RTC-ANSWER]。再接続します。');}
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
    let ack=0,readFailures=0;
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
        readFailures=0;
      }catch(e){
        if(!current(g)||pollId!==id)return;
        const transient=!e.status||e.status>=500||e.code==='POLL_BUSY';
        if(!transient||++readFailures>3)throw e;
        // The server retains unacknowledged messages; retry only the idempotent read.
        await new Promise(resolve=>setTimeout(resolve,500*readFailures));
        continue;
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
  connectionStep='接続管理（'+transportLabel()+'）';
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
function stopFrameWatch(){
  lastFrameTime=-1;lastFrameCount=null;lastPresentedAt=-Infinity;
  if(frameWatch!==null&&frameWatchVideo){
    try{frameWatchVideo.cancelVideoFrameCallback?.(frameWatch);}catch{}
  }
  frameWatch=null;frameWatchVideo=null;videoLatency=null;videoLatencyAt=-Infinity;
}
function freshFrame(g,now=performance.now()){
  if(rawActive||rawFrozen||!current(g)||!pc||!video.srcObject||document.hidden||video.paused||video.ended||video.readyState<2||!video.videoWidth)return;
  inputHealth.frame(now);
  if(browserVideoAwaiting){
    browserVideoAwaiting=false;clearTimeout(browserVideoTimer);browserVideoTimer=null;
    if(!sendBrowserVideo('screenroom-ready',browserVideoId)){closeBrowserVideo();return;}
  }else if(!browserVideoPeer&&browserVideoTimer){
    clearTimeout(browserVideoTimer);browserVideoTimer=null;
  }
  if(!videoReady){
    videoReady=true;
    $('screenPlaceholder').hidden=true;$('playVideo').hidden=true;
    markReady(g);
  }
}
function observePlayback(g){
  if(rawActive||rawFrozen||!current(g)||!pc||!video.srcObject||video.paused||video.ended||video.readyState<2||!video.videoWidth)return;
  let count=null;
  try{
    const q=video.getVideoPlaybackQuality?.();
    if(Number.isFinite(q?.totalVideoFrames))count=q.totalVideoFrames-(q.droppedVideoFrames||0);
    else if(Number.isFinite(video.webkitDecodedFrameCount))count=video.webkitDecodedFrameCount;
  }catch{}
  const time=video.currentTime;
  // A decoder counter may reset during renegotiation or be frozen on Safari.
  const counterAdvanced=count!==null&&count>0&&(lastFrameCount===null||count!==lastFrameCount);
  const timeAdvanced=Number.isFinite(time)&&(lastFrameTime<0||time>lastFrameTime);
  const advanced=counterAdvanced||((!videoReady||count===null||count===0)&&timeAdvanced);
  lastFrameCount=count;lastFrameTime=time;
  const now=performance.now();
  // If the frame callback stops firing on Safari, actual playback progress is a backup.
  if(advanced&&(inputHealth.lastFrame===null||now-lastPresentedAt>=700))freshFrame(g,now);
}
function startFrameWatch(g){
  stopFrameWatch();inputHealth.resetVideo();
  if(typeof video.requestVideoFrameCallback!=='function')return;
  frameWatchVideo=video;
  const stream=video.srcObject;
  const onFrame=(now,metadata)=>{
    // An old callback must not clear the current session's callback handle.
    if(!current(g)||video.srcObject!==stream||frameWatchVideo!==video)return;
    frameWatch=null;lastPresentedAt=performance.now();
    const capture=metadata?.captureTime,display=metadata?.expectedDisplayTime;
    if(Number.isFinite(capture)&&Number.isFinite(display)&&display>=capture&&display-capture<30000){
      const elapsed=display-capture;
      videoLatency=videoLatency===null?elapsed:videoLatency*.9+elapsed*.1;videoLatencyAt=lastPresentedAt;
    }
    freshFrame(g,lastPresentedAt);
    if(!current(g)||video.srcObject!==stream||frameWatchVideo!==video)return;
    try{frameWatch=video.requestVideoFrameCallback(onFrame);}catch{frameWatchVideo=null;}
  };
  try{frameWatch=video.requestVideoFrameCallback(onFrame);}catch{frameWatchVideo=null;}
}
function watchInput(g){
  if(!current(g)||document.hidden||!pc)return;
  // Watch the first frame too; otherwise a missed Safari playback event can
  // leave the session permanently waiting for its own ready flag.
  observePlayback(g);
  if(dc?.readyState==='open'&&!channelReady){channelReady=true;markReady(g);renderAudio();}
  requestOptionalVideo();
  const now=performance.now();
  requestCapabilities(now);flushQuality(now);
  if(!ready){
    // Safari may require a second playback attempt after the video track becomes live.
    if(video.srcObject&&video.paused&&now-lastPlayAttempt>=2000){
      lastPlayAttempt=now;
      Promise.resolve(video.play()).catch(()=>{if(current(g))$('playVideo').hidden=false;});
    }
    return;
  }
  if(inputReceipts.overdue(now)){
    finish('PCの入力処理の応答が途切れました。再接続します。',true);return;
  }
  if(rawActive||rawFrozen){
    inputHealth.frame(now);
    if(rawActive&&now-rawLastFrame>10000&&videoReady){release();videoReady=false;setInputEnabled(false);drawCursor();}
  }
  const health=inputHealth.inspect(now,{open:dc?.readyState==='open',canProbe:cursorSupported,bufferedAmount:dc?.bufferedAmount||0});
  if(browserVideoActive&&inputHealth.lastFrame!==null&&now-inputHealth.lastFrame>=9000){
    closeBrowserVideo();return;
  }
  if(health.restart){
    const reason=health.restart==='video'?'映像の受信が停止しました。':health.restart==='backlog'?'操作通信が混雑しています。':'PCの操作応答が停止しました。';
    finish(reason+'自動で再接続します。',true);return;
  }
  if(health.videoStalled){
    if(videoReady){
      release();videoReady=false;drawCursor();setInputEnabled(false);
      $('connectionDot').classList.remove('online');
      $('sessionStatus').textContent='映像の回復を待っています…';
    }
    if(now-lastPlayAttempt>=2000){
      lastPlayAttempt=now;
      Promise.resolve(video.play()).catch(()=>{if(current(g))$('playVideo').hidden=false;});
    }
  }
  if(health.probeDue){
    // Cursor query is supported by existing desktop apps. No extra host update is needed.
    // A release is sent only if neither input surface is holding a drag.
    if(!pointer?.drag&&!pad.dragging&&!directTouch.dragging)send({type:'release'});
    const request=++cursorRequest;
    try{
      dc.send(JSON.stringify({type:'cursor',request}));
      inputHealth.sent(request,now);
    }catch{finish('操作通信が停止しました。自動で再接続します。',true);}
  }
}
for(const event of ['playing','timeupdate','loadeddata','canplay'])video.addEventListener(event,()=>observePlayback(generation));
$('playVideo').addEventListener('click',()=>{const g=generation;video.play().catch(()=>{if(current(g))$('sessionStatus').textContent='映像を再生できません [RTC-PLAY]。';});});
function videoGeometry(){
  const canvas=rawActive||rawFrozen?rawCanvas():null;
  return canvas?TouchpadGesture.fitVideoRect(canvas.getBoundingClientRect(),canvas.width,canvas.height):TouchpadGesture.fitVideoRect(video.getBoundingClientRect(),video.videoWidth,video.videoHeight);
}
function pos(e,clamp=false){
  return TouchpadGesture.videoPoint(videoGeometry(),e.clientX,e.clientY,clamp);
}
function scheduleCursorDraw(){
  if(cursorDrawRaf)return;
  cursorDrawRaf=requestAnimationFrame(()=>{cursorDrawRaf=0;drawCursor();});
}
function drawCursor(){
  if(cursorDrawRaf){cancelAnimationFrame(cursorDrawRaf);cursorDrawRaf=0;}
  const el=$('remoteCursor');
  if((!padVisible&&mode!=='trackpad')||!videoReady){el.hidden=true;return;}
  const r=videoGeometry();
  if(!r){el.hidden=true;return;}
  const parent=screen.getBoundingClientRect();
  const x=r.left-parent.left-screen.clientLeft+cursor.x*r.w-2;
  const y=r.top-parent.top-screen.clientTop+cursor.y*r.h-1;
  const transform='translate3d('+x+'px,'+y+'px,0)';
  if(el.hidden)el.hidden=false;
  if(el.style.transform!==transform)el.style.transform=transform;
}
function padMove(dx,dy,drag){
  const r=videoGeometry();if(!r||!videoReady)return;
  const gain=Number($('sensitivity').value)||1.5;
  const p={x:clamp01(cursor.x+dx*gain/r.w),y:clamp01(cursor.y+dy*gain/r.h)};
  // Ordinary finger motion is latest-only; drag retains reliable button ordering.
  queueMotion(p,!drag);
}
function padClick(button){
  clearMotion();send({type:'click',button,...cursor});
}
function padDown(){
  clearMotion();return send({type:'down',...cursor});
}
function padUp(){
  clearMotion();send({type:'up',...cursor});send({type:'release'});
}
const pad=new TouchpadGesture({
  move:padMove,click:padClick,down:padDown,up:padUp,cancel:()=>send({type:'release'}),
  scroll:(dx,dy)=>send({type:'scroll',dx,dy})
});
function isFull(){return document.fullscreenElement===remoteSurface||document.webkitFullscreenElement===remoteSurface||remoteSurface.classList.contains('expanded');}
function absolutePoint(x,y,clamp=false){return TouchpadGesture.videoPoint(videoGeometry(),x,y,clamp);}
const directTouch=new TouchpadGesture.DirectTouchGesture({
  point:(x,y)=>absolutePoint(x,y),
  down:(x,y)=>{const p=absolutePoint(x,y);clearMotion();return !!p&&send({type:'down',...p});},
  move:(x,y)=>{const p=absolutePoint(x,y,true);if(p)queueMotion(p,!directTouch.dragging);},
  up:(x,y)=>{const p=absolutePoint(x,y,true);clearMotion();if(p)send({type:'up',...p});send({type:'release'});},
  release:()=>{clearMotion();send({type:'release'});},
  anchor:(x,y)=>{const p=absolutePoint(x,y,true);clearMotion();if(p)send({type:'move',...p});},
  scroll:(dx,dy)=>send({type:'scroll',dx,dy}),
  click:(button,x,y)=>{const p=absolutePoint(x,y);clearMotion();if(p)send({type:'click',button,...p});}
});
function setMode(m){
  release();mode=m;
  document.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===mode)));
  $('trackpadSettings').hidden=mode!=='trackpad'&&!padVisible;
  $('padHint').hidden=mode!=='trackpad';
  screen.classList.toggle('trackpad-mode',mode==='trackpad');
  drawCursor();
  if(mode==='trackpad'||padVisible)requestCursor();
}
function setPadVisible(value,save=true){
  release();padVisible=Boolean(value);
  $('dedicatedPad').hidden=!padVisible;
  remoteSurface.classList.toggle('has-pad',padVisible);
  for(const id of ['togglePad','togglePadFull']){
    const b=$(id);b.textContent=padVisible?'パッドを隠す':'パッドを表示';
    b.setAttribute('aria-expanded',String(padVisible));
  }
  $('trackpadSettings').hidden=!padVisible&&mode!=='trackpad';
  if(save){try{localStorage.setItem('pc-link-dedicated-pad',padVisible?'shown':'hidden');}catch{}}
  drawCursor();if(padVisible)requestCursor();
}
for(const id of ['togglePad','togglePadFull'])$(id).addEventListener('click',()=>setPadVisible(!padVisible,!fullscreenControls?.active()));
$('hidePad').addEventListener('click',()=>setPadVisible(false,!fullscreenControls?.active()));
$('recoverInput').addEventListener('click',()=>{
  if(!pc)return;
  release();
  // Never replay a click or keystroke when its execution was uncertain.
  inputReceipts.clear();lastInputWarning=-Infinity;
  setMode(preferredMode);
  if(dc?.readyState!=='open'&&ready){finish('操作通信を再接続します。',true);return;}
  if(video.paused&&video.srcObject){
    const g=generation;
    Promise.resolve(video.play()).catch(()=>{if(current(g))$('playVideo').hidden=false;});
  }
  observePlayback(generation);
  if(videoReady&&dc?.readyState==='open'){
    channelReady=true;markReady(generation);requestCursor();
    inputNote('操作状態を初期化しました。もう一度操作してください。');
  }else inputNote('映像・操作通信の準備を確認しています…');
  watchInput(generation);
});
$('reloadPage').addEventListener('click',()=>window.location.reload());
for(const [id,button] of [['padLeft','left'],['padRight','right']]){
  $(id).addEventListener('click',()=>{
    if(!videoReady||dc?.readyState!=='open')return;
    release();padClick(button);
  });
}
document.querySelectorAll('[data-mode]').forEach(b=>b.addEventListener('click',()=>{
  const m=b.dataset.mode;
  if(m==='trackpad'||m==='tap'){
    preferredMode=m;try{localStorage.setItem('pc-link-pointer-mode',m);}catch{}
  }
  setMode(m);
}));
const sensitivity=$('sensitivity');
try{
  const n=Number(localStorage.getItem('pc-link-pad-sensitivity'));
  if(Number.isFinite(n)&&n>=.5&&n<=3)sensitivity.value=String(n);
}catch{}
function updateSensitivity(){
  $('sensitivityValue').textContent=Number(sensitivity.value).toFixed(1)+'×';
  try{localStorage.setItem('pc-link-pad-sensitivity',sensitivity.value);}catch{}
}
sensitivity.addEventListener('input',updateSensitivity);updateSensitivity();
const sizeSlider=$('displaySize');
let manualSize=false,screenSize=100;
try{
  const pref=localStorage.getItem('pc-link-display-size');
  if(pref!==null&&pref!=='auto'&&pref.trim()!==''&&Number.isFinite(Number(pref))){
    screenSize=TouchpadGesture.displaySize(pref);manualSize=true;
  }
}catch{}
function syncDisplayRatio(){
  const canvas=rawActive||rawFrozen?rawCanvas():null;
  const width=canvas?canvas.width:video.videoWidth,height=canvas?canvas.height:video.videoHeight;
  if(width>0&&height>0)remoteSurface.style.setProperty('--display-ratio',width+' / '+height);
  drawCursor();
}
function applyDisplaySize(value,manual,save=true){
  const next=TouchpadGesture.displaySize(value);
  if(next!==screenSize||Boolean(manual)!==manualSize)release();
  screenSize=next;manualSize=Boolean(manual);
  sizeSlider.value=String(screenSize);
  sizeSlider.setAttribute('aria-valuetext',screenSize+'パーセント');
  remoteSurface.classList.toggle('manual-display',manualSize);
  remoteSurface.style.setProperty('--display-size',screenSize+'%');
  $('displaySizeValue').textContent=manualSize?screenSize+'%':'自動';
  $('sizeAuto').setAttribute('aria-pressed',String(!manualSize));
  $('sizeSmaller').disabled=manualSize&&screenSize<=35;
  $('sizeLarger').disabled=manualSize&&screenSize>=100;
  if(save){try{localStorage.setItem('pc-link-display-size',manualSize?String(screenSize):'auto');}catch{}}
  syncDisplayRatio();
}
sizeSlider.addEventListener('input',()=>applyDisplaySize(sizeSlider.value,true));
sizeSlider.addEventListener('change',()=>applyDisplaySize(sizeSlider.value,true));
$('sizeSmaller').addEventListener('click',()=>applyDisplaySize((manualSize?screenSize:100)-5,true));
$('sizeLarger').addEventListener('click',()=>applyDisplaySize(manualSize?screenSize+5:100,true));
$('sizeAuto').addEventListener('click',()=>applyDisplaySize(100,false));
if(typeof ResizeObserver!=='undefined')new ResizeObserver(drawCursor).observe(screen);
window.addEventListener('resize',drawCursor);
video.addEventListener('resize',syncDisplayRatio);
video.addEventListener('loadedmetadata',syncDisplayRatio);
document.addEventListener('fullscreenchange',()=>{release();drawCursor();});
function capturePointer(surface,id){
  if(typeof id==='number'){try{surface.setPointerCapture(id);}catch{}}
}
function pointerDown(e,surface=screen){
  if(e.target.closest?.('button')||!videoReady||dc?.readyState!=='open')return false;
  if(surface===padArea&&!padVisible)return false;
  if(e.pointerType==='mouse'&&e.button!==0&&e.button!==2)return false;
  // A new primary PointerEvent starts fresh if no native touch is active.
  if(typeof e.pointerId==='number'&&e.isPrimary&&!touchContacts.ids.size)release();
  if(surface===screen&&e.pointerType==='touch'&&(directTouch.points.size||isFull()&&mode!=='trackpad')){
    if(pointer||pad.points.size||padRightPointer)return false;
    if(!directTouch.down(e.pointerId,e.clientX,e.clientY,performance.now(),mode))return false;
    e.preventDefault();capturePointer(screen,e.pointerId);
    clearTimeout(directHoldTimer);directHoldTimer=null;
    if(directTouch.points.size===1&&mode==='tap')directHoldTimer=setTimeout(()=>{
      directHoldTimer=null;if(videoReady&&isFull())directTouch.hold(performance.now());
    },430);
    return true;
  }
  if(directTouch.points.size)return false;
  const relative=surface===padArea||(mode==='trackpad'&&e.pointerType!=='mouse');
  if(relative){
    if(pointer||padRightPointer||(padSurface&&padSurface!==surface))return false;
    if(e.pointerType==='mouse'&&e.button===2){
      if(surface!==padArea||pad.points.size)return false;
      e.preventDefault();padRightPointer={id:e.pointerId,x:e.clientX,y:e.clientY,moved:false};
      capturePointer(surface,e.pointerId);return true;
    }
    // Touch, pen and mouse use the same relative gesture engine on the dedicated area.
    if(e.pointerType==='mouse'&&pad.points.size)return false;
    e.preventDefault();padSurface=surface;
    capturePointer(surface,e.pointerId);
    pad.down(e.pointerId,e.clientX,e.clientY,performance.now());
    if(surface===padArea)padArea.classList.add('active');
    clearTimeout(padTimer);padTimer=null;
    if(pad.points.size===1&&!pad.multi)padTimer=setTimeout(()=>{
      padTimer=null;if(videoReady&&padSurface===surface)pad.hold(performance.now());
    },430);
    return true;
  }
  if(pointer||!e.isPrimary||pad.points.size||padRightPointer)return false;
  const p=pos(e);if(!p)return false;
  e.preventDefault();
  if(e.pointerType==='mouse')screen.focus({preventScroll:true});
  capturePointer(screen,e.pointerId);
  pointer={id:e.pointerId,x:e.clientX,y:e.clientY,lastY:e.clientY,drag:e.pointerType==='mouse'||mode==='drag',mouse:e.pointerType==='mouse',right:e.button===2,moved:false};
  if(pointer.drag){clearMotion();pointer.drag=send({type:'down',button:pointer.right?'right':'left',...p});if(!pointer.drag){pointer=null;return false;}}
  else if(!pointer.right&&(mode==='move'||mode==='scroll'))send({type:'move',...p});
  return true;
}
function pointerMove(e){
  if(!videoReady)return;
  if(directTouch.points.has(e.pointerId)){e.preventDefault();directTouch.move(e.pointerId,e.clientX,e.clientY);return;}
  if(pad.points.has(e.pointerId)){
    if(e.pointerType==='mouse'&&e.buttons===0){release();return;}
    e.preventDefault();pad.move(e.pointerId,e.clientX,e.clientY);return;
  }
  if(padRightPointer?.id===e.pointerId){
    if(e.pointerType==='mouse'&&e.buttons===0){release();return;}
    if(Math.hypot(e.clientX-padRightPointer.x,e.clientY-padRightPointer.y)>7)padRightPointer.moved=true;
    return;
  }
  if(!pointer)return;
  if(pointer.id!==e.pointerId)return;
  if(e.pointerType==='mouse'&&e.buttons===0){release();return;}
  if(Math.hypot(e.clientX-pointer.x,e.clientY-pointer.y)>7)pointer.moved=true;
  const now=performance.now();if(now-lastMove<8)return;lastMove=now;
  if(pointer.drag||(!pointer.right&&mode==='move')){const p=pos(e,true);if(p)queueMotion(p,!pointer.drag);}
  else if(!pointer.right&&mode==='scroll'){const delta=e.clientY-pointer.lastY;if(Math.abs(delta)>12){send({type:'scroll',dy:Math.max(-5,Math.min(5,Math.round(delta/20)||Math.sign(delta)))});pointer.lastY=e.clientY;}}
}
function pointerUp(e){
  if(directTouch.points.has(e.pointerId)){
    clearTimeout(directHoldTimer);directHoldTimer=null;e.preventDefault();
    const finalMove=directTouch.mode==='move'&&!directTouch.multi&&!directTouch.dragging;
    directTouch.up(e.pointerId,e.clientX,e.clientY,performance.now());
    if(finalMove){const p=absolutePoint(e.clientX,e.clientY,true);clearMotion();if(p)send({type:'move',...p},{finalMove:true});}
    return;
  }
  if(padRightPointer?.id===e.pointerId){
    const previous=padRightPointer;padRightPointer=null;e.preventDefault();
    if(!previous.moved&&Math.hypot(e.clientX-previous.x,e.clientY-previous.y)<=7)padClick('right');
    return;
  }
  if(pad.points.has(e.pointerId)){
    clearTimeout(padTimer);padTimer=null;
    const finalMove=!pad.multi&&!pad.dragging&&pad.moved;
    e.preventDefault();pad.up(e.pointerId,e.clientX,e.clientY,performance.now());
    if(!pad.points.size){
      padSurface=null;padArea.classList.remove('active');
      if(finalMove||pendingMove){const last=pendingMove?.p||cursor;clearMotion();send({type:'move',...last},{finalMove:true});}
    }
    return;
  }
  if(!pointer||pointer.id!==e.pointerId)return;const p=pos(e,pointer.drag);
  clearMotion();
  if(pointer.drag){if(p)send({type:'up',...p});send({type:'release'});}
  else if(p&&!pointer.right&&mode==='move')send({type:'move',...p},{finalMove:true});
  else if(p&&!pointer.moved&&(pointer.right||mode==='tap'||mode==='right'||mode==='trackpad'))send({type:'click',button:pointer.right||mode==='right'?'right':'left',...p});
  pointer=null;
}
function pointerCancelled(e){
  if(directTouch.points.has(e.pointerId)||pad.points.has(e.pointerId)||pointer?.id===e.pointerId||padRightPointer?.id===e.pointerId)release();
}
function pointerOnly(handler){
  return e=>{if(!(nativeTouch&&(e.pointerType==='touch'||e.sourceCapabilities?.firesTouchEvents)))handler(e);};
}
for(const surface of [screen,padArea]){
  surface.addEventListener('pointerdown',pointerOnly(e=>pointerDown(e,surface)));
  surface.addEventListener('lostpointercapture',pointerOnly(pointerCancelled));
  surface.addEventListener('contextmenu',e=>e.preventDefault());
}
window.addEventListener('pointermove',pointerOnly(pointerMove),true);
screen.addEventListener('pointermove',pointerOnly(e=>{
  if(videoReady&&e.pointerType==='mouse'&&!e.buttons&&!pointer&&!pad.points.size&&!padRightPointer&&!directTouch.points.size){
    const p=pos(e);if(p)queueMotion(p,true);
  }
}));
window.addEventListener('pointerup',pointerOnly(pointerUp),true);
setInterval(()=>{if(pointer?.mouse&&pointer.drag&&dc?.readyState==='open')send({type:'hold'});},2000);
window.addEventListener('pointercancel',pointerOnly(pointerCancelled),true);
if(nativeTouch){
  const list=t=>Array.from(t||[]);
  const touchId=t=>'touch:'+t.identifier;
  const ids=t=>list(t).map(touchId);
  function adapt(event,t){
    const id=touchId(t);
    return {pointerId:id,pointerType:'touch',button:0,buttons:1,isPrimary:!pointer||pointer.id===id,
      clientX:t.clientX,clientY:t.clientY,target:t.target||event.target,preventDefault:()=>event.preventDefault()};
  }
  for(const surface of [screen,padArea]){
    surface.addEventListener('touchstart',e=>{
      if(e.target.closest?.('button')||!videoReady||dc?.readyState!=='open')return;
      const changed=list(e.changedTouches).filter(t=>surface.contains(t.target||e.target));
      if(!changed.length)return;
      touchContacts.begin(ids(e.touches),ids(changed));
      e.preventDefault();
      for(const t of changed){
        if(pointerDown(adapt(e,t),surface))touchContacts.add(touchId(t));
      }
    },{passive:false});
  }
  window.addEventListener('touchmove',e=>{
    if(!touchContacts.ids.size)return;
    if(!touchContacts.reconcile(ids(e.touches)))return;
    const changed=list(e.changedTouches).filter(t=>touchContacts.has(touchId(t)));
    if(!changed.length)return;
    e.preventDefault();
    for(const t of changed)pointerMove(adapt(e,t));
  },{capture:true,passive:false});
  window.addEventListener('touchend',e=>{
    if(!touchContacts.ids.size)return;
    const changed=list(e.changedTouches).filter(t=>touchContacts.has(touchId(t)));
    if(!touchContacts.reconcile(ids(e.touches),ids(changed)))return;
    if(!changed.length)return;
    e.preventDefault();
    for(const t of changed){
      pointerUp(adapt(e,t));touchContacts.remove(touchId(t));
    }
    if(!touchContacts.ids.size&&(pointer||pad.points.size||directTouch.points.size))release();
  },{capture:true,passive:false});
  window.addEventListener('touchcancel',e=>{
    if(touchContacts.ids.size&&(!e.changedTouches?.length||list(e.changedTouches).some(t=>touchContacts.has(touchId(t)))))release();
  },{capture:true,passive:false});
}
window.addEventListener('blur',release);
function wheelScroll(e,surface){
  if(!videoReady||dc?.readyState!=='open')return;
  const p=surface===screen?pos(e):null;
  if(surface===screen&&!p)return;
  e.preventDefault();clearMotion();
  send({type:'move',...(p||cursor)});
  const delta=v=>v?-Math.max(-5,Math.min(5,Math.round(v/(e.deltaMode===1?3:50))||Math.sign(v))):0;
  if(e.deltaX||e.deltaY)send({type:'scroll',dx:delta(e.deltaX),dy:delta(e.deltaY)});
}
screen.addEventListener('wheel',e=>wheelScroll(e,screen),{passive:false});
padArea.addEventListener('wheel',e=>wheelScroll(e,padArea),{passive:false});
function setExpanded(on){
  remoteSurface.classList.toggle('expanded',on);
  document.documentElement.classList.toggle('pc-link-expanded',on);
  if(on)fullscreenControls?.enter();else fullscreenControls?.leave();
  drawCursor();keyboardForwarder?.update();
}
async function exitFull(){
  release();
  if(document.fullscreenElement){try{await document.exitFullscreen();}catch{}}
  setExpanded(false);
}
$('exitFull').addEventListener('click',exitFull);
$('fullscreen').addEventListener('click',async()=>{
  if(document.fullscreenElement||remoteSurface.classList.contains('expanded')){await exitFull();return;}
  release();fullscreenControls?.enter();
  // Touch devices use a viewport overlay: Safari's native swipe-to-dismiss is not under our control.
  if(!RemoteKeyboard.prefersInPageFullscreen(navigator)&&remoteSurface.requestFullscreen){try{await remoteSurface.requestFullscreen();keyboardForwarder?.update();return;}catch{}}
  setExpanded(true);
});
function sendKey(key,extra=[]){if(!send({type:'key',key,mods:[...new Set([...mods,...extra])]}))return;mods.clear();document.querySelectorAll('[data-mod]').forEach(b=>b.setAttribute('aria-pressed','false'));}
document.querySelectorAll('[data-mod]').forEach(b=>b.addEventListener('click',()=>{const m=b.dataset.mod;mods.has(m)?mods.delete(m):mods.add(m);b.setAttribute('aria-pressed',String(mods.has(m)));}));
document.querySelectorAll('[data-key]').forEach(b=>b.addEventListener('click',()=>sendKey(b.dataset.key)));
$('textForm').addEventListener('submit',e=>{e.preventDefault();const t=$('text').value;if(t&&send({type:'text',text:t}))$('text').value='';});
keyboardForwarder=RemoteKeyboard.install({
  surface:remoteSurface,screen,
  canSend:()=>authenticated&&!$('workspace').hidden&&videoReady&&dc?.readyState==='open',
  send,extended:()=>keyboardExtended,hostPlatform:()=>remotePlatform,
  report:message=>inputNote(message,true)
});
fullscreenControls=TouchpadGesture.installFullscreenControls({surface:remoteSurface,getPad:()=>padVisible,setPad:setPadVisible,keyboard:()=>keyboardForwarder});
document.addEventListener('visibilitychange',()=>{
  if(document.hidden){finish('画面を離れたため接続を停止しました。');}
  else if(authenticated&&autoWanted)connect();
});
window.addEventListener('pagehide',()=>finish());
window.addEventListener('pageshow',e=>{if(e.persisted)initialize();});

setMode(preferredMode);setPadVisible(padVisible,false);applyDisplaySize(screenSize,manualSize,false);setInputEnabled(false);initialize();

