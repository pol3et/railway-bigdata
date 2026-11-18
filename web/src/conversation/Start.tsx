'use client';
import React, { useEffect, useState } from 'react';
import { useWorkspaceServices } from '../board/WorkspaceProvider';
import { ThemeSwitch } from '../design/ThemeSwitch';
import { submitOnEnter } from './submitOnEnter';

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
    <div className="start-top"><button type="button" onClick={()=>window.location.assign('/')} className="start-brand" aria-label="Railway home"><b aria-hidden="true">R</b><span aria-hidden="true">RAILWAY</span></button><ThemeSwitch /></div>
    <div className="start-content"><span className="eyebrow">A QUESTION. A SOURCE. A CLEARER PICTURE.</span>
      <h1>Ask about Europe’s<br />railways</h1>
      <p className="start-description">Explore loaded railway measures. Compare countries and periods. Read the evidence.</p>
      <form className="start-composer" onSubmit={event => void submit(event)}>
        <label className="sr-only" htmlFor="question">Ask a railway question</label>
        <textarea id="question" value={question} onChange={event => setQuestion(event.target.value)} onKeyDown={submitOnEnter} placeholder="Ask a question…" rows={3} />
        <button className="primary" type="submit" aria-label="Start report" disabled={!services || !question.trim() || pending}>↑</button>
      </form>
      {!!exampleQuestions.length && <p className="example-label" id="example-label">Try an example. It fills the box above; press Enter or the arrow to send.</p>}
      <div className="example-questions" role="group" aria-labelledby={exampleQuestions.length ? 'example-label' : undefined} aria-label={exampleQuestions.length ? undefined : 'Example questions'}>
        {exampleQuestions.map(text => <button type="button"
        key={text} onClick={() => { setQuestion(text); document.getElementById('question')?.focus(); }}>{text}</button>)}</div>
      {failed && <div className="status-note" data-tone="critical" role="alert"><span className="status-icon" aria-hidden="true">!</span>
        <strong>Your question could not be sent.</strong><p>Your draft is kept. Try again in a moment.</p></div>}
      {!services && <div className="status-note connection-note" data-tone="warning" role="status"><span className="status-icon" aria-hidden="true">!</span>
        <strong>The workspace service is not connected.</strong><p>You can write a question, but it cannot be sent until the service is available.</p></div>}
    </div><footer className="start-footer">Railway research · Sources stay attached to the answer</footer>
  </main>;
}
