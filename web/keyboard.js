/* Foreground remote keyboard: scoped to the authenticated viewer, no global OS hooks. */
(function(root){
  'use strict';
  const basic=new Set(['Enter','Backspace','Tab','Escape','ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Delete','Home','End','PageUp','PageDown',' ']);
  const extra=new Set(['Insert','PrintScreen','Pause','CapsLock','NumLock','ScrollLock','ContextMenu']);
  const ignored=new Set(['Dead','Process','Unidentified','Compose','AltGraph','Fn','FnLock','Symbol','SymbolLock','Hyper','Super']);
  const punctuation={Minus:'-',Equal:'=',BracketLeft:'[',BracketRight:']',Backslash:'\\',Semicolon:';',Quote:"'",Comma:',',Period:'.',Slash:'/',Backquote:'\x60',IntlBackslash:'\\',IntlYen:'\\',NumpadDecimal:'.',NumpadAdd:'+',NumpadSubtract:'-',NumpadMultiply:'*',NumpadDivide:'/',NumpadEqual:'='};
  function baseKey(e){
    const k=e.key,code=e.code||'';
    if(/^[a-zA-Z0-9]$/.test(k))return k.toLowerCase();
    if(/^Key[A-Z]$/.test(code))return code.slice(-1).toLowerCase();
    if(/^(Digit|Numpad)[0-9]$/.test(code))return code.slice(-1);
    if(Object.prototype.hasOwnProperty.call(punctuation,code))return punctuation[code];
    if(typeof k==='string'&&/^[\x21-\x7e]$/.test(k))return k;
    return null;
  }
  function keyPacket(e,{mapping='ctrl',extended=false,standalone=false}={}){
    const k=e.key==='Spacebar'?' ':e.key;
    if(typeof k!=='string'||!k||e.isComposing||e.keyCode===229||ignored.has(k))return null;
    const altGraph=Boolean(e.getModifierState?.('AltGraph'));
    const mods=[];
    if(!altGraph&&e.ctrlKey)mods.push('Ctrl');
    if(!altGraph&&e.altKey)mods.push('Alt');
    if(e.shiftKey)mods.push('Shift');
    if(e.metaKey)mods.push(mapping==='ctrl'?'Ctrl':'Meta');
    const unique=[...new Set(mods)];
    const chord=unique.some(m=>m!=='Shift');
    if(['Control','Alt','Shift','Meta'].includes(k)){
      // A lone modifier is normally not forwarded; it becomes part of the next chord.
      // Standalone Win/Cmd can be requested explicitly with the shortcut menu.
      return standalone&&extended?{type:'key',key:({Control:'Ctrl',Alt:'Alt',Shift:'Shift',Meta:mapping==='ctrl'?'Ctrl':'Meta'})[k],mods:[]}:null;
    }
    if(basic.has(k)||/^F(?:[1-9]|1[0-2])$/.test(k)||
      (extended&&(extra.has(k)||/^F(?:1[3-9]|2[0-4])$/.test(k)))){
      // Shift+space and modified navigation keys are real shortcuts.
      return k===' '&&!unique.length?{type:'text',text:k}:{type:'key',key:k,mods:unique};
    }
    if(chord){
      const base=baseKey(e);
      if(base&&(/^[a-z0-9]$/.test(base)||extended))return {type:'key',key:base,mods:unique};
      return null;
    }
    if(Array.from(k).length===1&&!/[\x00-\x1f\x7f]/.test(k)){
      // Text uses the exact produced character, including Shift, CapsLock and layout.
      return {type:'text',text:k};
    }
    return null;
  }
  // Send hardware keys to the PC IME so its preedit appears on the PC at once.
  // Non-ASCII text still uses the browser's native input path when selected.
  function realtimeKeyPacket(e,options={}){
    const packet=keyPacket(e,options);
    if(!packet||packet.type==='key')return packet;
    const k=e.key==='Spacebar'?' ':e.key;
    if(k===' ')return {type:'key',key:' ',mods:e.shiftKey?['Shift']:[]};
    if(!/^[\x21-\x7e]$/.test(k))return packet;
    if(!e.code&&!/^[a-zA-Z0-9]$/.test(k))return packet;
    const base=baseKey(e);
    if(!base)return packet;
    const mods=e.shiftKey?['Shift']:[];
    return {type:'key',key:base,mods};
  }
  function isLocalEditor(target){
    return Boolean(target?.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]'));
  }
  function shouldForward({full,enabled,ready,hidden,localEditor}) {
    return full&&enabled&&ready&&!hidden&&!localEditor;
  }
  // Let iPadOS select its own keyboard. Do not turn Ctrl+Space, Globe or
  // Japanese language keys into remote shortcuts in native text mode.
  function isLanguageSwitch(e){
    return (e.ctrlKey&&!e.altKey&&!e.metaKey&&(e.key===' '||e.key==='Spacebar'||e.code==='Space'))||
      ['Globe','LanguageSwitch','Lang1','Lang2','Lang3','Lang4','Lang5','KanaMode','KanjiMode','HangulMode','HanjaMode','Eisu','Hiragana','Katakana','HiraganaKatakana','ZenkakuHankaku','Convert','NonConvert','CapsLock','ModeChange'].includes(e.key)||
      /^Lang[1-5]$/.test(e.code||'');
  }
  function isKanaKey(e){
    return e.code==='Lang1'||['KanaMode','Hiragana','HiraganaKatakana','Lang1'].includes(e.key);
  }
  // The field is a real editable control so the browser can run its native
  // IME. Only confirmed text is transmitted; candidate text stays local.
  class NativeIme {
    constructor({field,active,send,schedule=fn=>setTimeout(fn,0),cancel=clearTimeout,clock=()=>performance.now()}){
      this.field=field;this.active=active;this.send=send;this.schedule=schedule;this.cancelTimer=cancel;this.clock=clock;
      this.composing=false;this.endedAt=-Infinity;this.timer=null;this.finalText=null;this.lastFinal=null;
    }
    visual(on){this.field.classList.toggle('composing',on);}
    cancelPending(){if(this.timer!==null)this.cancelTimer(this.timer);this.timer=null;}
    clear(){this.cancelPending();this.composing=false;this.endedAt=-Infinity;this.finalText=null;this.lastFinal=null;this.field.value='';this.visual(false);}
    start(){
      if(!this.active())return;
      if(!this.composing)this.flush();
      this.composing=true;this.endedAt=-Infinity;this.lastFinal=null;this.visual(true);
    }
    end(e){
      if(!this.active()||!this.composing)return;
      this.composing=false;this.endedAt=this.clock();this.visual(false);
      // An empty compositionend is cancellation, not a confirmed string.
      if(e.data===''){this.cancelPending();this.finalText=null;this.field.value='';return;}
      this.finalText=typeof e.data==='string'?e.data:null;
      this.defer();
    }
    input(e){
      if(!this.active())return;
      if(this.composing||e.isComposing)return;
      // A few WebKit versions deliver a final input event after the scheduled
      // flush. Never send the same composition twice.
      if(this.finalText===null&&this.lastFinal!==null&&this.clock()-this.endedAt<150&&
        ['insertFromComposition','insertCompositionText'].includes(e.inputType)&&
        this.field.value===this.lastFinal){
        this.field.value='';return;
      }
      this.defer();
    }
    defer(){
      this.cancelPending();
      this.timer=this.schedule(()=>{this.timer=null;this.flush();});
    }
    flush(){
      this.cancelPending();
      if(!this.active()||this.composing)return false;
      // compositionend.data is the authoritative confirmed value if a browser
      // has not yet updated the editable field when compositionend fires.
      const text=this.finalText??this.field.value;
      if(this.finalText!==null)this.lastFinal=this.finalText;
      this.finalText=null;
      if(!text)return true;
      // Don't retry an uncertain transmission. Split at Unicode code points.
      this.field.value='';
      const chars=Array.from(text);
      for(let i=0;i<chars.length;i+=250){
        if(!this.send({type:'text',text:chars.slice(i,i+250).join(''),committed:true}))return false;
      }
      return true;
    }
    holdsKey(e){
      return this.composing||e.isComposing||e.keyCode===229||['Process','Dead','Unidentified','Compose'].includes(e.key);
    }
    suppressConfirm(e){
      // Safari may emit the confirming Enter key after compositionend.
      return e.key==='Enter'&&this.clock()-this.endedAt<90;
    }
  }
  const shortcuts={
    escape:{key:'Escape',mods:[]},
    switch:{key:'Tab',mods:['Alt']},
    nexttab:{key:'Tab',mods:['Ctrl']},
    close:{key:'F4',mods:['Alt']},
    copy:{key:'c',mods:['Ctrl']},
    paste:{key:'v',mods:['Ctrl']},
    undo:{key:'z',mods:['Ctrl']},
    desktop:{key:'d',mods:['Meta']},
    task:{key:'Escape',mods:['Ctrl','Shift']},
    win:{key:'Meta',mods:[]}
  };
  function install({surface,screen,canSend,send,extended=()=>false,hostPlatform=()=>'',report=()=>{}}){
    const $=id=>document.getElementById(id);
    const bar=$('fullKeyboard'),toggle=$('keyboardCapture'),mapping=$('commandMapping'),inputRoute=$('inputRoute'),textButton=$('keyboardTextToggle'),
      textForm=$('keyboardTextForm'),textField=$('keyboardText'),shortcut=$('remoteShortcut'),shortcutSend=$('sendShortcut'),nativeField=$('nativeKeyboardInput');
    let enabled=true,wasFull=false,wasReady=false,composing=false;
    const captured=new Set();
    const full=()=>document.fullscreenElement===surface||document.webkitFullscreenElement===surface||surface.classList.contains('expanded');
    const mode=()=>mapping.value==='auto'?(hostPlatform()==='Darwin'?'meta':'ctrl'):mapping.value;
    const useNative=()=>hostPlatform()!=='Windows'||inputRoute.value==='ipad';
    const nativeActive=()=>full()&&enabled&&canSend()&&!document.hidden&&useNative()&&textForm.hidden&&!nativeField.hidden&&document.activeElement===nativeField;
    const ime=new NativeIme({field:nativeField,active:nativeActive,send:dispatch});
    nativeField.addEventListener('compositionstart',()=>ime.start());
    nativeField.addEventListener('compositionend',e=>ime.end(e));
    nativeField.addEventListener('input',e=>{if(!useNative()){nativeField.value='';return;}ime.input(e);});
    nativeField.addEventListener('blur',()=>ime.clear());
    // If focus moves to another page control, a later remote click refocuses
    // the native field rather than starting a second composition session.
    function focusScreen(){
      if(full()&&enabled&&canSend()&&textForm.hidden&&!document.hidden){
        const target=nativeField;
        nativeField.hidden=false;
        if(document.activeElement!==target){try{target.focus({preventScroll:true});}catch{try{target.focus();}catch{}}}
      }
    }
    function closeText(){
      textForm.hidden=true;textButton.setAttribute('aria-expanded','false');textField.value='';composing=false;
    }
    function update(){
      const now=full(),ready=canSend()&&!document.hidden;
      bar.hidden=!now;
      const nativeOn=now&&ready&&enabled&&textForm.hidden;
      if(!nativeOn){ime.clear();nativeField.hidden=true;}else nativeField.hidden=false;
      toggle.textContent=enabled?'キーボード：PC':'キーボード：iPad';
      toggle.setAttribute('aria-pressed',String(enabled));
      textButton.disabled=!ready;mapping.disabled=!ready;inputRoute.disabled=!ready;inputRoute.hidden=hostPlatform()!=='Windows';shortcut.disabled=!ready;shortcutSend.disabled=!ready;
      textField.disabled=!ready;$('sendKeyboardText').disabled=!ready;
      if(!now||!ready){captured.clear();closeText();}
      if(now&&!wasFull){enabled=true;toggle.textContent='キーボード：PC';toggle.setAttribute('aria-pressed','true');closeText();focusScreen();}
      if(!now&&wasFull){enabled=true;captured.clear();}
      // Focus may remain on a local select until its change handler returns.
      if(now&&ready&&!wasReady&&textForm.hidden)focusScreen();
      if(now&&ready&&enabled&&textForm.hidden&&document.activeElement===nativeField&&!nativeOn)focusScreen();
      wasFull=now;wasReady=ready;
    }
    function dispatch(packet){
      if(!packet||!canSend()||document.hidden)return false;
      const sent=send(packet);
      if(!sent)report('キー入力を送信できませんでした。再試行してください。');
      return sent;
    }
    function cancel(e){
      if(e.cancelable)e.preventDefault();
      e.stopPropagation();
    }
    window.addEventListener('keydown',e=>{
      const native=e.target===nativeField&&full()&&enabled&&canSend()&&!document.hidden&&textForm.hidden&&!nativeField.hidden;
      if(e.defaultPrevented||!shouldForward({full:full(),enabled,ready:canSend(),hidden:document.hidden,localEditor:!native&&(isLocalEditor(e.target)||isLocalEditor(document.activeElement))}))return;
      if(native){
        if(!useNative()){
          if(isKanaKey(e)&&!e.repeat){cancel(e);if(e.code)captured.add(e.code);dispatch({type:'ime',mode:'kana'});return;}
          if(isLanguageSwitch(e))return;
          if(['Control','Alt','Shift','Meta'].includes(e.key))return;
          const packet=realtimeKeyPacket(e,{mapping:mode(),extended:extended()});
          if(!packet)return;
          cancel(e);
          if(e.code)captured.add(e.code);
          dispatch(packet);
          return;
        }
        // Never consume space, Enter, arrows or backspace while IME is composing.
        // Let iPadOS change its own layout, while independently enabling the
        // Windows IME for the remote field.
        if(hostPlatform()==='Windows'&&isKanaKey(e)&&!e.repeat){
          if(e.code)captured.add(e.code);
          if(ime.flush())dispatch({type:'ime',mode:'kana'});
          return;
        }
        if(isLanguageSwitch(e))return;
        if(!ime.composing&&ime.suppressConfirm(e)){cancel(e);return;}
        if(ime.holdsKey(e))return;
        if(['Control','Alt','Shift','Meta'].includes(e.key))return;
        const packet=keyPacket(e,{mapping:mode(),extended:extended()});
        // Printable keys must reach the editable field: it will send the actual
        // input event, including the selected language and keyboard layout.
        if(!packet||packet.type==='text')return;
        cancel(e);
        if(!ime.flush())return;
        if(e.code)captured.add(e.code);
        dispatch(packet);
        return;
      }
      if(hostPlatform()==='Windows'&&isKanaKey(e)&&!e.repeat){
        if(e.code)captured.add(e.code);
        dispatch({type:'ime',mode:'kana'});
        return;
      }
      if(hostPlatform()==='Windows'&&isLanguageSwitch(e))return;
      if(['Control','Alt','Shift','Meta'].includes(e.key)&&!e.isComposing){cancel(e);return;}
      const packet=hostPlatform()==='Windows'&&!useNative()?realtimeKeyPacket(e,{mapping:mode(),extended:extended()}):keyPacket(e,{mapping:mode(),extended:extended()});
      if(!packet)return;
      cancel(e);
      if(e.code)captured.add(e.code);
      dispatch(packet);
    },true);
    window.addEventListener('keyup',e=>{
      const known=e.code&&captured.delete(e.code);
      // Some iPadOS/Safari versions expose the hardware かな key only on keyup.
      if(hostPlatform()==='Windows'&&isKanaKey(e)&&full()&&enabled&&canSend()&&!document.hidden&&
        (e.target===screen||e.target===nativeField)){
        if(!known)dispatch({type:'ime',mode:'kana'});
        return;
      }
      if(known&&full()&&enabled&&(e.target===nativeField||!isLocalEditor(e.target)&&!isLocalEditor(document.activeElement)))cancel(e);
    },true);
    window.addEventListener('blur',()=>{captured.clear();ime.clear();});
    document.addEventListener('visibilitychange',update);
    for(const event of ['fullscreenchange','webkitfullscreenchange'])document.addEventListener(event,update);
    toggle.addEventListener('click',()=>{
      enabled=!enabled;captured.clear();
      if(!enabled){ime.clear();nativeField.blur();closeText();}
      update();if(enabled)focusScreen();
    });
    try{const value=localStorage.getItem('pc-link-command-mapping');if(['auto','ctrl','meta'].includes(value))mapping.value=value;}catch{}
    mapping.addEventListener('change',()=>{try{localStorage.setItem('pc-link-command-mapping',mapping.value);}catch{}focusScreen();});
    inputRoute.addEventListener('change',()=>{ime.clear();nativeField.blur();captured.clear();update();focusScreen();});
    textButton.addEventListener('click',()=>{
      if(!full()||!canSend())return;
      if(!textForm.hidden){closeText();focusScreen();return;}
      ime.clear();nativeField.blur();nativeField.hidden=true;
      textForm.hidden=false;textButton.setAttribute('aria-expanded','true');
      // A user gesture is required to open the iPad software keyboard.
      textField.focus();
    });
    textField.addEventListener('compositionstart',()=>{composing=true;});
    textField.addEventListener('compositionend',()=>{composing=false;});
    textForm.addEventListener('submit',e=>{
      e.preventDefault();if(!full()||composing||!textField.value)return;
      if(dispatch({type:'text',text:textField.value,committed:true})){closeText();focusScreen();}
    });
    $('cancelKeyboardText').addEventListener('click',()=>{closeText();focusScreen();});
    shortcutSend.addEventListener('click',()=>{
      if(!full()||!canSend())return;
      if(shortcut.value==='kana'){
        if(hostPlatform()!=='Windows'){report('PCかなはWindows専用です。');return;}
        dispatch({type:'ime',mode:'kana'});focusScreen();return;
      }
      const item=shortcut.value==='language'?{key:' ',mods:[hostPlatform()==='Darwin'?'Ctrl':'Meta']}:shortcuts[shortcut.value];if(!item)return;
      if(shortcut.value==='win'&&!extended()){report('Windowsキー単独の送信には新しいPCアプリが必要です。');return;}
      dispatch({type:'key',key:item.key,mods:[...item.mods]});focusScreen();
    });
    // Normal mode preserves screen-only typing; local inputs always remain local.
    screen.addEventListener('keydown',e=>{
      if(full()||e.defaultPrevented||!canSend()||document.hidden||isLocalEditor(e.target))return;
      const packet=keyPacket(e,{mapping:mode(),extended:extended()});
      if(packet){cancel(e);dispatch(packet);}
    });
    // Finish a confirmed buffer before a pointer action can change the remote target.
    // Unconfirmed text is discarded on target change rather than sent into another app.
    for(const area of [screen,$('padArea')]){
      const beforePointer=()=>{if(!nativeActive())return;if(ime.composing){ime.clear();nativeField.blur();}else ime.flush();};
      area.addEventListener('pointerdown',beforePointer,true);
      area.addEventListener('touchstart',beforePointer,{capture:true,passive:true});
    }
    // Recover focus after a user taps the remote picture or pad (not local settings).
    for(const area of [screen,$('padArea')]){
      area.addEventListener('pointerup',()=>{if(textForm.hidden)focusScreen();});
      area.addEventListener('touchend',()=>{if(textForm.hidden)focusScreen();},{passive:true});
    }
    return {update,focusScreen,reset:()=>{captured.clear();ime.clear();closeText();update();}};
  }
  function prefersInPageFullscreen(nav){
    return Number(nav?.maxTouchPoints)>0||/iPad|iPhone|iPod|Android/i.test(nav?.userAgent||'');
  }
  const api={keyPacket,realtimeKeyPacket,isLocalEditor,shouldForward,prefersInPageFullscreen,isLanguageSwitch,isKanaKey,NativeIme,install};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.RemoteKeyboard=api;
})(typeof globalThis!=='undefined'?globalThis:this);

