'use client';
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useStore } from 'zustand';
import { Board } from './Board';
import { CHAT_WIDTH, PanelResizer, clampChatWidth } from './PanelResizer';
import { Dock, type DockActions } from '../conversation/Dock';
import { ReportHeader } from '../shell/ReportHeader';
import { isTextEntry, usePanelPreference } from '../shell/panelPreferences';
import type { BoardStore } from './store';
import type { RendererHost } from './types';
import { BoardHistoryContext } from './WidgetLink';
import {EvidenceSlot,useEvidencePanel} from '../evidence/context';
import { Approvals } from '../conversation/Approvals';

export function Workspace({ store, rendererHost, title = 'Railway report', onUndo, readOnly, ...actions }: {
  readOnly?: boolean; store: BoardStore; rendererHost?: RendererHost; title?: string;
  onUndo?: (request: { widgetId: string; scope: 'turn' }) => void | Promise<void>;
} & DockActions) {
  const {inspection}=useEvidencePanel();
  useLayoutEffect(()=>rendererHost?.attach?.(store),[store,rendererHost]);
  const saveState = useStore(store, state => state.saveState);
  const storageFailed = useStore(store, state => state.storageFailed);
  const [reloadingLayout, setReloadingLayout] = useState(false);
  const [layoutError, setLayoutError] = useState(false);
  async function reloadLayout() {
    setReloadingLayout(true); setLayoutError(false);
    try { await store.getState().reloadLayout(); } catch { setLayoutError(true); } finally { setReloadingLayout(false); }
  }
  const shell = useRef<HTMLDivElement>(null);
  const [chat, setChat] = usePanelPreference('railway.chat', CHAT_WIDTH);
  const [shellWidth, setShellWidth] = useState<number>();
  const chatWidth = clampChatWidth(chat.width, shellWidth);
  const [desktop, setDesktop] = useState(true);
  const [chatOpen, setChatOpen] = useState(false);
  const focusComposer=useRef(false),[focusRequest,setFocusRequest]=useState(0);
  const closeChat = () => { if (desktop) setChat({ collapsed: true }); setChatOpen(false); shell.current?.querySelector<HTMLElement>(".chat-toggle")?.focus(); };
  const toggleChat = () => { if (desktop) setChat(s => ({ ...s, collapsed: !s.collapsed })); else setChatOpen(open => !open); };
  useLayoutEffect(() => {
    const measure = () => setShellWidth(shell.current?.getBoundingClientRect().width || undefined);
    measure();
    const observer = new ResizeObserver(measure);
    if (shell.current) observer.observe(shell.current);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const resize = () => { const wide = window.innerWidth >= 1024; setDesktop(wide); if (wide) setChatOpen(false); };
    resize(); window.addEventListener('resize', resize); return () => window.removeEventListener('resize', resize);
  }, []);
  useEffect(() => {
    const shortcut = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'j' && !isTextEntry(e.target)) { e.preventDefault(); toggleChat(); } };
    window.addEventListener('keydown', shortcut); return () => window.removeEventListener('keydown', shortcut);
  });
  useEffect(()=>{
    const focus=()=>{focusComposer.current=true;if(desktop)setChat({collapsed:false});else setChatOpen(true);setFocusRequest(n=>n+1);};
    window.addEventListener('railway:focus-composer',focus);return()=>window.removeEventListener('railway:focus-composer',focus);
  },[desktop,setChat]);
  useEffect(() => {
    const closeButton = shell.current?.querySelector<HTMLElement>(".dock-close");
    if (!chatOpen) return;
    closeButton?.focus();
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') closeChat(); };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [chatOpen]);
  useEffect(()=>{
    if(focusComposer.current&&(desktop?!chat.collapsed:chatOpen)){
      document.getElementById('followup')?.focus();focusComposer.current=false;
    }
  },[focusRequest,chat.collapsed,chatOpen,desktop]);
  return <BoardHistoryContext.Provider value={store}><div className="workspace-shell shell-workspace" ref={shell} data-chat-open={chatOpen || undefined} data-chat-collapsed={chat.collapsed}
    style={{ '--chat-width': `${chatWidth}px` } as React.CSSProperties}>
    <main className="workspace-main">
      <a className="shell-skip" href="#conversation-panel" onClick={() => { if (desktop) setChat({ collapsed: false }); else setChatOpen(true); }}>Skip to conversation</a>
      <ReportHeader store={store} title={title} readOnly={readOnly} chatExpanded={desktop ? !chat.collapsed : chatOpen} toggleChat={toggleChat} />
      {!readOnly && <Approvals store={store} />}
        {['conflict','paused'].includes(saveState) && <div className="report-conflict"><span>This report changed in another tab. Your draft is kept.</span><button disabled={reloadingLayout} onClick={()=>void reloadLayout()}>Reload layout</button><button disabled={reloadingLayout} onClick={()=>store.getState().applyDraft()}>Apply retained draft</button></div>}
        {layoutError && <span role="alert">Layout reload failed; draft retained.</span>}
        {storageFailed && <span role="alert">Browser draft storage unavailable; remote saving continues.</span>}
      <Board store={store} rendererHost={rendererHost} readOnly={readOnly} />
    </main>
    <div className="conversation-size" role="region" aria-label="Conversation size"><PanelResizer width={chatWidth} shell={shell} controls="conversation-panel" collapsed={chat.collapsed} onToggle={toggleChat}
      onChange={width => setChat({ width })} /></div>
    {chatOpen && <button type="button" className="chat-scrim" aria-label="Close conversation" tabIndex={-1} onClick={closeChat} />}
    <div className="dock-slot" id="conversation-panel" tabIndex={-1} inert={(!inspection&&(desktop ? chat.collapsed : !chatOpen)) || undefined}><EvidenceSlot><Dock store={store} onClose={closeChat} {...actions} /></EvidenceSlot></div>
    <button className="mobile-composer" type="button" onClick={() => setChatOpen(true)}>Ask a follow-up</button>
  </div></BoardHistoryContext.Provider>;
}
