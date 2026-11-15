'use client';
import React from 'react';
import type { AnswerBindings, AnswerPart } from '../../board/types';

const verdictLabels: Record<string, string> = { met: '✓ Met', not_met: '× Not met',
  partly_met: '◐ Partly met', too_early: '◷ Too early',
  insufficient_evidence: '◐ Insufficient evidence', not_covered: '□ Not held' };
const coverageLabels: Record<string, string> = { not_covered: 'Not in the data held',
  not_observed: 'Searched; nothing matched', source_failed: 'The source could not be read',
  not_known_at_date: 'Nothing captured before that date', pending_fetch: 'Fetch pending',
  partial: 'Partial coverage', insufficient_evidence: 'Insufficient evidence', refused: 'Operation refused' };

export function summaryVerdict(verdicts: AnswerPart['verdicts']) {
  if (verdicts.some(v => v.label === 'not_met')) return 'Not met';
  return verdicts.length && verdicts.every(v => v.label === 'met') ? 'Met' : 'Open';
}

function Claim({ claim, bindings, onEvidence }: { claim: AnswerPart['claims'][number]; bindings?: AnswerBindings;
  onEvidence?: (id: string) => void }) {
  // Build from validated references, never from model-resolved prose or floating point numbers.
  const template = claim.text;
  const pieces = template.split(/(\{[vq][A-Za-z0-9_-]+\})/g);
  const unsafe = pieces.some(piece => !/^\{[vq][A-Za-z0-9_-]+\}$/.test(piece) && /\p{N}/u.test(piece));
  if (unsafe) return <p role="status">Claim unavailable: a number has no value reference.</p>;
  return <div className="claim-row">
    <p>{pieces.map((piece, i) => {
      const key = piece.match(/^\{([vq][A-Za-z0-9_-]+)\}$/)?.[1];
      if (!key) return <React.Fragment key={i}>{piece}</React.Fragment>;
      if (key.startsWith('v')) {
        const ref = claim.valueRefs.find(value => value.ref === key);
        const cell = ref && bindings?.value(ref);
        return cell ? <span className="value-chip" data-value-ref={key} key={i}>
          {cell.display}{cell.unit_label ? ` ${cell.unit_label}` : ''}</span>
          : <span className="notice" key={i}>Value unavailable</span>;
      }
      const ref = claim.quoteRefs.find(quote => quote.ref === key);
      const passage = ref && bindings?.quote(ref);
      const exact = ref && passage && passage.passage_id === ref.passageId && passage.start <= ref.start && passage.end >= ref.end
        && passage.display !== 'link_only' ? passage.text.slice(ref.start - passage.start, ref.end - passage.start) : undefined;
      return exact ? <q key={i}>{exact}</q> : <span className="notice" key={i}>Quote unavailable</span>;
    })}</p>
    <div className="citation-row">{claim.evidenceIds.map(id => onEvidence
      ? <button className="citation" key={id} onClick={() => onEvidence(id)} aria-label={`Open evidence ${id}`}>¶ Source</button>
      : <span className="citation" key={id}>¶ Source</span>)}</div>
  </div>;
}

export function Answer({ answer, bindings, onEvidence, onWidget, onFetch }: { answer: AnswerPart; bindings?: AnswerBindings;
  onEvidence?: (id: string) => void; onWidget?: (id: string) => void; onFetch?: (linkId: string) => void }) {
  return <article className="answer-card" aria-label="Assistant answer">
    {!!answer.verdicts.length && <div className="verdicts" aria-label="Verdicts">
      <span className="summary-chip">{summaryVerdict(answer.verdicts)}</span>
      {answer.verdicts.map(verdict => <span key={verdict.aspect} data-aspect={verdict.aspect}
        className={`verdict verdict-${verdict.label}`}>
        <strong>{verdict.aspect}</strong> {verdictLabels[verdict.label]}
        {verdict.basis === 'excerpts' && <small>excerpt-based</small>}
        {(verdict.provisionalLabel || verdict.blockedByLinks.length > 0) && <small>provisional</small>}
        {verdict.note && <small>{verdict.note}</small>}
      </span>)}
    </div>}
    {answer.status === 'refused' && <div className="notice" role="status">⊘ That operation is not available here.</div>}
    {answer.coverage.filter(c => c.state !== 'covered').map((coverage, i) => <div className="coverage-card" key={i}>
      <strong>ⓘ {coverageLabels[coverage.state] ?? 'Coverage limit'}</strong><p>{coverage.detail}</p>
    </div>)}
    {answer.claims.map(claim => <Claim key={claim.id} claim={claim} bindings={bindings} onEvidence={onEvidence} />)}
    {!!answer.limitations.length && <ul className="limitations" aria-label="Limitations">
      {answer.limitations.map((limit, i) => <li key={i}>ⓘ {limit}</li>)}
    </ul>}
    <div className="widget-links">{answer.widgetRefs.map(ref => <button key={ref.widgetId}
      disabled={!onWidget} onClick={() => onWidget?.(ref.widgetId)}>↗ {ref.widgetId} · v{ref.version}</button>)}</div>
    <div className="next-actions">{answer.nextActions.filter(a => a.kind === 'fetch_source').slice(0, 3).map(action =>
      <button key={action.ref} disabled={!onFetch} onClick={() => onFetch?.(action.ref)}>{action.label}</button>)}</div>
  </article>;
}
