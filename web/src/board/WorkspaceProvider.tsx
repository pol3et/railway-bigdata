'use client';
import React, { createContext, useContext, useEffect, useState } from 'react';
import { createBoardStore, type BoardStore } from './store';
import { Workspace } from './Workspace';
import type { DockActions } from '../conversation/Dock';
import type { LayoutRepository, RendererHost, ShellPart, UserMessage } from './types';
import { reportRepository } from '../reports/repository';
import type { HistoryRepository } from './history-store';

export type WorkspaceServices = DockActions & {
  readOnly?: boolean; rendererHost: RendererHost; layoutRepository: LayoutRepository;
  historyRepository?:HistoryRepository;
  loadReport(reportId: string): Promise<{ title: string; parts: { part: ShellPart; runId: string }[];
    cursors?: Record<string, number>; userMessages?: UserMessage[]; choices?: Record<string, string> }>;
  startReport(question: string): Promise<string>;
  onUndo?: (request: { widgetId: string; scope: 'turn' }) => void | Promise<void>;
  subscribe?(reportId: string, receive: (part: ShellPart, runId: string) => void,
    receiveUserMessage: (message: UserMessage) => void): () => void;
};
const Services = createContext<WorkspaceServices | null>(null);
export const WorkspaceProvider = Services.Provider;
export const useWorkspaceServices = () => useContext(Services);

export function WorkspaceRoute({ reportId }: { reportId: string }) {
  const services = useWorkspaceServices();
  const [loaded, setLoaded] = useState<{ store: BoardStore; title: string }>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!services) return;
    let disposed = false;
    let unsubscribe: (() => void) | undefined;
    setLoaded(undefined); setFailed(false);
    let draftStorage: Storage | undefined;
    let draftStorageUnavailable = false;
    try { if (!services.readOnly) draftStorage = window.localStorage; } catch { draftStorageUnavailable = true; }
    const store = createBoardStore({ reportId, layoutRepository: services.layoutRepository, draftStorage, draftStorageUnavailable,
      historyRepository:services.readOnly?undefined:services.historyRepository??reportRepository() });
    void (async () => {
      try {
        const report = await services.loadReport(reportId);
        if (disposed) return;
        store.setState({ choices: report.choices ?? {} });
        report.userMessages?.forEach(message => store.getState().applyUserMessage(message));
        report.parts.forEach(({ part, runId }) => store.getState().applyPart(part, runId));
        await store.getState().loadLayout();
        if (disposed) return;
        unsubscribe = services.subscribe?.(reportId, (part, runId) => store.getState().applyPart(part, runId),
          message => store.getState().applyUserMessage(message));
        setLoaded({ store, title: report.title });
      } catch { if (!disposed) setFailed(true); }
    })();
    return () => { disposed = true; unsubscribe?.(); store.dispose(); };
  }, [reportId, services]);
  if (!services) return <main className="route-notice"><h1>Workspace connection unavailable</h1><p>The report service is not connected.</p><a href="/">Start page</a></main>;
  if (failed) return <main className="route-notice" role="alert"><h1>This report could not be opened</h1><p>Try reopening the report when the connection is available.</p><a href="/">Start page</a></main>;
  if (!loaded) return <main className="route-notice" role="status">Opening report…</main>;
  return <Workspace key={reportId} {...loaded} {...services} />;
}
