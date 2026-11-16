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

export type DockActions = FeedbackActions & { onSend?: (request: SendRequest) => void | Promise<void>;
  answerBindings?: AnswerBindings; displayFor?: (run: string) => Display | undefined;
  onStop?: (run: string) => Promise<void>; onRetry?: (run: string, report: string) => Promise<void>;
  onBoundValue?: (segment: Segment, run: string) => void;
  onAnswer?: (request: AnswerTo) => void | Promise<void>;
  onEvidence?: (id: string, run?: string) => void; onFetch?: (linkId: string) => void };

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
          case 'data-answer': return <Answer key={key} answer={part.data} bindings={actions.answerBindings} {...actions} display={actions.displayFor?.(runId)} onEvidence={id => actions.onEvidence?.(id, runId)} onBoundValue={segment => actions.onBoundValue?.(segment, runId)} onWidget={openWidget} />;
          case 'data-question': return <Question key={key} question={part.data} store={store} onAnswer={actions.onAnswer} />;
          case 'data-progress': return <p key={key} className="progress-line" role="status">{part.data.status === 'done' || Object.values(parts).some(p => p.runId === runId && p.type === 'data-run') ? '✓' : '◷'} {part.data.label}</p>;
          case 'data-source': return null;
          case 'data-error': return <div className="error-card" role="alert" key={key}>⊗ {part.data.message}<small>ref {part.data.traceRef}</small></div>;
          case 'data-coverage': return !part.data.gaps.length ? null : <div className="coverage-card" key={key}>
            {part.data.gaps.map((gap, i) => <p key={i}>ⓘ {gap.subject}: {gap.needed}</p>)}
          </div>;
          case 'data-run': return <div key={key} className="run-status" role="status">{part.data.status.replaceAll('_', ' ')}{['failed','partial'].includes(part.data.status) && actions.onRetry && <button onClick={() => void actions.onRetry?.(runId, store.getState().reportId)}>Retry</button>}</div>;
          default: return null; // Deferred parts remain typed and retained, without controls.
        }
        })}
        {actions.onFeedback && Object.values(parts).some(p=>p.runId===runId && p.type==='data-run') && <Feedback store={store} run={runId} initial={actions.feedbackFor?.(runId)} send={actions.onFeedback} />}
      </section>)}
    </div>
    {Object.entries(activeRuns).filter(([,active]) => active).map(([run]) => <button key={run} onClick={() => void actions.onStop?.(run)} disabled={!actions.onStop}>Stop</button>)}
    <Composer store={store} onSend={actions.onSend} />
  </aside>;
}
