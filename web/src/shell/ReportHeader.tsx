'use client';
import React, { useRef, useState } from 'react';
import { useStore } from 'zustand';
import type { BoardStore } from '../board/store';
import { useReportList } from './useReports';
import { useAppShell } from './AppShellFrame';
import { ReportTitleEditor } from './ReportTitleEditor';
import { ShellMenu } from './ShellMenu';
import { ShellIcon } from './ShellIcon';
import { History } from '../board/History';

export function ReportHeader({ store, title, readOnly, chatExpanded, toggleChat }: {
  store: BoardStore; title: string; readOnly?: boolean; chatExpanded: boolean; toggleChat: () => void;
}) {
  const reports = useReportList(), shell = useAppShell();
  const reportId = useStore(store, s => s.reportId), head = useStore(store, s => s.reportVersion), saveState = useStore(store, s => s.saveState);
  const running = useStore(store, s => Object.values(s.activeRuns).some(Boolean));
  const [editing, setEditing] = useState(false), [message, setMessage] = useState(''), [pending, setPending] = useState(false);
  const titleButton = useRef<HTMLButtonElement>(null);
  const item = reports?.activeItems.find(r => r.report_id === reportId);
  const currentTitle = item?.title ?? title;
  const labels = { saved: 'Saved', saving: 'Saving…', retrying: 'Not saved', unavailable: "Layout won't be saved in this browser",
    conflict: 'Not saved', paused: 'Not saved' };
  const finish = () => { setEditing(false); requestAnimationFrame(() => titleButton.current?.focus()); };
  async function menuAction(action: 'copy' | 'present' | 'trash') {
    setMessage(''); setPending(true);
    try {
      if (action === 'copy') { await navigator.clipboard.writeText(window.location.href); setMessage('Link copied'); }
      else if (action === 'present') { await document.querySelector<HTMLElement>('.workspace-main')?.requestFullscreen(); }
      else if (item && shell) await shell.trash({ ...item, report_version: Math.max(head, item.report_version) });
    } catch { setMessage(action === 'copy' ? 'The link could not be copied.' : action === 'present' ? 'Presentation could not be opened.' : 'The report could not be moved to trash. Try again.'); }
    finally { setPending(false); }
  }
  return <header className="report-header shell-report-header">
    <h1><button ref={titleButton} className="report-title-button" title="Rename report" disabled={!reports || readOnly}
      onClick={() => setEditing(true)}>{currentTitle}</button></h1>
    <div data-slot="history"><History store={store} readOnly={readOnly}/></div>
    <span className="save-state" role="status" data-state={readOnly ? 'read-only' : saveState}>
      {readOnly ? 'Read-only report' : running && saveState === 'saved' ? 'Updating report…' : labels[saveState]}
      {saveState === 'retrying' && <button onClick={() => void store.getState().loadLayout()}>Retry</button>}
    </span>
    <button type="button" className="chat-toggle shell-icon-button" aria-controls="conversation-panel" aria-expanded={chatExpanded}
      aria-label={chatExpanded ? 'Close conversation' : 'Conversation'} title={`${chatExpanded ? 'Close conversation' : 'Conversation'} (Ctrl/⌘ J)`} onClick={toggleChat}>
      <ShellIcon name="chat" /><span className="chat-toggle-label">Conversation</span>
    </button>
    <ShellMenu label="Report actions" icon={<ShellIcon name="more" />}>
      <button type="button" role="menuitem" disabled={!reports || readOnly} onClick={() => setEditing(true)}>Rename</button>
      <button type="button" role="menuitem" disabled={pending} onClick={() => void menuAction('copy')}>Copy link</button>
      <button type="button" role="menuitem" disabled={pending} onClick={() => void menuAction('present')}>Present</button>
      <button type="button" role="menuitem" disabled={pending || !item || readOnly} onClick={() => void menuAction('trash')}>Move to trash</button>
    </ShellMenu>
    {editing && reports && <div className="header-title-editor"><ReportTitleEditor title={currentTitle}
      onSave={draft => reports.rename({ report_id: reportId, report_version: Math.max(head, item?.report_version ?? 0) }, draft)} onClose={finish} /></div>}
    {message && <p className="header-message" role="status">{message}</p>}
  </header>;
}
