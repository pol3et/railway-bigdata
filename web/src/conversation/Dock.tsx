'use client';
import React from 'react';
import type { Display, Segment } from '../stream/types';
import { useStore } from 'zustand';
import { Answer } from './cards/Answer';
import { Question } from './cards/Question';
import { Composer } from './Composer';
import type { BoardStore } from '../board/store';
import type { AnswerBindings, AnswerTo, SendRequest } from '../board/types';

export type DockActions = { onSend?: (request: SendRequest) => void | Promise<void>;
  answerBindings?: AnswerBindings; displayFor?: (run: string) => Display | undefined;
  onStop?: (run: string) => Promise<void>; onRetry?: (run: string, report: string) => Promise<void>;
  onBoundValue?: (segment: Segment, run: string) => void;
  onAnswer?: (request: AnswerTo) => void | Promise<void>;
  onEvidence?: (id: string, run?: string) => void; onFetch?: (linkId: string) => void };

export function Dock({ store, ...actions }: { store: BoardStore } & DockActions) {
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
    <header className="dock-header"><h2>Conversation</h2><span className="badge">Evidence led</span></header>
    <div className="conversation-history" role="log" aria-label="Conversation messages">
      {!runIds.length && <p className="dock-empty">Ask about a project, compare a measure, or read a document.</p>}
      {runIds.map(runId => <section key={runId} className="conversation-turn" aria-label="Conversation turn">
        {Object.values(userMessages).filter(message => message.runId === runId).map(message =>
          <div key={message.id} className="user-message"><small>You</small><p>{message.text}</p></div>)}
        {Object.entries(parts).filter(([, part]) => part.runId === runId).map(([key, part]) => {
        switch (part.type) {
          case 'data-answer': return <Answer key={key} answer={part.data} bindings={actions.answerBindings} {...actions} display={actions.displayFor?.(runId)} onEvidence={id => actions.onEvidence?.(id, runId)} onBoundValue={segment => actions.onBoundValue?.(segment, runId)} onWidget={openWidget} />;
          case 'data-question': return <Question key={key} question={part.data} store={store} onAnswer={actions.onAnswer} />;
          case 'data-progress': return <p key={key} className="progress-line" role="status">{part.data.status === 'done' ? '✓' : '◷'} {part.data.label}</p>;
          case 'data-source': return <div className="source-line" key={key}>¶ {actions.onEvidence
            ? <button onClick={() => actions.onEvidence?.(part.data.evidenceId, runId)}>{part.data.title}</button> : part.data.title}
            <small>{part.data.publisher} · {part.data.strength?.replaceAll('_', ' ')}</small></div>;
          case 'data-error': return <div className="error-card" role="alert" key={key}>⊗ {part.data.message}<small>ref {part.data.traceRef}</small></div>;
          case 'data-coverage': return <div className="coverage-card" key={key}>
            {part.data.gaps.map((gap, i) => <p key={i}>ⓘ {gap.subject}: {gap.needed}</p>)}
          </div>;
          case 'data-run': return <div key={key} className="run-status" role="status">{part.data.status.replaceAll('_', ' ')}{['failed','partial'].includes(part.data.status) && actions.onRetry && <button onClick={() => void actions.onRetry?.(runId, store.getState().reportId)}>Retry</button>}</div>;
          default: return null; // Deferred parts remain typed and retained, without controls.
        }
        })}
      </section>)}
    </div>
    {Object.entries(activeRuns).filter(([,active]) => active).map(([run]) => <button key={run} onClick={() => void actions.onStop?.(run)} disabled={!actions.onStop}>Stop</button>)}
    <Composer store={store} onSend={actions.onSend} />
  </aside>;
}
