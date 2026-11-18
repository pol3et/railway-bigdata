'use client';
import React, { useRef, useState } from 'react';
import { mutationError } from './useReports';

export function ReportTitleEditor({ title, onSave, onClose }: {
  title: string; onSave: (title: string) => Promise<void>; onClose: () => void;
}) {
  const [draft, setDraft] = useState(title), [pending, setPending] = useState(false), [error, setError] = useState('');
  const inFlight = useRef(false);
  async function save() {
    if (inFlight.current) return;
    inFlight.current = true; setPending(true); setError('');
    try { await onSave(draft.trim()); onClose(); }
    catch (e) { setError(mutationError(e, 'The report could not be renamed. Your draft is kept; try again.')); }
    finally { inFlight.current = false; setPending(false); }
  }
  return <form className="report-title-editor" onSubmit={e => { e.preventDefault(); void save(); }}>
    <input aria-label="Rename report" value={draft} maxLength={120} autoFocus disabled={pending}
      onFocus={e => e.currentTarget.select()} onInput={e => setDraft(e.currentTarget.value)}
      onKeyDown={e => { if (e.key === 'Escape' && !pending) { e.stopPropagation(); onClose(); }
        if (e.key === 'Enter') { e.preventDefault(); void save(); } }} />
    <button type="submit" disabled={pending}>{pending ? 'Saving…' : 'Save title'}</button>
    <button type="button" disabled={pending} onClick={onClose}>Cancel</button>
    {error && <p role="alert">{error}</p>}
  </form>;
}
