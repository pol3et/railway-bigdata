'use client';
import React, { useRef, useState } from 'react';
import { useStore } from 'zustand';
import type { BoardStore } from '../../board/store';
import type { AnswerTo, QuestionPart } from '../../board/types';
import type {ApplyAskPatch} from '../../stream/agentic';
import {ActionChip} from '../ActionChip';

export function Question({ question, store, onAnswer, onApplyAskPatch, actionPending }: { question: QuestionPart; store: BoardStore;
  onAnswer?: (request: AnswerTo) => void | Promise<void>; onApplyAskPatch?: ApplyAskPatch; actionPending?: boolean }) {
  const selected = useStore(store, state => state.choices[question.questionId]);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const lock = useRef(false);
  const choice = question.options.find(option => option.id === selected);
  async function pick(id: string) {
    if (!onAnswer || lock.current || actionPending) return;
    lock.current = true; setPending(true); setError('');
    try { await onAnswer({ answerTo: { questionId: question.questionId, choiceId: id } }); store.getState().choose(question.questionId, id); }
    catch (e) { setError(e instanceof Error ? e.message : 'Your choice could not be sent. Try again.'); }
    finally { lock.current = false; setPending(false); }
  }
  return <article className="question-card" aria-label="Assistant question">
    <strong>{question.text}</strong>
    {'explanations' in question&&question.explanations?.map((text,i)=><p className="question-explanation" key={i}>{text}</p>)}
    {choice ? <p className="chosen-choice">You chose: <strong className="reading-chip">{choice.label}</strong></p>
      : <div className="question-options">{'kind' in question && question.kind === 'ask_patch'
        ? question.options.map(option => <ActionChip key={option.id} {...option} reportId={store.getState().reportId}
          onApplyAskPatch={onApplyAskPatch} pending={actionPending} onAccepted={() => store.getState().choose(question.questionId, option.id)}/>)
        : question.options.map(option => <button key={option.id} type="button"
        disabled={!onAnswer || pending || actionPending} onClick={() => void pick(option.id)}>
        <strong>{option.label}</strong><small>{option.consequence}</small>
      </button>)}</div>}
    {!choice&&<button type="button" className="chip" onClick={()=>document.getElementById('followup')?.focus()}>Answer in my own words</button>}
    {pending && <p>Sending choice…</p>}
    {error && <p role="alert">{error}</p>}
  </article>;
}
