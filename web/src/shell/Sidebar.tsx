'use client';
import React, { useRef, useState } from 'react';
import type { ReportListItem } from '../generated/contracts';
import { PanelResizer } from '../board/PanelResizer';
import { ThemeSwitch } from '../design/ThemeSwitch';
import { useAppShell } from './AppShellFrame';
import { useReportList, mutationError } from './useReports';
import { SIDEBAR_WIDTH } from './panelPreferences';
import { ShellIcon } from './ShellIcon';
import { ShellMenu } from './ShellMenu';
import { ReportTitleEditor } from './ReportTitleEditor';
import { useMotionPreference } from './motionPreference';

function dayGroup(value: string) {
  const now = new Date(), date = new Date(value);
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  const day = Date.UTC(date.getFullYear(), date.getMonth(), date.getDate());
  const days = Math.round((today - day) / 86_400_000);
  return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : days <= 7 ? 'Previous 7 days' : 'Older';
}
function updatedLabel(value: string) {
  const minutes = Math.max(0, Math.floor((Date.now() - new Date(value).getTime()) / 60_000));
  return `Updated ${minutes < 1 ? 'just now' : minutes < 60 ? `${minutes} minutes ago` : minutes < 1440
    ? `${Math.floor(minutes / 60)} hours ago` : `${Math.floor(minutes / 1440)} days ago`}`;
}

export function ReportRow({ item, current, collapsed = false, tabIndex = 0 }: {
  item: ReportListItem; current: boolean; collapsed?: boolean; tabIndex?: number;
}) {
  const reports = useReportList()!, shell = useAppShell()!;
  const [editing, setEditing] = useState(false), [pending, setPending] = useState(false), [error, setError] = useState('');
  const row = useRef<HTMLLIElement>(null);
  async function lifecycle() {
    if (pending) return;
    setPending(true); setError('');
    try { if (item.status === 'trashed') await reports.restore(item); else await shell.trash(item); }
    catch (e) { setError(mutationError(e, item.status === 'trashed' ? 'The report could not be restored. Try again.' : 'The report could not be moved to trash. Try again.')); }
    finally { setPending(false); }
  }
  const finish = () => { setEditing(false); requestAnimationFrame(() => row.current?.querySelector<HTMLElement>('a,button')?.focus()); };
  return <li className="report-row" ref={row} data-current={current || undefined}>
    {editing ? <ReportTitleEditor title={item.title} onSave={title => reports.rename(item, title)} onClose={finish} /> : <>
      {item.status === 'trashed' ? <span className="report-row-title" title={item.title}>{item.title}</span>
        : <a href={`/r/${encodeURIComponent(item.report_id)}`} aria-label={collapsed ? item.title : undefined}
          title={`${item.title} · ${updatedLabel(item.updated_at)}`} aria-current={current ? 'page' : undefined} tabIndex={tabIndex}
          onClick={e => { if (e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) { e.preventDefault(); shell.navigate(e.currentTarget.getAttribute('href')!); } }}>
          {collapsed && <span aria-hidden="true" className="report-monogram">{Array.from(item.title.trim())[0]?.toLocaleUpperCase() || 'R'}</span>}<span className="report-row-title sidebar-label" aria-hidden={collapsed||undefined}>{item.title}</span>
        </a>}
      {item.running && <span className="report-running" role="img" aria-label="Working" title="Working" />}
      {!collapsed && (item.status === 'trashed' ? <button type="button" disabled={pending} aria-label={`Restore ${item.title}`} onClick={() => void lifecycle()}>Restore</button>
        : <ShellMenu label={`Actions for ${item.title}`} icon={<ShellIcon name="more" />}>
          <button role="menuitem" type="button" onClick={() => setEditing(true)}>Rename</button>
          <button role="menuitem" type="button" disabled={pending} onClick={() => void lifecycle()}>Move to trash</button>
        </ShellMenu>)}
    </>}
    {error && <p className="report-row-error" role="alert">{error}<button onClick={() => void lifecycle()} disabled={pending}>Try again</button></p>}
  </li>;
}

