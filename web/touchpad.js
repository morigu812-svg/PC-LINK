'use strict';
// Independent gesture recognizer; coordinates are CSS pixels.
(function(root){
  class TouchpadGesture {
    constructor(actions){
      this.actions=actions;
      this.points=new Map();
      this.reset();
    }
    reset(){
      this.points.clear();
      this.multi=false;this.blocked=false;this.moved=false;this.dragging=false;this.tapAllowed=true;
      this.start=0;this.maxTravel=0;this.scrollX=0;this.scrollY=0;
    }
    down(id,x,y,now){
      if(this.points.has(id))return;
      if(!this.points.size){this.reset();this.start=now;}
      if(this.points.size===1){
        if(this.dragging){this.actions.up();this.dragging=false;this.blocked=true;}
        this.multi=true;
        // A late second finger may still scroll; it must not become a right click.
        if(this.moved||now-this.start>320)this.tapAllowed=false;
      }else if(this.points.size>=2){this.multi=true;this.blocked=true;}
      this.points.set(id,{x,y,startX:x,startY:y});
    }
    move(id,x,y){
      const point=this.points.get(id);
      if(!point)return;
      const dx=x-point.x,dy=y-point.y;
      this.maxTravel=Math.max(this.maxTravel,Math.hypot(x-point.startX,y-point.startY));
      point.x=x;point.y=y;
      if(this.blocked)return;
      if(this.multi){
        if(this.points.size!==2)return;
        // Centroid delta: each individual finger contributes half.
        this.scrollX+=dx/2;this.scrollY+=dy/2;
        if(this.maxTravel>7||Math.abs(this.scrollX)>=14||Math.abs(this.scrollY)>=14)this.moved=true;
        if(this.moved){
          const horizontal=Math.max(-5,Math.min(5,Math.trunc(this.scrollX/16)));
          const vertical=Math.max(-5,Math.min(5,Math.trunc(this.scrollY/16)));
          if(horizontal||vertical){
            this.actions.scroll(horizontal,vertical);
            this.scrollX-=horizontal*16;this.scrollY-=vertical*16;
          }
        }
      }else if(this.points.size===1){
        if(!this.moved&&this.maxTravel>=5){
          this.moved=true;
          this.actions.move(x-point.startX,y-point.startY,this.dragging);
        }else if(this.moved||this.dragging)this.actions.move(dx,dy,this.dragging);
      }
    }
    hold(now){
      if(this.points.size===1&&!this.multi&&!this.blocked&&!this.moved&&!this.dragging&&now-this.start>=400){
        this.dragging=this.actions.down()===true;
        // A failed press must never turn into an unintended tap.
        if(!this.dragging)this.blocked=true;
      }
    }
    up(id,x,y,now){
      if(!this.points.has(id))return;
      this.move(id,x,y);
      this.points.delete(id);
      if(this.points.size)return;
      if(this.dragging)this.actions.up();
      else if(this.tapAllowed&&!this.blocked&&!this.moved&&this.maxTravel<=(this.multi?7:5)&&now-this.start<=320){
        this.actions.click(this.multi?'right':'left');
      }
      this.reset();
    }
    cancel(){
      if(this.dragging)(this.actions.cancel||this.actions.up)();
      this.reset();
    }
  }
  class TouchContacts {
    constructor(cancel){this.ids=new Set();this.cancel=cancel;}
    clear(){this.ids.clear();}
    reconcile(active,ending=[]){
      const live=new Set(active);
      const final=new Set(ending);
      if([...this.ids].some(id=>!live.has(id)&&!final.has(id))){
        this.clear();this.cancel();return false;
      }
      return true;
    }
    begin(active,starting){
      const fresh=new Set(starting);
      const continuing=new Set(active.filter(id=>!fresh.has(id)));
      // A new gesture also resets orphaned pointer/drag state that was not tracked.
      if(!this.ids.size||[...fresh].some(id=>this.ids.has(id))||[...this.ids].some(id=>!continuing.has(id))){
        this.clear();this.cancel();return true;
      }
      return false;
    }
    add(id){this.ids.add(id);}
    remove(id){this.ids.delete(id);}
    has(id){return this.ids.has(id);}
  }
  // Pure state machine: independently observe media progress and reliable control.
  class InputHealth {
    constructor(){this.reset();}
    reset(){
      this.lastFrame=null;this.probe=null;this.lastProbe=-Infinity;this.backlogSince=null;
    }
    frame(now){this.lastFrame=now;}
    resetVideo(){this.lastFrame=null;}
    sent(id,now){this.probe={id,at:now};this.lastProbe=now;}
    reply(id){
      if(!this.probe||this.probe.id!==id)return false;
      this.probe=null;return true;
    }
    inspect(now,{open,canProbe,bufferedAmount}){
      const age=this.lastFrame===null?0:now-this.lastFrame;
      if(!open)return {restart:'control'};
      if(bufferedAmount>4096){
        if(this.backlogSince===null)this.backlogSince=now;
      }else this.backlogSince=null;
      if(this.probe&&now-this.probe.at>=6500)return {restart:'control'};
      if(this.backlogSince!==null&&now-this.backlogSince>=6500)return {restart:'backlog'};
      if(age>=9000)return {restart:'video'};
      return {videoStalled:age>=1800,
        probeDue:canProbe&&!this.probe&&now-this.lastProbe>=2000&&bufferedAmount<=4096};
    }
  }
  // Geometry is shared by cursor rendering and absolute touch hit-testing.
  function fitVideoRect(rect,videoWidth,videoHeight){
    if(!rect||![rect.left,rect.top,rect.width,rect.height,videoWidth,videoHeight].every(Number.isFinite)
      ||rect.width<=0||rect.height<=0||videoWidth<=0||videoHeight<=0)return null;
    const scale=Math.min(rect.width/videoWidth,rect.height/videoHeight);
    const w=Math.min(rect.width,videoWidth*scale),h=Math.min(rect.height,videoHeight*scale);
    return {left:rect.left+(rect.width-w)/2,top:rect.top+(rect.height-h)/2,w,h};
  }
  function videoPoint(rect,x,y,clamp=false){
    if(!rect||!Number.isFinite(x)||!Number.isFinite(y))return null;
    const u=(x-rect.left)/rect.w,v=(y-rect.top)/rect.h;
    if(!clamp&&(u<0||u>1||v<0||v>1))return null;
    return {x:Math.max(0,Math.min(1,u)),y:Math.max(0,Math.min(1,v))};
  }
  function displaySize(value){
    const n=Number(value);
    return Number.isFinite(n)?Math.max(35,Math.min(100,Math.round(n/5)*5)):100;
  }
  TouchpadGesture.fitVideoRect=fitVideoRect;
  TouchpadGesture.videoPoint=videoPoint;
  TouchpadGesture.displaySize=displaySize;
  TouchpadGesture.TouchContacts=TouchContacts;
  class InputReceipts {
    constructor(){this.reset();}
    reset(){this.pending=new Map();this.next=0;this.lastMove=-Infinity;}
    clear(){this.pending.clear();this.lastMove=-Infinity;}
    reserve(kind,now){
      if(this.pending.size>=128)return null;
      if(kind==='move'){
        if(now-this.lastMove<350)return null;
        this.lastMove=now;
      }
      const id=++this.next;
      this.pending.set(id,{kind,at:now});
      return id;
    }
    remove(id){this.pending.delete(id);}
    reply(id){
      const info=this.pending.get(id);
      this.pending.delete(id);
      return info||null;
    }
    overdue(now){return [...this.pending.values()].some(v=>now-v.at>=6500);}
  }
  TouchpadGesture.InputReceipts=InputReceipts;
  TouchpadGesture.InputHealth=InputHealth;
  if(typeof module!=='undefined'&&module.exports)module.exports=TouchpadGesture;
  else root.TouchpadGesture=TouchpadGesture;
})(typeof globalThis!=='undefined'?globalThis:this);
