'use client';
import React from 'react';
import type { Display, Segment } from '../../stream/types';
import type { AnswerBindings, AnswerPart } from '../../board/types';
import { groupDigits, placeLabel, unitLabel, unitTitle } from '../../widgets/format';
import { WebSearch, type WebSearchActions } from './WebSearch';
import {Interpretation, StatisticsSuggestions, type InterpretationProps} from '../Interpretation';

const verdictLabels: Record<string, string> = { met: '✓ Met', not_met: '× Not met',
  partly_met: '◐ Partly met', too_early: '◷ Too early',
  insufficient_evidence: '◐ Insufficient evidence', not_covered: '□ Not held' };
const coverageLabels: Record<string, string> = { covered: 'Sources describe this change', not_covered: 'Not in the data held',
  not_observed: 'Searched; nothing matched', source_failed: 'The source could not be read',
  not_known_at_date: 'Nothing captured before that date', pending_fetch: 'Fetch pending',
  partial: 'Partial coverage', insufficient_evidence: 'Insufficient evidence', refused: 'Operation refused' };
// Tone for each coverage state: what the data does hold reads as good news, not as a warning.
const coverageTone: Record<string, string> = { covered: 'good', partial: 'warning', pending_fetch: 'info',
  source_failed: 'critical', refused: 'warning' };
const pendingReasons: Record<string, string> = { budget_reached: 'The answer stopped at its spending limit.',
  no_progress: 'The answer stopped because it was not making progress.',
  pending_fetch: 'Part of the answer waits for a source to be fetched.', awaiting_choice: 'The answer waits for your choice below.' };

export function summaryVerdict(verdicts: AnswerPart['verdicts']) {
  if (verdicts.some(v => v.label === 'not_met')) return 'Not met';
  return verdicts.length && verdicts.every(v => v.label === 'met') ? 'Met' : 'Open';
}

function Note({ tone, icon, title, children, role }: { tone: string; icon: string; title: React.ReactNode; children?: React.ReactNode; role?: string }) {
  return <div className="status-note" data-tone={tone} role={role}><span className="status-icon" aria-hidden="true">{icon}</span>
    <strong>{title}</strong>{children}</div>;
}

function CoverageDetail({ detail }: { detail: string }) {
  const [summary, ...details] = detail.split('\n\nSearch details:\n');
  return <><p>{summary}</p>{details.length > 0 && <details><summary>Search details</summary><p>{details.join('\n\n')}</p></details>}</>;
}

function Claim({ claim, bindings, onEvidence }: { claim: AnswerPart['claims'][number]; bindings?: AnswerBindings;
  onEvidence?: (id: string) => void }) {
  // Build from validated references, never from model-resolved prose or floating point numbers.
  const template = claim.text;
  const pieces = template.split(/(\{[vq][A-Za-z0-9_-]+\})/g);
  const unsafe = pieces.some(piece => !/^\{[vq][A-Za-z0-9_-]+\}$/.test(piece) && /\p{N}/u.test(piece));
  if (unsafe) return <p className="claim-hidden" role="status">Claim unavailable: one of its numbers is not linked to a stored value, so the sentence is not shown.</p>;
  return <div className="claim-row">
    <p>{pieces.map((piece, i) => {
      const key = piece.match(/^\{([vq][A-Za-z0-9_-]+)\}$/)?.[1];
      if (!key) return <React.Fragment key={i}>{piece}</React.Fragment>;
      if (key.startsWith('v')) {
        const ref = claim.valueRefs.find(value => value.ref === key);
        const cell = ref && bindings?.value(ref);
        return cell ? <span className="value-chip" data-value-ref={key} key={i} title={cell.unit_label && unitLabel(cell.unit_label) !== cell.unit_label ? `Unit code: ${cell.unit_label}` : undefined}>
          {groupDigits(placeLabel(cell.display))}{cell.unit_label ? ` ${unitLabel(cell.unit_label)}` : ''}</span>
          : <span className="notice" key={i}>Value unavailable</span>;
      }
      return <span className="notice" key={i}>Quote unavailable: server display is required</span>;
    })}</p>
    {!!claim.evidenceIds.length && <div className="citation-row">{claim.evidenceIds.map((id, n) => onEvidence
      ? <button className="citation chip" key={id} onClick={() => onEvidence(id)} aria-label={`Open evidence ${id}`}>¶ Source{claim.evidenceIds.length > 1 ? ` ${n + 1}` : ''}</button>
      : <span className="citation chip" key={id}>¶ Source</span>)}</div>}
  </div>;
}

