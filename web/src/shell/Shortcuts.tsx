'use client';
import React,{useEffect,useRef,useState} from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import {isTextEntry} from './panelPreferences';

export function Shortcuts(){
 const [open,setOpen]=useState(false),origin=useRef<HTMLElement|null>(null);
 useEffect(()=>{
  const key=(event:KeyboardEvent)=>{
   if(event.defaultPrevented||event.isComposing||event.ctrlKey||event.metaKey||event.altKey||isTextEntry(event.target))return;
   if(event.key==='?'&&!open){event.preventDefault();origin.current=document.activeElement as HTMLElement;setOpen(true);}
   if(event.key==='/'&&!open){
    const start=document.getElementById('question');
    if(start){event.preventDefault();start.focus();}
    else if(document.getElementById('followup')){event.preventDefault();window.dispatchEvent(new CustomEvent('railway:focus-composer'));}
   }
  };
  document.addEventListener('keydown',key);return()=>document.removeEventListener('keydown',key);
 },[open]);
 return <Dialog.Root open={open} onOpenChange={setOpen}><Dialog.Portal>
  <Dialog.Overlay className="shortcuts-overlay"/>
  <Dialog.Content className="shortcuts-dialog" onCloseAutoFocus={event=>{event.preventDefault();origin.current?.focus();}}>
   <Dialog.Title>Keyboard shortcuts</Dialog.Title>
   <Dialog.Description>Use these outside text fields. Ctrl on Windows and Linux; ⌘ on macOS.</Dialog.Description>
   <dl>
    <dt>?</dt><dd>Open keyboard shortcuts</dd>
    <dt>Ctrl/⌘ Shift O</dt><dd>New report</dd>
    <dt>Ctrl/⌘ B</dt><dd>Toggle reports sidebar</dd>
    <dt>Ctrl/⌘ J</dt><dd>Toggle conversation</dd>
    <dt>Ctrl/⌘ Z</dt><dd>Back through report history</dd>
    <dt>Ctrl/⌘ Shift Z</dt><dd>Forward through report history</dd>
    <dt>/</dt><dd>Focus the question composer</dd>
    <dt>Enter on a tile handle</dt><dd>Pick up or place the tile</dd>
    <dt>Arrows / Shift+arrows</dt><dd>Move / resize the picked-up tile by one cell</dd>
    <dt>Delete on a tile header</dt><dd>Remove the tile from the report</dd>
    <dt>Arrows / Shift+arrows on a splitter</dt><dd>Resize the panel by 16 / 64 pixels</dd>
    <dt>Home / End on a splitter</dt><dd>Use the minimum / maximum panel size</dd>
    <dt>Enter on a splitter</dt><dd>Collapse or expand the panel</dd>
    <dt>Esc</dt><dd>Cancel a tile change or close the active panel or dialog</dd>
    <dt>Enter / Shift+Enter in the composer</dt><dd>Send question / insert a new line</dd>
   </dl>
   <Dialog.Close asChild><button type="button">Close shortcuts</button></Dialog.Close>
  </Dialog.Content>
 </Dialog.Portal></Dialog.Root>;
}
