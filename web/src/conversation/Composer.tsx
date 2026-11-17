'use client';
import React, { useState } from 'react';
import { useStore } from 'zustand';
import type { BoardStore } from '../board/store';
import type { SendRequest } from '../board/types';
import { submitOnEnter } from './submitOnEnter';

export function Composer({ store, onSend }: { store: BoardStore;
  onSend?: (request: SendRequest) => void | Promise<void> }) {
  const selection = useStore(store, state => state.selection);
  const selectedTitle = useStore(store, state => state.selection ? state.widgets[state.selection.widgetId]?.current.spec?.title : undefined);
  const active = useStore(store, state => Object.values(state.activeRuns).some(Boolean));
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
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
    {selection && <div className="selection-chip"><span><small>Asking about</small>{selectedTitle ?? selection.widgetId} · whole widget · v{selection.version}</span>
      <button type="button" aria-label="Clear widget selection" onClick={() => store.getState().select(null)}>×</button></div>}
    <label htmlFor="followup" className="sr-only">Ask a follow-up</label>
    <textarea id="followup" value={text} onChange={event => setText(event.target.value)} onKeyDown={submitOnEnter} placeholder="Ask a follow-up…" rows={3} />
    <div className="composer-footer"><small>{active || sending ? 'Working · you can keep typing' : 'Railway evidence, in context'}</small>
      <button type="submit" className="primary" aria-label="Send question" disabled={!onSend || !text.trim() || active || sending}>↑</button></div>
    {error && <p role="alert">{error}</p>}
  </form>;
}
