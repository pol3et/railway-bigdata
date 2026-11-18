'use client';
import {useEffect, useRef, useState, type KeyboardEvent} from 'react';
import type {BoardStore} from './store';
import type {LayoutItem, WidgetPart} from './types';
import {constrain} from './layout';

const overlaps=(a:LayoutItem,b:LayoutItem)=>a.col<b.col+b.width&&a.col+a.width>b.col&&a.row<b.row+b.height&&a.row+a.height>b.row;
/** Keep the chosen pin exact; push colliding neighbours down in stable board order. */
function place(layout:LayoutItem[], moved:LayoutItem):LayoutItem[]{
 const placed=[moved],result=new Map([[moved.item_id,moved]]);
 for(const item of [...layout].filter(i=>i.item_id!==moved.item_id).sort((a,b)=>a.row-b.row||a.col-b.col)){
  let next={...item};
  for(;;){const collisions=placed.filter(i=>overlaps(i,next));if(!collisions.length)break;next.row=Math.max(...collisions.map(i=>i.row+i.height));}
  placed.push(next);result.set(next.item_id,next);
 }
 return layout.map(i=>result.get(i.item_id)!);
}
function locked(store:BoardStore){const s=store.getState();return s.historyBusy||s.historyLoading||s.historyPreview!==null||Object.values(s.activeRuns).some(Boolean)||Object.keys(s.slots).length>0;}

export function useKeyboardLayout(store:BoardStore|undefined,widget:WidgetPart,readOnly:boolean|undefined,controlRows:number){
 const draft=useRef<{before:LayoutItem[];preview:LayoutItem[]}|undefined>(undefined);
 const [picked,setPicked]=useState(false),[announcement,announce]=useState('');
 const allowed=()=>!!store&&!readOnly&&!locked(store);
 const describe=(item:LayoutItem)=>`row ${item.row+1}, column ${item.col+1}; width ${item.width}, height ${item.height}`;
 function cancel(){
  const held=draft.current;draft.current=undefined;setPicked(false);
  if(held&&store?.getState().layout===held.preview){store.setState({layout:held.before});announce('Layout change cancelled.');}
 }
 useEffect(()=>{
  if(!store)return;
  return store.subscribe(state=>{
   const held=draft.current;if(!held)return;
   if(state.layout!==held.preview){draft.current=undefined;setPicked(false);announce('Layout changed. Pick up the tile again.');}
   else if(locked(store))cancel();
  });
 },[store]);
 useEffect(()=>{if(readOnly)cancel();},[readOnly]);
 useEffect(()=>()=>{const held=draft.current;draft.current=undefined;if(held&&store?.getState().layout===held.preview)store.setState({layout:held.before});},[store]);
 function toggle(){
  if(!allowed())return;
  const held=draft.current;
  if(held){
   draft.current=undefined;setPicked(false);
   const item=held.preview.find(i=>i.item_id===widget.widgetId)!;
   if(JSON.stringify(held.before)!==JSON.stringify(held.preview))store!.getState().changeLayout(held.preview,true);
   announce(`Placed at ${describe(item)}.`);
  }else{
   const before=store!.getState().layout;if(!before.some(i=>i.item_id===widget.widgetId))return;
   draft.current={before,preview:before};setPicked(true);announce('Tile picked up. Arrows move; Shift+arrows resize. Enter places; Escape cancels.');
  }
 }
 function keyDown(event:KeyboardEvent){
  if(event.defaultPrevented||event.nativeEvent.isComposing||event.ctrlKey||event.metaKey||event.altKey)return;
  if(event.key==='Enter'){event.preventDefault();event.stopPropagation();toggle();return;}
  if(!draft.current)return;
  if(event.key==='Escape'){event.preventDefault();event.stopPropagation();cancel();return;}
  const direction=({ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]} as Record<string,number[]>)[event.key];
  if(!direction||!allowed())return;
  event.preventDefault();event.stopPropagation();
  const held=draft.current,item=held.preview.find(i=>i.item_id===widget.widgetId)!;
  const next=constrain({...item,...(event.shiftKey?{width:item.width+direction[0],height:item.height+direction[1]}:{col:item.col+direction[0],row:item.row+direction[1]})},widget);
  next.height=Math.max(next.height,widget.layoutHints.minRows+controlRows);
  held.preview=place(held.preview,next);store!.setState({layout:held.preview});
  announce(`${event.shiftKey?'Resized':'Moved to'} ${describe(next)}.`);
 }
 function move(direction:-1|1){
  if(!allowed())return;
  const layout=store!.getState().layout,ordered=[...layout].sort((a,b)=>a.row-b.row||a.col-b.col),index=ordered.findIndex(i=>i.item_id===widget.widgetId),target=index+direction;
  if(target<0||target>=ordered.length)return;
  [ordered[index],ordered[target]]=[ordered[target],ordered[index]];
  let row=0;const positions=new Map(ordered.map(item=>{const next={...item,row};row+=item.height;return [item.item_id,next];}));
  const next=layout.map(i=>positions.get(i.item_id)!);store!.getState().changeLayout(next,true);
  announce(`Moved to ${describe(positions.get(widget.widgetId)!)}.`);
 }
 return {picked,announcement,keyDown,toggle,cancel,move};
}
