'use client';
import React, { useLayoutEffect, useState } from 'react';
import { useStore } from 'zustand';
import { Board } from './Board';
import { Dock, type DockActions } from '../conversation/Dock';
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
  const saveLabel = { saved: 'Saved', saving: 'Saving…', retrying: 'Save failed · retrying', unavailable: 'Layout storage unavailable', conflict:'Layout changed · draft retained', paused:'Save refused · draft retained' }[saveState];
  return <div className="workspace-shell">
    <nav className="navigation-rail" aria-label="Main navigation"><a href="/" aria-label="Ask a new question" className="rail-logo">R</a><span aria-hidden="true">▦</span></nav>
    <div className="workspace-main">
      <header className="report-header"><div><span className="eyebrow">RAILWAY / REPORT</span><h1>{title}</h1></div>
        <span className="save-state" role="status">{readOnly ? 'Saved results · layout editing not in this version' : saveLabel}</span>
        {['conflict','paused'].includes(saveState) && <div><button disabled={reloadingLayout} onClick={()=>void reloadLayout()}>Reload layout</button><button disabled={reloadingLayout} onClick={()=>store.getState().applyDraft()}>Apply retained draft</button></div>}
        {layoutError && <span role="alert">Layout reload failed; draft retained.</span>}
        {storageFailed && <span role="alert">Browser draft storage unavailable; remote saving continues.</span>}</header>
      <Board store={store} rendererHost={rendererHost} readOnly={readOnly} />
      {edited && onUndo && <div className="undo-toast" role="status">Updated · v{edited.version}
        <button disabled={undoing} onClick={() => void undo()}>Undo assistant edit</button>
        {undoError && <span role="alert">Undo failed. Try again.</span>}</div>}
    </div>
    <Dock store={store} {...actions} />
  </div>;
}
