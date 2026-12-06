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
  function isLocalEditor(target){
    return Boolean(target?.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]'));
  }
  function shouldForward({full,enabled,ready,hidden,localEditor}) {
    return full&&enabled&&ready&&!hidden&&!localEditor;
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
    const bar=$('fullKeyboard'),toggle=$('keyboardCapture'),mapping=$('commandMapping'),textButton=$('keyboardTextToggle'),
      textForm=$('keyboardTextForm'),textField=$('keyboardText'),shortcut=$('remoteShortcut'),shortcutSend=$('sendShortcut');
    let enabled=true,wasFull=false,wasReady=false,composing=false;
    const captured=new Set();
    const full=()=>document.fullscreenElement===surface||document.webkitFullscreenElement===surface||surface.classList.contains('expanded');
    const mode=()=>mapping.value==='auto'?(hostPlatform()==='Darwin'?'meta':'ctrl'):mapping.value;
    function focusScreen(){
      if(full()&&enabled&&canSend()&&textForm.hidden&&!document.hidden){
        try{screen.focus({preventScroll:true});}catch{try{screen.focus();}catch{}}
      }
    }
    function closeText(){
      textForm.hidden=true;textButton.setAttribute('aria-expanded','false');textField.value='';composing=false;
    }
    function update(){
      const now=full(),ready=canSend()&&!document.hidden;
      bar.hidden=!now;
      toggle.textContent=enabled?'キーボード：PC':'キーボード：iPad';
      toggle.setAttribute('aria-pressed',String(enabled));
      textButton.disabled=!ready;mapping.disabled=!ready;shortcut.disabled=!ready;shortcutSend.disabled=!ready;
      textField.disabled=!ready;$('sendKeyboardText').disabled=!ready;
      if(!now||!ready){captured.clear();closeText();}
      if(now&&!wasFull){enabled=true;toggle.textContent='キーボード：PC';toggle.setAttribute('aria-pressed','true');closeText();focusScreen();}
      if(!now&&wasFull){enabled=true;captured.clear();}
      // Focus may remain on a local select until its change handler returns.
      if(now&&ready&&!wasReady&&textForm.hidden)focusScreen();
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
      if(e.defaultPrevented||!shouldForward({full:full(),enabled,ready:canSend(),hidden:document.hidden,localEditor:isLocalEditor(e.target)||isLocalEditor(document.activeElement)}))return;
      if(['Control','Alt','Shift','Meta'].includes(e.key)&&!e.isComposing){cancel(e);return;}
      const packet=keyPacket(e,{mapping:mode(),extended:extended()});
      if(!packet)return;
      cancel(e);
      if(e.code)captured.add(e.code);
      dispatch(packet);
    },true);
    window.addEventListener('keyup',e=>{
      const known=e.code&&captured.delete(e.code);
      if(known&&full()&&enabled&&!isLocalEditor(e.target)&&!isLocalEditor(document.activeElement))cancel(e);
    },true);
    window.addEventListener('blur',()=>captured.clear());
    document.addEventListener('visibilitychange',update);
    for(const event of ['fullscreenchange','webkitfullscreenchange'])document.addEventListener(event,update);
    toggle.addEventListener('click',()=>{
      enabled=!enabled;captured.clear();
      if(!enabled)closeText();
      update();if(enabled)focusScreen();
    });
    try{const value=localStorage.getItem('pc-link-command-mapping');if(['auto','ctrl','meta'].includes(value))mapping.value=value;}catch{}
    mapping.addEventListener('change',()=>{try{localStorage.setItem('pc-link-command-mapping',mapping.value);}catch{}focusScreen();});
    textButton.addEventListener('click',()=>{
      if(!full()||!canSend())return;
      if(!textForm.hidden){closeText();focusScreen();return;}
      textForm.hidden=false;textButton.setAttribute('aria-expanded','true');
      // A user gesture is required to open the iPad software keyboard.
      textField.focus();
    });
    textField.addEventListener('compositionstart',()=>{composing=true;});
    textField.addEventListener('compositionend',()=>{composing=false;});
    textForm.addEventListener('submit',e=>{
      e.preventDefault();if(!full()||composing||!textField.value)return;
      if(dispatch({type:'text',text:textField.value})){closeText();focusScreen();}
    });
    $('cancelKeyboardText').addEventListener('click',()=>{closeText();focusScreen();});
    shortcutSend.addEventListener('click',()=>{
      if(!full()||!canSend())return;
      const item=shortcuts[shortcut.value];if(!item)return;
      if(shortcut.value==='win'&&!extended()){report('Windowsキー単独の送信には新しいPCアプリが必要です。');return;}
      dispatch({type:'key',key:item.key,mods:[...item.mods]});focusScreen();
    });
    // Normal mode preserves screen-only typing; local inputs always remain local.
    screen.addEventListener('keydown',e=>{
      if(full()||e.defaultPrevented||!canSend()||document.hidden||isLocalEditor(e.target))return;
      const packet=keyPacket(e,{mapping:mode(),extended:extended()});
      if(packet){cancel(e);dispatch(packet);}
    });
    // Recover focus after a user taps the remote picture or pad (not local settings).
    for(const area of [screen,$('padArea')]){
      area.addEventListener('pointerup',()=>{if(textForm.hidden)focusScreen();});
      area.addEventListener('touchend',()=>{if(textForm.hidden)focusScreen();},{passive:true});
    }
    return {update,focusScreen,reset:()=>{captured.clear();closeText();update();}};
  }
  function prefersInPageFullscreen(nav){
    return Number(nav?.maxTouchPoints)>0||/iPad|iPhone|iPod|Android/i.test(nav?.userAgent||'');
  }
  const api={keyPacket,isLocalEditor,shouldForward,prefersInPageFullscreen,install};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.RemoteKeyboard=api;
})(typeof globalThis!=='undefined'?globalThis:this);
