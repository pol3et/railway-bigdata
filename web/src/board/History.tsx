'use client';
import React, { useEffect, useId, useRef, useState } from 'react';
import { useStore } from 'zustand';
import { Toast } from '../design/Toast';
import { changeVersions } from './history-store';
import type { BoardStore } from './store';

export const HISTORY_BUSY_TITLE='Available when the answer finishes';
export function editableTarget(target:EventTarget|null) {
  return target instanceof Element&&!!target.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]');
}
function relativeTime(value:string) {
  const seconds=Math.max(0,Math.round((Date.now()-Date.parse(value))/1000));
  if(seconds<60)return 'Just now';
  const unit=seconds<3600?'minute':seconds<86400?'hour':'day';
  return new Intl.RelativeTimeFormat('en',{numeric:'auto'}).format(-Math.floor(seconds/(unit==='minute'?60:unit==='hour'?3600:86400)),unit);
}
function Arrow({forward=false}:{forward?:boolean}) {
  return <svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
    <path d={forward?'M4 10h12m-5-5 5 5-5 5':'M16 10H4m5-5-5 5 5 5'}/>
  </svg>;
}
export function History({store,readOnly=false}:{store:BoardStore;readOnly?:boolean}) {
  const state=useStore(store),[open,setOpen]=useState(false),panel=useRef<HTMLDivElement>(null),trigger=useRef<HTMLButtonElement>(null),id=useId();
  const running=Object.values(state.activeRuns).some(Boolean);
  const locked=readOnly||running||state.historyBusy||state.historyLoading||state.historyPreview!==null||!state.history;
  const rows=changeVersions(state.history);
  const selected=state.historyPreview??state.historySelected;
  const versionLabel=state.historyLoading?'Loading history…':state.historyError?'History unavailable'
    :selected>0?`Version ${selected}`:rows.length?'Initial report':'No changes yet';
  useEffect(()=>{void store.getState().loadHistory();},[store]);
  useEffect(()=>{
    const key=(event:KeyboardEvent)=>{
      if(event.defaultPrevented||event.isComposing||event.altKey||!event.ctrlKey&&!event.metaKey||event.key.toLowerCase()!=='z'||editableTarget(event.target))return;
      if(locked)return;
      const mode=event.shiftKey?'redo':'undo',target=mode==='undo'?state.history?.undo_to:state.history?.redo_to;
      if(target==null)return;
      event.preventDefault();void store.getState().restore(mode,undefined,true);
    };
    document.addEventListener('keydown',key);return()=>document.removeEventListener('keydown',key);
  },[store,locked,state.history]);
  useEffect(()=>{
    if(!open)return;
    const close=(event:PointerEvent)=>{if(!panel.current?.contains(event.target as Node))setOpen(false);};
    document.addEventListener('pointerdown',close);return()=>document.removeEventListener('pointerdown',close);
  },[open]);
  const previous=state.history?.items.find(i=>i.version===state.historySelected)?.note??'change';
  const conflict=state.historyConflict||state.saveState==='conflict';
  return <div className="report-history" ref={panel} onKeyDown={event=>{
    if(event.key==='Escape'&&open){event.preventDefault();event.stopPropagation();setOpen(false);trigger.current?.focus();}
  }}>
    <div className="history-controls" role="group" aria-label="Report history">
      <button type="button" className="history-arrow" aria-label="Back" title={running?HISTORY_BUSY_TITLE:`Back: undo '${previous}' (Ctrl/⌘ Z)`}
        disabled={locked||state.history?.undo_to==null} onClick={()=>void state.restore('undo')}><Arrow/></button>
      <button type="button" className="history-arrow" aria-label="Forward" title={running?HISTORY_BUSY_TITLE:'Forward: redo (Ctrl/⌘ Shift Z)'}
        disabled={locked||state.history?.redo_to==null||state.saveState!=='saved'} onClick={()=>void state.restore('redo')}><Arrow forward/></button>
      <button type="button" className="history-version" aria-label={`Report versions: ${versionLabel}`} title={running?HISTORY_BUSY_TITLE:'Report versions'}
        aria-expanded={open} aria-controls={id} ref={trigger} disabled={readOnly||running||state.historyBusy||!state.history}
        onClick={()=>setOpen(!open)}>{versionLabel} <span aria-hidden="true">▾</span></button>
    <div className="history-menu" id={id} hidden={!open} aria-label="Report versions">
      <p>Version history</p>
      {!rows.length&&<p>No changes yet</p>}
      <ol>{rows.map(item=><li key={item.version}><button type="button" data-history-version={item.version}
        aria-current={(state.historyPreview??state.historySelected)===item.version?'true':undefined} disabled={running||state.historyBusy||readOnly}
        onClick={()=>{setOpen(false);void state.previewReport(item.version);}}>
        <span className="history-actor" role="img" aria-label={item.actor==='assistant'?'Assistant':'Person'}><svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          {item.actor==='assistant'?<path d="m10 2 2 6 6 2-6 2-2 6-2-6-6-2 6-2z"/>:<><circle cx="10" cy="6" r="3"/><path d="M4 17v-2a6 6 0 0 1 12 0v2"/></>}</svg></span>
        <span className="history-note"><strong>{item.note}</strong><span>Version {item.version} · <time dateTime={item.created_at} title={new Date(item.created_at).toLocaleString()}>{relativeTime(item.created_at)}</time></span></span>
      </button></li>)}</ol>
    </div>
    </div>
    {state.historyPreview!==null&&<div className="history-banner" role="region" aria-label="Version preview">Viewing version {state.historyPreview}
      <button disabled={running||state.historyBusy||readOnly} onClick={()=>void state.restore('revert',state.historyPreview!)}>Restore this version</button>
      <button disabled={state.historyBusy} onClick={()=>void state.backToLatest()}>Back to latest</button></div>}
    {conflict&&<div className="history-banner history-conflict" role="alert">This report changed in another tab.
      <button disabled={running||state.historyBusy} onClick={()=>void state.resolveHistoryConflict('theirs')}>Use theirs</button>
      <button disabled={running||state.historyBusy} onClick={()=>void state.resolveHistoryConflict('mine')}>Keep mine</button></div>}
    {state.historyError&&<div className="history-banner" role="alert">{state.historyError}
      <button disabled={running||state.historyBusy} onClick={()=>void state.retryHistory()}>Retry</button></div>}
    <div className="history-announcement sr-only" aria-live="polite" aria-atomic="true">{state.historyAnnouncement}</div>
    {state.historyToast&&<Toast key={state.historyToast.id} message={state.historyToast.message} action={state.historyToast.action}
      disabled={locked||state.historyToast.mode==='redo'&&state.saveState!=='saved'} onAction={()=>void state.restore(state.historyToast!.mode)} onDismiss={state.dismissHistoryToast}/>}
  </div>;
}