export function Answer({ answer, bindings, onEvidence, onWidget, renderFetch, display, onBoundValue, widgetTitle, reportId, ...reading }: WebSearchActions & { reportId?: string; answer: AnswerPart; bindings?: AnswerBindings; display?: Display; onBoundValue?: (segment: Segment) => void;
  onEvidence?: (id: string) => void; onWidget?: (id: string) => void; renderFetch?: (offerId: string, label: string) => React.ReactNode; widgetTitle?: (id: string) => string | undefined } & Partial<InterpretationProps>) {
  const explanation = answer.claims.some(c => c.id.startsWith('e2-'));
  const coverage = answer.coverage.filter(c => explanation || answer.answerType === 'coverage' || c.state !== 'covered');
  const numericDisplay = explanation ? display?.claims.filter(c => c.claim_id.startsWith('e2-value:')) ?? [] : [];
  const segmentView = (segment: Segment, i: number) => segment.kind === 'text'
    ? <React.Fragment key={i}>{placeLabel(segment.text)}</React.Fragment>
    : <button key={i} className="value-chip"
        title={segment.cell ? `Exact value: ${segment.cell.value} ${unitTitle(segment.unit_code ?? segment.cell.unit_label)}`.trim() : undefined}
        onClick={() => onBoundValue ? onBoundValue(segment) : onEvidence?.(segment.evidence_ids?.[0] ?? '')}>{segment.kind === 'quote' ? segment.text : placeLabel(segment.text)}</button>;
  const coverageNotes = !!coverage.length && <div className="coverage-list" aria-label="Coverage">{coverage.map((item, i) =>
    <Note key={i} tone={coverageTone[item.state] ?? 'neutral'} icon={item.state === 'covered' ? '✓' : 'i'}
      title={item.gap || answer.answerType === 'coverage' ? item.scope
        : answer.answerType === 'passage' && item.scope === 'Statistics' ? 'The change could not be checked'
        : coverageLabels[item.state] ?? 'Coverage limit'}><CoverageDetail detail={item.detail} />
        {item.gap && <details><summary>Missing values and reasons ({item.gap.cells.length})</summary>
          <p>{item.gap.publisher} · {item.gap.bindingId ?? 'Binding unavailable'} · {item.gap.frequency ?? 'Frequency unavailable'}</p>
          <table><thead><tr><th>Period</th><th>Field</th><th>Reason</th><th>Detail</th></tr></thead>
            <tbody>{item.gap.cells.map((cell, index) => <tr key={index}>
              <td>{cell.period}</td><td>{cell.field}</td><td>{cell.missingReason ?? item.gap!.missingReason}</td>
              <td>{cell.missingDetail}{cell.cellFlags.length ? ` (${cell.cellFlags.join(', ')})` : ''}</td>
            </tr>)}</tbody></table>
        </details>}</Note>)}</div>;
  return <article className="answer-card" aria-label="Assistant answer">
    <Interpretation {...reading} reportId={reportId ?? ''}/>
    {!!answer.verdicts.length && <div className="verdicts" aria-label="Verdicts">
      <span className="summary-chip" data-verdict={summaryVerdict(answer.verdicts)}>{summaryVerdict(answer.verdicts)}</span>
      {answer.verdicts.map(verdict => <span key={verdict.aspect} data-aspect={verdict.aspect}
        className={`verdict verdict-${verdict.label}`}>
        <strong>{verdict.aspect}</strong> {verdictLabels[verdict.label]}
        {verdict.basis === 'excerpts' && <small>excerpt-based</small>}
        {(verdict.provisionalLabel || verdict.blockedByLinks.length > 0) && <small>provisional</small>}
        {verdict.note && <small>{verdict.note}</small>}
      </span>)}
    </div>}
    {answer.limitation && <Note tone="warning" icon="i" title="Statistics could not run" role="status">
      <p>{answer.limitation.message}</p></Note>}
    {answer.status === 'refused' && !answer.limitation && <Note tone="warning" icon="⊘" title="Request refused" role="status">
      <p>{coverage.length ? 'See the available coverage below.' : 'This question is outside what the workspace can answer from the data it holds.'}</p></Note>}
    {answer.status !== 'refused' && answer.reason && pendingReasons[answer.reason] && <Note tone="info" icon="i" title="Answer not finished" role="status">
      <p>{pendingReasons[answer.reason]}</p></Note>}
    {!explanation && coverageNotes}
    {!!numericDisplay.length && <div className="claim-row"><p>{numericDisplay.flatMap(c => c.segments).map(segmentView)}</p></div>}
    {answer.claims.map(claim => {
      if (numericDisplay.some(c => c.claim_id === claim.id)) return null;
      const resolved = display?.claims.find(c => c.claim_id === claim.id);
      if (!resolved) return <Claim key={claim.id} claim={claim} bindings={bindings} onEvidence={onEvidence} />;
      return <div className="claim-row" key={claim.id}><p>{reading.interpretation?.understood?.focusClaimIds.includes(claim.id)
        ? <strong>{resolved.segments.map(segmentView)}</strong> : resolved.segments.map(segmentView)}</p></div>;
    })}
    {explanation && coverageNotes}
    {!!answer.limitations.length && <ul className="limitations" aria-label="Limitations">
      {answer.limitations.map((limit, i) => <li key={i}><span aria-hidden="true">ⓘ</span> {limit}</li>)}
    </ul>}
    {!!answer.widgetRefs.length && <div className="widget-links">{answer.widgetRefs.map(ref => {
      const title = widgetTitle?.(ref.widgetId);
      return <button key={ref.widgetId} className="chip" disabled={!onWidget} onClick={() => onWidget?.(ref.widgetId)}
        aria-label={`Show ${title ?? 'result'} on the board, version ${ref.version}`}>
        <span aria-hidden="true">↗</span> {title ?? 'Result on the board'}{ref.version > 1 ? ` · version ${ref.version}` : ''}</button>;
    })}</div>}
    {answer.nextActions.some(a => a.kind === 'fetch_source') && <div className="next-actions">{answer.nextActions.filter(a => a.kind === 'fetch_source').slice(0, 3).map(action =>
      <React.Fragment key={action.ref}>{renderFetch ? renderFetch(action.ref,action.label) : <button disabled>{action.label}</button>}</React.Fragment>)}</div>}
    {reportId && answer.nextActions.filter(a=>a.kind==='search_web').map(action=><WebSearch key={action.ref} reportId={reportId} offerId={action.ref} {...reading}/>)}
    <StatisticsSuggestions {...reading} reportId={reportId ?? ''}/>
  </article>;
}
