'use client';
import React, {useEffect, useId, useRef, useState} from 'react';

// Disclosure of working actions. Buttons/selects retain native keyboard semantics.
export function TileMenu({label,children,trigger='⋯'}:{label:string;children:React.ReactNode;trigger?:React.ReactNode}) {
  const [open,setOpen]=useState(false), ref=useRef<HTMLDivElement>(null), button=useRef<HTMLButtonElement>(null);
  const id=useId();
  useEffect(()=>{
    if(!open)return;
    const outside=(event:PointerEvent)=>{if(!ref.current?.contains(event.target as Node))setOpen(false);};
    document.addEventListener('pointerdown',outside);
    return ()=>document.removeEventListener('pointerdown',outside);
  },[open]);
  return <div className="tile-menu" ref={ref} onKeyDown={event=>{
    if(event.key==='Escape'&&open){event.preventDefault();event.stopPropagation();setOpen(false);button.current?.focus();}
  }}>
    <button type="button" className="tile-menu-trigger" aria-label={label} title={label} aria-expanded={open} aria-controls={id}
      ref={button} onClick={()=>setOpen(!open)}>{trigger}</button>
    <div id={id} className="tile-menu-panel" hidden={!open} aria-label={label} onClick={event=>{
      if((event.target as Element).closest('[data-tile-action]')){setOpen(false);button.current?.focus();}
    }}>{children}</div>
  </div>;
}
