'use client';
import React, { useEffect, useRef, useState } from 'react';
import { useWorkspaceServices } from '../board/WorkspaceProvider';
import { RecentReports } from '../shell/RecentReports';
import { submitOnEnter } from './submitOnEnter';

type Example = { id: string; kind: string; text: string; shows: string; skill: string };
const kinds: Record<string, { label: string; path: string }> = {
  compare: { label: 'Compare', path: 'M3 14h4l4-8h6M3 6h4l4 8h6' },
  rank: { label: 'Rank', path: 'M4 5h12M4 10h8M4 15h4' },
  change: { label: 'Change', path: 'M3 15l5-5 3 3 6-8M12 5h5v5' },
  gaps: { label: 'Explore gaps', path: 'M3 12h4m3-3 2-2m3-2h2' },
  quarters: { label: 'By quarter', path: 'M3 4h14v13H3zM3 8h14M7 8v9M12 8v9' },
  documents: { label: 'Read documents', path: 'M5 3h7l3 3v11H5zM8 8h4M8 11h4M8 14h3' },
  project: { label: 'Project costs', path: 'M3 8h14v9H3zM7 8V4h6v4M3 12h14' },
  web: { label: 'Find sources', path: 'M8 3a5 5 0 1 0 0 10 5 5 0 0 0 0-10M12 12l5 5' },
};

function Signature() {
  const [play, setPlay] = useState(false);
  const visited = useRef<boolean | null>(null);
  useEffect(() => {
    const media = window.matchMedia?.('(prefers-reduced-motion: reduce)');
    if (visited.current === null) {
      visited.current = true;
      try {
        const seen = window.sessionStorage.getItem('railway.start.signature');
        window.sessionStorage.setItem('railway.start.signature', 'seen');
        setPlay(!seen && !!media && !media.matches);
      } catch { /* No persistent session marker: keep the finished line static. */ }
    }
    const stop = () => { if (media?.matches) setPlay(false); };
    media?.addEventListener('change', stop);
    return () => media?.removeEventListener('change', stop);
  }, []);
  return <svg className="start-signature" viewBox="0 0 280 64" aria-hidden="true" data-play={play}>
    <path className="signature-track" d="M8 48H272" />
    <path className="signature-line" pathLength="1" d="M8 48L60 48L92 16L136 16L164 44L204 44L240 8L272 8" />
    <path className="signature-second" pathLength="1" d="M8 56L60 56L92 24L136 24L164 52L204 52L232 24L272 24" />
  </svg>;
}

export function Start() {
  const services = useWorkspaceServices();
  const [exampleQuestions, setExamples] = useState<Example[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/capabilities', { signal: controller.signal }).then(response => {
      if (!response.ok) throw new Error('Coverage unavailable');
      return response.json();
    }).then(data => {
      if (!controller.signal.aborted) setExamples(Array.isArray(data.examples) ? data.examples.filter((item: Example) =>
        item && typeof item.text === 'string' && typeof item.shows === 'string' && item.kind in kinds) : []);
    }).catch(() => {});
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
    <div className="start-content">
      <div className="start-hero"><h1><img src="/lockup.svg" alt="Railway" width="196" height="48" /></h1><Signature /></div>
      <form className="start-composer" onSubmit={event => void submit(event)}>
        <label className="sr-only" htmlFor="question">Ask a railway question</label>
        <textarea id="question" value={question} onChange={event => setQuestion(event.target.value)} onKeyDown={submitOnEnter} placeholder="Ask a question…" rows={3} />
        <button className="primary" type="submit" aria-label="Start report" disabled={!services || !question.trim() || pending}>↑</button>
      </form>
      {!!exampleQuestions.length && <p className="example-label" id="example-label">Choose a question to edit, then press Enter to ask.</p>}
      <div className="example-questions" role="group" aria-labelledby={exampleQuestions.length ? 'example-label' : undefined} aria-label={exampleQuestions.length ? undefined : 'Example questions'}>
        {exampleQuestions.map(example => <button type="button" key={example.id}
          onClick={() => { setQuestion(example.text); document.getElementById('question')?.focus(); }}>
          <span className="example-kind"><svg viewBox="0 0 20 20" aria-hidden="true"><path d={kinds[example.kind].path} /></svg>{kinds[example.kind].label}</span>
          <span className="example-text">{example.text}</span><span className="example-shows">{example.shows}</span>
        </button>)}</div>
      {failed && <div className="status-note" data-tone="critical" role="alert"><span className="status-icon" aria-hidden="true">!</span>
        <strong>Your question could not be sent.</strong><p>Your draft is kept. Try again in a moment.</p></div>}
      {!services && <div className="status-note connection-note" data-tone="warning" role="status"><span className="status-icon" aria-hidden="true">!</span>
        <strong>The workspace service is not connected.</strong><p>You can write a question, but it cannot be sent until the service is available.</p></div>}
      <RecentReports />
    </div>
  </main>;
}
