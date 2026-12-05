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
    add(id){this.ids.add(id);}
    remove(id){this.ids.delete(id);}
    has(id){return this.ids.has(id);}
  }
  TouchpadGesture.TouchContacts=TouchContacts;
  if(typeof module!=='undefined'&&module.exports)module.exports=TouchpadGesture;
  else root.TouchpadGesture=TouchpadGesture;
})(typeof globalThis!=='undefined'?globalThis:this);
