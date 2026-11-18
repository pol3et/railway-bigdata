'use client';
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useStore } from 'zustand';
import { Board } from './Board';
import { CHAT_WIDTH, PanelResizer, clampChatWidth, readChatWidth, storeChatWidth } from './PanelResizer';
import { Dock, type DockActions } from '../conversation/Dock';
import { ThemeSwitch } from '../design/ThemeSwitch';
import type { BoardStore } from './store';
import type { RendererHost } from './types';

export function Workspace({ store, rendererHost, title = 'Railway report', onUndo, readOnly, ...actions }: {
  readOnly?: boolean; store: BoardStore; rendererHost?: RendererHost; title?: string;
  onUndo?: (request: { widgetId: string; scope: 'turn' }) => void | Promise<void>;
} & DockActions) {
  useLayoutEffect(()=>rendererHost?.attach?.(store),[store,rendererHost]);
  const saveState = useStore(store, state => state.saveState);
  const storageFailed = useStore(store, state => state.storageFailed);
  const widgets = useStore(store, state => state.widgets);
  const parts = useStore(store, state => state.parts);
  const [reloadingLayout, setReloadingLayout] = useState(false);
  const [layoutError, setLayoutError] = useState(false);
  async function reloadLayout() {
    setReloadingLayout(true); setLayoutError(false);
    try { await store.getState().reloadLayout(); } catch { setLayoutError(true); } finally { setReloadingLayout(false); }
  }
  const [undoing, setUndoing] = useState(false);
  const [undoError, setUndoError] = useState(false);
  const edited = Object.values(parts).flatMap(part => part.type === 'data-widget'
    && part.data.version > 1 && part.data.state === 'ready'
    && widgets[part.data.widgetId]?.current.version === part.data.version ? [part.data] : []).at(-1);
  async function undo() {
    if (!edited || !onUndo || undoing) return;
    setUndoing(true); setUndoError(false);
    try { await onUndo({ widgetId: edited.widgetId, scope: 'turn' }); }
    catch { setUndoError(true); }
    finally { setUndoing(false); }
  }
  const shell = useRef<HTMLDivElement>(null);
  const [chatWidth, setChatWidth] = useState(CHAT_WIDTH.default);
  const [chatOpen, setChatOpen] = useState(false);
  const closeChat = () => { setChatOpen(false); shell.current?.querySelector<HTMLElement>(".chat-toggle")?.focus(); };
  // Read the remembered width after mount so server and first client render agree.
  useLayoutEffect(() => { const saved = readChatWidth(); if (saved !== null) setChatWidth(clampChatWidth(saved, shell.current?.getBoundingClientRect().width)); }, []);
  useEffect(() => {
    const closeButton = shell.current?.querySelector<HTMLElement>(".dock-close");
    if (!chatOpen) return;
    closeButton?.focus();
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') closeChat(); };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [chatOpen]);
  const saveLabel = { saved: 'Saved', saving: 'Saving…', retrying: 'Save failed · retrying', unavailable: "Layout won't be saved in this browser", conflict:'Layout changed · draft retained', paused:'Save refused · draft retained' }[saveState];
  return <div className="workspace-shell" ref={shell} data-chat-open={chatOpen || undefined}
    style={{ '--chat-width': `${chatWidth}px` } as React.CSSProperties}>
    <nav className="navigation-rail" aria-label="Main navigation"><a href="/" aria-label="Ask a new question" className="rail-logo"><img src="/mark.svg" width="30" height="30" alt="" /></a><span aria-hidden="true">▦</span></nav>
    <div className="workspace-main">
      <header className="report-header"><div><img className="report-lockup" src="/lockup.svg" width="98" height="24" alt="Railway" /><h1>{title}</h1></div>
        <span className="save-state" role="status" data-state={readOnly ? 'read-only' : saveState}>{readOnly ? 'Saved results · layout editing not in this version' : saveLabel}</span>
        <ThemeSwitch />
        <button type="button" className="chat-toggle" aria-controls="conversation-panel" aria-expanded={chatOpen}
          onClick={() => setChatOpen(!chatOpen)}>{chatOpen ? 'Close conversation' : 'Conversation'}</button>
        {['conflict','paused'].includes(saveState) && <div><button disabled={reloadingLayout} onClick={()=>void reloadLayout()}>Reload layout</button><button disabled={reloadingLayout} onClick={()=>store.getState().applyDraft()}>Apply retained draft</button></div>}
        {layoutError && <span role="alert">Layout reload failed; draft retained.</span>}
        {storageFailed && <span role="alert">Browser draft storage unavailable; remote saving continues.</span>}</header>
      <Board store={store} rendererHost={rendererHost} readOnly={readOnly} />
      {edited && onUndo && <div className="undo-toast toast" role="status">Updated · v{edited.version}
        <button disabled={undoing} onClick={() => void undo()}>Undo assistant edit</button>
        {undoError && <span role="alert">Undo failed. Try again.</span>}</div>}
    </div>
    <PanelResizer width={chatWidth} shell={shell} controls="conversation-panel"
      onChange={width => { setChatWidth(width); storeChatWidth(width); }} />
    {chatOpen && <button type="button" className="chat-scrim" aria-label="Close conversation" tabIndex={-1} onClick={closeChat} />}
    <div className="dock-slot" id="conversation-panel"><Dock store={store} onClose={closeChat} {...actions} /></div>
  </div>;
}
