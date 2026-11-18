'use client';
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useStore } from 'zustand';
import type { BoardStore } from '../board/store';
import type { SendRequest } from '../board/types';
import { submitOnEnter } from './submitOnEnter';
import {Icon} from '../design/Icon';

export function Composer({ store, onSend, onStop, prefill }: { store: BoardStore;
  onSend?: (request: SendRequest) => void | Promise<void>; onStop?: (run:string)=>Promise<void>; prefill?:{text:string} }) {
  const selection = useStore(store, state => state.selection);
  const selectedTitle = useStore(store, state => state.selection ? state.widgets[state.selection.widgetId]?.current.spec?.title : undefined);
  const active = useStore(store, state => Object.values(state.activeRuns).some(Boolean));
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const field=useRef<HTMLTextAreaElement>(null),stopLock=useRef(false);
  useEffect(()=>{if(prefill){setText(prefill.text);field.current?.focus();}},[prefill]);
  useLayoutEffect(()=>{const el=field.current;if(!el)return;el.style.height='auto';const style=window.getComputedStyle(el),line=parseFloat(style.lineHeight)||21,padding=(parseFloat(style.paddingTop)||0)+(parseFloat(style.paddingBottom)||0);const max=line*8+padding;el.style.height=`${Math.min(Math.max(el.scrollHeight,line+padding),max)}px`;el.style.overflowY=el.scrollHeight>max?'auto':'hidden';},[text]);
  async function stop(){if(!onStop||stopLock.current)return;stopLock.current=true;setError('');try{await Promise.all(Object.entries(store.getState().activeRuns).filter(([,a])=>a).map(([r])=>onStop(r)));}catch{setError('The run could not be stopped. Try again.');}finally{stopLock.current=false;}}
  async function send(event: React.FormEvent) {
    event.preventDefault();
    if (!text.trim() || !onSend || active || sending) return;
    const submitted = text;
    setSending(true); setError('');
    try {
      await onSend({ text: submitted, reportId: store.getState().reportId, selection: selection ? [selection] : [] });
      setText(current => current === submitted ? '' : current);
    } catch { setError('Your question could not be sent. Your draft is kept.'); }
    finally { setSending(false); }
  }
  return <form className="composer" onSubmit={event => void send(event)}>
    {selection && <div className="selection-chip"><span>About: {selectedTitle ?? 'Selected result'}</span>
      <button type="button" className="icon-button" aria-label="Clear widget selection" onClick={() => store.getState().select(null)}><Icon name="close"/></button></div>}
    <label htmlFor="followup" className="sr-only">Ask a follow-up</label>
    <textarea ref={field} id="followup" value={text} onChange={event => setText(event.target.value)} onKeyDown={submitOnEnter} placeholder="Ask a follow-up" rows={1} />
    <div className="composer-footer">{(active||sending)&&<small>Working · you can keep typing</small>}
      {active?<button type="button" className="icon-button primary" aria-label="Stop" title="Stop" disabled={!onStop} onClick={()=>void stop()}><Icon name="stop"/></button>:<button type="submit" className="icon-button primary" aria-label="Send question" title="Send question" disabled={!onSend || !text.trim() || sending}><Icon name="send"/></button>}</div>
    {error && <p role="alert">{error}</p>}
  </form>;
}
