'use client';
import React, { createContext, useContext, useEffect, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { reportRepository } from '../reports/repository';
import type { ReportListItem } from '../generated/contracts';
import { ReportsContext, useReports, mutationError, type ReportsRepository } from './useReports';
import { Sidebar } from './Sidebar';
import { isTextEntry, SIDEBAR_WIDTH, usePanelPreference } from './panelPreferences';
import { ShellIcon } from './ShellIcon';
import {Shortcuts} from './Shortcuts';

type ShellActions = { navigate: (path: string) => void; newReport: () => void; toggleSidebar: () => void;
  trash: (item: ReportListItem) => Promise<void>; collapsed: boolean };
const ShellContext = createContext<ShellActions | null>(null);
export const useAppShell = () => useContext(ShellContext);

type Props = { children: React.ReactNode; pathname: string; navigate: (path: string) => void; repository?: ReportsRepository; queryClient?: QueryClient };
const defaultRepository = reportRepository();
export function AppShellFrame(props: Props) {
  const [client] = useState(() => props.queryClient ?? new QueryClient());
  return <QueryClientProvider client={client}><Frame {...props} /></QueryClientProvider>;
}
function Frame({ children, pathname, navigate, repository = defaultRepository }: Props) {
  const reports = useReports(repository);
  const [sidebar, setSidebar] = usePanelPreference('railway.sidebar', SIDEBAR_WIDTH);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [quietSidebar, setQuietSidebar] = useState(false);
  const [toast, setToast] = useState<{ item: ReportListItem; error: string; busy: boolean }>();
  const [online, setOnline] = useState(true);
  const shell = useRef<HTMLDivElement>(null), mobileTrigger = useRef<HTMLButtonElement>(null);
  const closeSidebar = () => { setMobileOpen(false); requestAnimationFrame(() => mobileTrigger.current?.focus()); };
  const toggleSidebar = (quiet = false) => {
    setQuietSidebar(quiet);
    if (window.innerWidth < 1024) setMobileOpen(open => !open);
    else setSidebar(s => ({ ...s, collapsed: !s.collapsed }));
  };
  const go = (path: string) => { setMobileOpen(false); navigate(path); };
  const newReport = () => { reports.setView('active'); go('/'); requestAnimationFrame(() => document.getElementById('question')?.focus()); };
  useEffect(() => {
    const handle = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || isTextEntry(e.target)) return;
      if (e.key.toLowerCase() === 'b' && !e.shiftKey) { e.preventDefault(); toggleSidebar(true); }
      if (e.key.toLowerCase() === 'o' && e.shiftKey) { e.preventDefault(); newReport(); }
    };
    window.addEventListener('keydown', handle);
    return () => window.removeEventListener('keydown', handle);
  });
  useEffect(() => {
    const update = () => setOnline(window.navigator.onLine);
    update(); window.addEventListener('online', update); window.addEventListener('offline', update);
    return () => { window.removeEventListener('online', update); window.removeEventListener('offline', update); };
  }, []);
  useEffect(() => { setMobileOpen(false); void reports.refresh(); }, [pathname]);
  useEffect(() => {
    if (!toast || toast.busy || toast.error) return;
    const timer = setTimeout(() => setToast(undefined), 8000);
    return () => clearTimeout(timer);
  }, [toast]);
  useEffect(() => {
    if (!mobileOpen) return;
    const nav = shell.current?.querySelector<HTMLElement>('#sidebar');
    nav?.querySelector<HTMLElement>('a,button')?.focus();
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); closeSidebar(); }
      if (event.key === 'Tab') {
        const focusable = Array.from(nav?.querySelectorAll<HTMLElement>('a[href],button:not(:disabled),input') ?? []).filter(el => el.tabIndex >= 0 && el.getClientRects().length);
        const first = focusable[0], last = focusable.at(-1);
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
        if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
      }
    };
    document.addEventListener('keydown', key);
    return () => document.removeEventListener('keydown', key);
  }, [mobileOpen]);
  async function trash(item: ReportListItem) {
    if (!window.confirm(`Move “${item.title}” to trash? It will leave your active reports. You can restore it from Trash.`)) return;
    await reports.trash(item); setToast({ item, error: '', busy: false });
    if (pathname === `/r/${encodeURIComponent(item.report_id)}`) go('/');
  }
  async function undoTrash() {
    if (!toast || toast.busy) return;
    setToast({ ...toast, busy: true });
    try { await reports.restore(toast.item); setToast(undefined); }
    catch (e) { setToast({ ...toast, busy: false, error: mutationError(e, 'Restore failed. Try Undo again.') }); }
  }
  return <ReportsContext.Provider value={reports}><ShellContext.Provider value={{ navigate: go, newReport, toggleSidebar:()=>toggleSidebar(), trash, collapsed: sidebar.collapsed }}>
    <div className="app-shell" ref={shell} data-motion-quiet={quietSidebar||undefined} data-sidebar-collapsed={sidebar.collapsed} data-sidebar-open={mobileOpen || undefined}
      style={{ '--sidebar-width': `${sidebar.collapsed ? 56 : sidebar.width}px` } as React.CSSProperties}>
      <Sidebar shell={shell} pathname={pathname} width={sidebar.width} collapsed={sidebar.collapsed && !mobileOpen}
        onWidth={width => setSidebar({ width })} onToggle={mobileOpen ? closeSidebar : () => toggleSidebar()}
        onExpand={() => setSidebar({ collapsed: false })} online={online} />
      {mobileOpen && <button className="sidebar-scrim" aria-label="Close reports" tabIndex={-1} onClick={closeSidebar} />}
      <div className="app-outlet" inert={mobileOpen || undefined}>
        <button ref={mobileTrigger} className="sidebar-mobile-toggle shell-icon-button" aria-label="Open reports" aria-expanded={mobileOpen}
          aria-controls="sidebar" onClick={() => setMobileOpen(true)} title="Open reports"><ShellIcon name="sidebar" /></button>
        {children}<Shortcuts/>
      </div>
      {toast && <div className="shell-toast" role="status"><span>Moved to trash</span>
        <button type="button" disabled={toast.busy} onClick={() => void undoTrash()}>Undo</button>
        <button type="button" aria-label="Dismiss notification" onClick={() => setToast(undefined)}>×</button>
        {toast.error && <span>{toast.error}</span>}</div>}
    </div>
  </ShellContext.Provider></ReportsContext.Provider>;
}
