'use client';
import React, { useEffect, useState } from 'react';
import { useWorkspaceServices } from '../board/WorkspaceProvider';

export function Start() {
  const services = useWorkspaceServices();
  const [exampleQuestions, setExamples] = useState<string[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/capabilities', { signal: controller.signal }).then(response => {
      if (!response.ok) throw new Error('Coverage unavailable');
      return response.json();
    }).then(data => setExamples(data.examples ?? [])).catch(() => {});
    return () => controller.abort();
  }, []);
  const [question, setQuestion] = useState('');
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!question.trim() || !services || pending) return;
    setPending(true); setFailed(false);
    try { const id = await services.startReport(question); window.location.assign(`/r/${encodeURIComponent(id)}`); }
    catch { setFailed(true); setPending(false); }
  }
  return <main className="start-page">
    <a href="/" className="start-brand">R <span>RAILWAY</span></a>
    <div className="start-content"><span className="eyebrow">A QUESTION. A SOURCE. A CLEARER PICTURE.</span>
      <h1>Ask about Europe’s<br />railways</h1>
      <p className="start-description">Explore loaded railway measures. Compare countries and periods. Read the evidence.</p>
      <form className="start-composer" onSubmit={event => void submit(event)}>
        <label className="sr-only" htmlFor="question">Ask a railway question</label>
        <textarea id="question" value={question} onChange={event => setQuestion(event.target.value)} placeholder="Ask a question…" rows={3} />
        <button className="primary" type="submit" aria-label="Start report" disabled={!services || !question.trim() || pending}>↑</button>
      </form>
      <div className="example-questions" aria-label="Example questions">{exampleQuestions.map(text => <button
        key={text} onClick={() => { setQuestion(text); document.getElementById('question')?.focus(); }}>{text} <span aria-hidden="true">↗</span></button>)}</div>
      {failed && <p role="alert">Your question could not be sent. Your draft is kept.</p>}
      {!services && <p className="connection-note" role="status">The workspace service is not connected.</p>}
    </div><footer className="start-footer">Railway research · Sources stay attached to the answer</footer>
  </main>;
}
