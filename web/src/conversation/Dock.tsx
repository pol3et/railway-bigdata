'use client';
import React from 'react';
import { Feedback, type FeedbackActions } from './Feedback';
import type { Display, Segment } from '../stream/types';
import { useStore } from 'zustand';
import { Answer } from './cards/Answer';
import { Question } from './cards/Question';
import { Composer } from './Composer';
import type { BoardStore } from '../board/store';
import type { AnswerBindings, AnswerTo, SendRequest } from '../board/types';
import type { WebSearchActions } from './cards/WebSearch';

export type DockActions = FeedbackActions & WebSearchActions & { onSend?: (request: SendRequest) => void | Promise<void>;
  answerBindings?: AnswerBindings; displayFor?: (run: string) => Display | undefined;
  onStop?: (run: string) => Promise<void>; onRetry?: (run: string, report: string) => Promise<void>;
  onBoundValue?: (segment: Segment, run: string) => void;
  onAnswer?: (request: AnswerTo) => void | Promise<void>;
  onEvidence?: (id: string, run?: string) => void; onFetch?: (linkId: string) => void };

// Run outcomes in words; each label keeps the status word (completed, partial) readable.
const runLabels: Record<string, string> = { completed: 'Completed', partial: 'Partial answer',
  needs_input: 'Waiting for your input', awaiting_approval: 'Waiting for approval', refused: 'Refused',
  failed: 'Failed', cancelled: 'Stopped' };

export function Dock({ store, onClose, ...actions }: { store: BoardStore; onClose?: () => void } & DockActions) {
  const activeRuns = useStore(store, state => state.activeRuns);
  const parts = useStore(store, state => state.parts);
  const userMessages = useStore(store, state => state.userMessages);
  const runIds = [...new Set([...Object.values(userMessages).map(message => message.runId),
    ...Object.values(parts).map(part => part.runId)])];
  function openWidget(id: string) {
    const tile = document.getElementById(`widget-${id}`);
    tile?.scrollIntoView({ block: 'nearest', behavior: 'auto' });
    tile?.classList.remove('tile-highlight');
    requestAnimationFrame(() => tile?.classList.add('tile-highlight'));
  }
  return <aside className="conversation-dock" aria-label="Conversation">
    <header className="dock-header"><h2>Conversation</h2><span className="badge">Evidence led</span>
      {onClose && <button type="button" className="dock-close" aria-label="Close conversation" onClick={onClose}>×</button>}</header>
    <div className="conversation-history" role="log" aria-label="Conversation messages">
      {!runIds.length && <p className="dock-empty">Ask “What can I research?” to see loaded measures, countries, periods and example questions.</p>}
      {runIds.map(runId => <section key={runId} className="conversation-turn" aria-label="Conversation turn">
        {Object.values(userMessages).filter(message => message.runId === runId).map(message =>
          <div key={message.id} className="user-message"><small>You</small><p>{message.text}</p></div>)}
        {Object.values(parts).some(p => p.runId === runId && p.type === 'data-source') && <details className="source-list"><summary>Source observations</summary>
          {Object.entries(parts).filter(([, p]) => p.runId === runId && p.type === 'data-source').map(([key, p]) => p.type === 'data-source' && <div className="source-line" key={key}><button onClick={() => actions.onEvidence?.(p.data.evidenceId, runId)}>{p.data.publisher} · {p.data.title}</button></div>)}
        </details>}
        {Object.entries(parts).filter(([, part]) => part.runId === runId).map(([key, part]) => {
        switch (part.type) {
          case 'data-answer': return <Answer key={key} answer={part.data} bindings={actions.answerBindings} {...actions} display={actions.displayFor?.(runId)} onEvidence={id => actions.onEvidence?.(id, runId)} onBoundValue={segment => actions.onBoundValue?.(segment, runId)} onWidget={openWidget}
            widgetTitle={id => store.getState().widgets[id]?.current.spec?.title} reportId={store.getState().reportId} />;
          case 'data-question': return <Question key={key} question={part.data} store={store} onAnswer={actions.onAnswer} />;
          case 'data-progress': {
            const done = part.data.status === 'done' || Object.values(parts).some(p => p.runId === runId && p.type === 'data-run');
            return <p key={key} className="progress-line" role="status" data-state={done ? 'done' : part.data.status}>
              <span className="progress-mark" aria-hidden="true">{done ? '✓' : ''}</span>{part.data.label}</p>;
          }
          case 'data-source': return null;
          case 'data-error': return <div className="status-note error-card" data-tone="critical" role="alert" key={key}><span className="status-icon" aria-hidden="true">!</span>
            <strong>{part.data.message}</strong><small>Reference for support: {part.data.traceRef}</small></div>;
          case 'data-coverage': return !part.data.gaps.length ? null : <div className="status-note coverage-card" data-tone="info" key={key}>
            <span className="status-icon" aria-hidden="true">i</span><strong>Coverage gap</strong>
            {part.data.gaps.map((gap, i) => <p key={i}><b>{gap.subject}:</b> {gap.needed}</p>)}
          </div>;
          case 'data-run': return <div key={key} className="run-status" role="status" data-status={part.data.status}>
            <span>{runLabels[part.data.status] ?? part.data.status.replaceAll('_', ' ')}</span>
            {['failed','partial'].includes(part.data.status) && actions.onRetry && <button onClick={() => void actions.onRetry?.(runId, store.getState().reportId)}>Retry</button>}</div>;
          default: return null; // Deferred parts remain typed and retained, without controls.
        }
        })}
        {actions.onFeedback && Object.values(parts).some(p=>p.runId===runId && p.type==='data-run') && <Feedback store={store} run={runId} initial={actions.feedbackFor?.(runId)} send={actions.onFeedback} />}
      </section>)}
    </div>
    {Object.entries(activeRuns).filter(([,active]) => active).map(([run]) => <div className="dock-stop" key={run}>
      <span className="dock-working" role="status">Working on your question…</span>
      <button onClick={() => void actions.onStop?.(run)} disabled={!actions.onStop}>Stop</button></div>)}
    <Composer store={store} onSend={actions.onSend} />
  </aside>;
}