export function Sidebar({ shell, pathname, width, collapsed, onWidth, onToggle, onExpand, online }: {
  shell: React.RefObject<HTMLDivElement | null>; pathname: string; width: number; collapsed: boolean;
  onWidth: (width: number) => void; onToggle: () => void; onExpand: () => void; online: boolean;
}) {
  const reports = useReportList()!, actions = useAppShell()!;
  const [search, setSearch] = useState('');
  const [focusId, setFocusId] = useState<string>();
  const motion = useMotionPreference();
  const searchRef = useRef<HTMLInputElement>(null);
  const items = (reports.view === 'active' ? reports.activeItems : reports.trashedItems)
    .filter(item => item.title.toLocaleLowerCase().includes(search.toLocaleLowerCase()));
  const visible = collapsed ? reports.activeItems.slice(0, 5) : items;
  const groups = collapsed ? [['Recent', visible] as const] : ['Today', 'Yesterday', 'Previous 7 days', 'Older']
    .map(group => [group, visible.filter(item => dayGroup(item.updated_at) === group)] as const);
  const current = (item: ReportListItem) => pathname === `/r/${encodeURIComponent(item.report_id)}`;
  const tabbable = visible.some(i => i.report_id === focusId) ? focusId : visible.find(current)?.report_id ?? visible[0]?.report_id;
  const expandSearch = () => { onExpand(); requestAnimationFrame(() => searchRef.current?.focus()); };
  return <nav className="sidebar" id="sidebar" aria-label="Reports" data-collapsed={collapsed}>
    <div className="sidebar-header">
      <a className="sidebar-brand" href="/" aria-label="Railway home" onClick={e => { e.preventDefault(); actions.newReport(); }}>
        <img src={collapsed ? '/mark.svg' : '/lockup.svg'} alt="" width={collapsed ? 28 : 112} height="28" />
      </a>
      <button type="button" className="shell-icon-button" aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        title={`${collapsed ? 'Expand' : 'Collapse'} sidebar (Ctrl/⌘ B)`} aria-expanded={!collapsed} aria-controls="sidebar" onClick={onToggle}><ShellIcon name="sidebar" /></button>
    </div>
    <button type="button" className="sidebar-new primary" aria-label="New report" title="New report (Ctrl/⌘ Shift O)" onClick={actions.newReport}>
      <ShellIcon name="plus" /><span className="sidebar-label" aria-hidden={collapsed||undefined}>New report</span></button>
    {collapsed ? <button className="shell-icon-button sidebar-search-button" aria-label="Search reports" title="Search reports" onClick={expandSearch}><ShellIcon name="search" /></button>
      : <div className="sidebar-search"><ShellIcon name="search" /><input type="search" ref={searchRef} aria-label="Search reports" placeholder="Search reports" value={search} onInput={e => setSearch(e.currentTarget.value)} /></div>}
    <div className="sidebar-scroll" onKeyDown={event => {
      if (!(event.target instanceof HTMLElement) || event.target.tagName !== 'A') return;
      const links = Array.from(event.currentTarget.querySelectorAll<HTMLAnchorElement>('.report-row > a'));
      const index = links.indexOf(event.target as HTMLAnchorElement);
      const next = event.key === 'ArrowDown' ? (index + 1) % links.length : event.key === 'ArrowUp' ? (index - 1 + links.length) % links.length
        : event.key === 'Home' ? 0 : event.key === 'End' ? links.length - 1 : undefined;
      if (next !== undefined) { event.preventDefault(); setFocusId(visible[next]?.report_id); links[next]?.focus(); }
    }}>
      {!collapsed && reports.view === 'trashed' && <div className="sidebar-trash-heading"><h2>Trash</h2><button onClick={() => reports.setView('active')}>All reports</button></div>}
      {!online && <p className="sidebar-note" role="status">Offline · Showing loaded reports</p>}
      {reports.list.isPending && reports.list.fetchStatus !== 'paused' && <div className="sidebar-loading" aria-label="Loading reports" role="status">{Array.from({ length: 6 }, (_, i) => <span key={i} />)}</div>}
      {reports.list.isError && <div className="sidebar-note" role="status"><p>Reports could not be loaded.</p><button onClick={() => void reports.list.refetch()}>Retry</button></div>}
      {groups.map(([label, rows]) => !!rows.length && <section className="report-group" key={label} aria-label={label}>
        {!collapsed && <h2>{label}</h2>}<ul>{rows.map(item => <ReportRow key={item.report_id} item={item} current={current(item)} collapsed={collapsed} tabIndex={item.report_id === tabbable ? 0 : -1} />)}</ul>
      </section>)}
      {!collapsed && !items.length && !reports.list.isPending && !reports.list.isError && <p className="sidebar-note">{search ? 'No matching reports.' : reports.view === 'trashed' ? 'Trash is empty.' : 'No reports yet. Ask your first question.'}</p>}
      {!collapsed && reports.list.hasNextPage && <button className="sidebar-load-more" disabled={reports.list.isFetching} onClick={() => void reports.list.fetchNextPage()}>Load more reports</button>}
    </div>
    <footer className="sidebar-footer">
      <button type="button" className="sidebar-trash" aria-label="Trash" title="Trash" onClick={() => { onExpand(); reports.setView('trashed'); setSearch(''); }}><ShellIcon name="trash" /><span className="sidebar-label" aria-hidden={collapsed||undefined}>Trash</span></button>
      <ShellMenu label="Settings" icon={<ShellIcon name="settings" />} dialog><h2>Settings</h2><p>Colour theme</p><ThemeSwitch />
        <label className="settings-motion">Motion<select aria-label="Motion" value={motion.motion} onChange={e => motion.update(e.currentTarget.value)}>
          <option value="system">Follow system</option><option value="reduce">Reduce motion</option></select></label>
      </ShellMenu>
    </footer>
    <PanelResizer width={width} onChange={onWidth} shell={shell} controls="sidebar" side="left" limits={SIDEBAR_WIDTH}
      variable="--sidebar-width" label="Resize sidebar" collapsed={collapsed} collapsedWidth={56} onToggle={onToggle} />
  </nav>;
}
