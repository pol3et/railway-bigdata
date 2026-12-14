'use client';
import React, { useEffect, useState } from 'react';
import { useStore } from 'zustand';
import type { SavedWorkApproval, SavedWorkApprovalPreview, SavedWorkApprovalPreviewBefore } from '../generated/contracts';
import { displayDecimal } from '../widgets/format';
import type { BoardStore } from '../board/store';

async function call(url: string, payload?: unknown) {
  const reply = await fetch(url, payload === undefined ? {cache: 'no-store'} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
  });
  const value = await reply.json();
  if (!reply.ok || value.ok === false) throw new Error(value.message ?? value.code ?? 'Approval service unavailable. Try again.');
  return value;
}

function Preview({value, rows, scope}: {value: SavedWorkApprovalPreviewBefore; scope?: SavedWorkApprovalPreview['before_scope']; rows: SavedWorkApprovalPreview['rows']}) {
  const slots = value.view.slots, y = slots.y ?? slots.value ?? 'value';
  return <>
    <p><strong>{value.title}</strong> · {value.view.preset.replaceAll('_', ' ')}</p>
    {scope && <p>Series: {scope.series.join(', ') || 'None'} · Periods: {scope.period_from && scope.period_to ? `${scope.period_from} to ${scope.period_to}` : 'None'}</p>}
    <ul>{value.steps.filter(s => s.enabled).map(s => <li key={s.id}>
      {s.op === 'rescale' ? `Index: ${s.base_period} = ${s.scale}` : 'Add a compatible series'}
    </li>)}</ul>
    {value.annotations.map(a => <p key={a.id}>{a.text}{a.value ? `: ${a.value}` : ''}</p>)}
    <div className="approval-values"><table><caption>Preview of displayed values</caption>
      <thead><tr><th>Series</th><th>Period</th><th>Value</th></tr></thead>
      <tbody>{rows.slice(0, 5).map((r, i) => <tr key={r.row_id ?? i}>
        <td>{String(r.values.geo ?? r.values[slots.series ?? 'geo'] ?? '—')}</td>
        <td>{String(r.values.period ?? r.values[slots.x ?? 'period'] ?? '—')}</td>
        <td title={r.values[y] == null ? undefined : String(r.values[y])}>{r.values[y] == null ? 'Not reported' : displayDecimal(r.values[y] as string | number, slots.decimals)}</td>
      </tr>)}</tbody>
    </table></div>
  </>;
}

export function ApprovalCard({proposal, onDecision, busy = false}: {
  proposal: SavedWorkApproval; onDecision: (decision: 'accepted' | 'rejected') => void; busy?: boolean;
}) {
  const p = proposal, pending = p.status === 'pending';
  return <section className="approval-card" aria-label="Review proposed chart change">
    <h2>{pending ? 'Your approval is needed' : `Proposal ${p.status}`}</h2>
    <p>{p.preview.summary}. {p.preview.base_version ? `Saved version ${p.preview.base_version}` : 'The saved report'} is unchanged until you accept.</p>
    <div className="approval-preview">
      <div><h3>Before</h3><Preview value={p.preview.before} rows={p.preview.before_rows} scope={p.preview.before_scope}/></div>
      <div><h3>After acceptance</h3><Preview value={p.preview.after} rows={p.preview.rows} scope={p.preview.after_scope}/></div>
    </div>
    <p>The chart contains {p.preview.row_count} rows. Up to five values are shown here; acceptance applies the complete previewed change.</p>
    <p>Accept creates a new saved version. Reject keeps the current chart. Unanswered proposals expire at <time dateTime={p.expires_at}>{new Date(p.expires_at).toLocaleTimeString()}</time>.</p>
    {(pending || p.status === 'accepted' && !p.applied_at) && <div><button disabled={busy} onClick={() => onDecision('accepted')}>{pending ? 'Accept change' : 'Retry accepted change'}</button>{' '}
      {pending &&
      <button disabled={busy} onClick={() => onDecision('rejected')}>Reject change</button>}</div>}
    {!pending && <p role="status">{p.applied_at ? 'Accepted and applied by the local user.' : p.status === 'accepted' ? 'Accepted; application has not completed.' : 'No change was applied.'}</p>}
  </section>;
}

export function Approvals({store}: {store: BoardStore}) {
  const reportId = useStore(store, s => s.reportId), runs = useStore(store, s => s.activeRuns);
  const [items, setItems] = useState<SavedWorkApproval[]>([]), [error, setError] = useState('');
  const [busy, setBusy] = useState(false), [revision, refresh] = useState(0);
  useEffect(() => {
    let disposed = false;
    void call(`/api/reports/${encodeURIComponent(reportId)}/approvals`).then(value => {
      if (!Array.isArray(value.items)) throw new Error('Approvals could not be loaded.');
      if (!disposed) {setItems(value.items); setError('');}
    }).catch(e => {if (!disposed) setError(e.message);});
    return () => {disposed = true;};
  }, [reportId, runs, revision]);
  useEffect(() => {
    const pending = items.filter(p => p.status === 'pending');
    if (!pending.length) return;
    const delay = Math.max(1000, Math.min(...pending.map(p => Date.parse(p.expires_at))) - Date.now() + 100);
    const timer = setTimeout(() => refresh(n => n + 1), delay);
    return () => clearTimeout(timer);
  }, [items]);
  async function decide(p: SavedWorkApproval, decision: 'accepted' | 'rejected') {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const result = await call(`/api/approvals/${p.id}/decision`, {decision, preview_sha256: p.preview.sha256});
      if (result.widget) window.location.reload();
      else {store.getState().refreshApprovals(); refresh(n => n + 1);}
    } catch (e) {setError(e instanceof Error ? e.message : 'Decision could not be saved.');}
    finally {setBusy(false);}
  }
  const visible = items.filter(p => p.status === 'pending' || p.status === 'accepted' && !p.applied_at);
  return <div className="approval-list">
    {error && <p role="alert">{error} <button onClick={() => refresh(n => n + 1)}>Refresh approvals</button></p>}
    {visible.map(p => <ApprovalCard key={p.id} proposal={p} busy={busy} onDecision={d => void decide(p, d)}/>)}
  </div>;
}
