'use client';
import React, { useState } from 'react';
import { useStore } from 'zustand';
import type { BoardStore } from '../../board/store';
import type { AnswerTo, QuestionPart } from '../../board/types';

export function Question({ question, store, onAnswer }: { question: QuestionPart; store: BoardStore;
  onAnswer?: (request: AnswerTo) => void | Promise<void> }) {
  const selected = useStore(store, state => state.choices[question.questionId]);
  const [error, setError] = useState(false);
  const [pending, setPending] = useState(false);
  const choice = question.options.find(option => option.id === selected);
  async function pick(id: string) {
    if (!onAnswer || pending) return;
    store.getState().choose(question.questionId, id);
    setPending(true); setError(false);
    try { await onAnswer({ answerTo: { questionId: question.questionId, choiceId: id } }); }
    catch { setError(true); }
    finally { setPending(false); }
  }
  return <article className="question-card" aria-label="Assistant question">
    <strong>ⓘ {question.text}</strong>
    {choice ? <p className="chosen-choice">You chose: <strong>{choice.label}</strong></p>
      : <div className="question-options">{question.options.map(option => <button key={option.id}
        disabled={!onAnswer || pending} onClick={() => void pick(option.id)}>
        <strong>{option.label}</strong><small>{option.consequence}</small>
      </button>)}</div>}
    {error && <p role="alert">Your choice could not be sent. <button onClick={() => void pick(selected)}>Retry choice</button></p>}
  </article>;
}
