'use client';
import React,{useEffect,useRef,useState} from 'react';
import {Icon} from '../design/Icon';
export function AnswerActions({text,onChecked,children,onAnnounce}:{text:string;onChecked:()=>void;children?:React.ReactNode;onAnnounce?:(text:string)=>void}) {
 const [notice,setNotice]=useState(''),[menu,setMenu]=useState(false);
 const panel=useRef<HTMLDivElement>(null),trigger=useRef<HTMLButtonElement>(null);
 useEffect(()=>{if(!menu)return;panel.current?.querySelector<HTMLButtonElement>('button')?.focus();const outside=(e:PointerEvent)=>{if(!panel.current?.contains(e.target as Node)&&!trigger.current?.contains(e.target as Node))setMenu(false);};document.addEventListener('pointerdown',outside);return()=>document.removeEventListener('pointerdown',outside);},[menu]);
 function close(){setMenu(false);trigger.current?.focus();}
 function keys(e:React.KeyboardEvent){const items=Array.from(panel.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')??[]),index=items.indexOf(document.activeElement as HTMLButtonElement);let next:number|undefined;
   if(e.key==='Escape'){e.preventDefault();close();}if(e.key==='ArrowDown')next=(index+1)%items.length;if(e.key==='ArrowUp')next=(index+items.length-1)%items.length;if(e.key==='Home')next=0;if(e.key==='End')next=items.length-1;if(next!==undefined){e.preventDefault();items[next]?.focus();}if(e.key==='Tab')setMenu(false);
 }
 async function copy(value:string){let message;try{await navigator.clipboard.writeText(value);message='Copied';}catch{message='Copy failed. Select the answer text to copy it.';}setNotice(message);onAnnounce?.(message);}
 return <div className="answer-actions" role="group" aria-label="Answer actions">
   <button type="button" className="icon-button" aria-label="Copy answer" title="Copy answer" onClick={()=>void copy(text)} disabled={!text}><Icon name="copy"/></button>
   {children}
   <div className="answer-more"><button ref={trigger} type="button" className="icon-button" aria-label="More answer actions" title="More" aria-haspopup="menu" aria-expanded={menu} onClick={()=>setMenu(!menu)} onKeyDown={e=>{if(e.key==='ArrowDown'){e.preventDefault();setMenu(true);}}}><Icon name="more"/></button>
     {menu&&<div ref={panel} className="answer-menu" role="menu" onKeyDown={keys}>
       <button role="menuitem" onClick={()=>{onChecked();close();}}>Show checked values</button>
       <button role="menuitem" onClick={()=>{document.getElementById('followup')?.focus();setMenu(false);}}>Report a problem</button>
       <button role="menuitem" onClick={()=>{const turn=trigger.current?.closest('[id^="turn-"]')?.id;const url=new URL(window.location.href);if(turn)url.hash=turn;void copy(url.href);close();}}>Copy link to this answer</button>
     </div>}
   </div>
   {notice&&<small role={onAnnounce?undefined:'status'}>{notice}</small>}
 </div>;
}
