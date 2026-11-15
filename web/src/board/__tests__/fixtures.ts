// UI recordings built from C's real contracts and shared development fixtures.
// These are synthetic/specification fixtures, never live captures or evaluation gold.
import { readFileSync } from 'node:fs';
import type { CellView, DocumentRead, StreamClientSource, WidgetSpec } from '../../generated/contracts';
import type { AnswerBindings, AnswerPart, QuestionPart, ShellPart, WidgetPart } from '../types';

const manifest = JSON.parse(readFileSync(new URL('../../../../contracts/examples/manifest.json', import.meta.url), 'utf8'));
function sample<T>(name: string): T {
  const found = manifest.examples.find((example: { name: string; valid: boolean }) => example.name === name && example.valid);
  if (!found) throw new Error(`Missing canonical example ${name}`);
  return structuredClone(found.instance) as T;
}
function shared(name: string) {
  return JSON.parse(readFileSync(new URL(`../../../../tests/fixtures/contracts/examples/${name}.json`, import.meta.url), 'utf8'));
}
export const hints = { minCols: 4, minRows: 3, prefCols: 6, prefRows: 4,
  aspect: null, compactPreset: null, compactBelowCols: null };
export function cell(value: string | null = '3.000000000001'): CellView {
  return { value, display: value ?? 'Not reported', unit_label: 'EUR', status: value === null ? null : 'observed',
    cell_flags: [], missing_reason: value === null ? 'not_observed' : null, missing_detail: null,
    flags: [], uncertainty: null, value_origin: null, coverage: null, citations: [], derivation: null };
}
export const bindings: AnswerBindings = { value: ref => ref.ref === 'v1' ? cell() : undefined, quote: () => undefined };
export function widget(widgetId = 'w1', version = 1, state: WidgetPart['state'] = 'ready'): WidgetPart {
  const spec = sample<WidgetSpec>('widget');
  spec.title = 'Synthetic comparison'; spec.version = version; spec.view.preset = 'line';
  spec.layout_hints = { min_cols: 4, min_rows: 3, pref_cols: 6, pref_rows: 4,
    aspect: null, compact_preset: null, compact_below_cols: null };
  return { widgetId, version, slotId: 'slot-1', state, spec,
    renderTables: { main: [], gaps: [], annotations: [], endpoints: [], nodes: [], links: [], bands: [] },
    cells: [], layoutHints: hints, placement: { mode: 'append', anchorWidgetId: null }, diagnostics: [] };
}
export function answer(): AnswerPart {
  const verdict = { basis: 'originals' as const, provisionalLabel: null, blockedByLinks: [], promiseClaimIds: [], outcomeClaimIds: [], note: '' };
  return { status: 'completed', reason: null, answerType: 'comparison',
    claims: [{ id: 'c1', relation: 'derived', text: 'The change is {v1}.', evidenceIds: ['ev1'],
      valueRefs: [{ ref: 'v1', handle: 'result1', rowId: 'row1', column: 'amount' }], quoteRefs: [],
      corroboratedBy: [], independence: null }],
    verdicts: [{ ...verdict, aspect: 'schedule', label: 'not_met' },
      { ...verdict, aspect: 'cost', label: 'met', basis: 'excerpts', provisionalLabel: 'met', blockedByLinks: ['link1'] },
      { ...verdict, aspect: 'scope', label: 'insufficient_evidence' }],
    coverage: [], widgetRefs: [{ widgetId: 'w1', version: 1 }],
    limitations: ['Synthetic conformance example.'], nextActions: [], question: null };
}
export const question: QuestionPart = { questionId: 'choice-1', text: 'Which population should be compared?',
  options: [{ id: 'short', label: 'Use the common period', consequence: 'Same annual table.' },
    { id: 'fetch', label: 'Use a second publisher', consequence: 'A different definition.' }],
  allowFreeText: false, targetWidgetId: 'w1' };

type PartName = ShellPart['type'] extends `data-${infer T}` ? T : never;
type NamedPart<K extends PartName> = Extract<ShellPart, { type: `data-${K}` }>;
export function part<K extends PartName>(type: K,
  data: NamedPart<K>['data'], id = type as string, seq = 1): NamedPart<K> {
  return { type: `data-${type}`, data, id, seq } as NamedPart<K>;
}
export const progress = { operationId: 'op1', toolCallId: null, slotId: 'slot-1', stage: 'query',
  status: 'running' as const, label: 'Reading the annual table', elapsedMs: 1200,
  completed: null, total: null, placement: null };
export const run = { status: 'completed' as const, widgetIds: [], finishReason: '',
  latencyMs: 1, firstWidgetMs: null, spendMicros: null, budget: 'reserved' as const };

const annual = shared('statistics').cases.find((c: { id: string }) => c.id === 'annual_requested_grid');
const statsWidget = widget();
statsWidget.renderTables.main = annual.input.records.map((record: { geo: string; period: string; value: string | null }) =>
  ({ row_id: `${record.geo}:${record.period}`, values: { geo: record.geo, period: record.period, value: record.value }, cells: {}, evidence_ids: [] }));
statsWidget.cells = annual.input.records.map((record: { value: string | null }) => cell(record.value));
const audit = shared('audit').cases[0];
const auditAnswer = answer();
auditAnswer.limitations.push(...shared('audit').notes);
const documentCase = shared('document-question').cases.find((c: { id: string }) => c.id === 'stored_quote');
const read = sample<DocumentRead>('document_read');
export const source: StreamClientSource = { sourceId: 's1', evidenceId: 'ev1', kind: 'passage',
  title: 'Synthetic document', publisher: 'Public body', editionRef: 'edition1',
  knownFrom: '2026-01-01T00:00:00Z', locator: read.locator, retention: 'original_bytes',
  display: 'full', strength: 'text_layer_verified', publisherUrl: 'https://example.org/document',
  flags: [], role: 'context', verification: 'raw_verified' };
export const examples = [
  { name: 'audit', truthBasis: audit.truth_basis, parts: [part('widget', widget(), 'w:w1:1'), part('answer', auditAnswer, 'a:audit')], tiles: 1 },
  { name: 'statistics', truthBasis: annual.truth_basis, parts: [part('progress', progress, 'op:op1'),
    part('widget', statsWidget, 'w:w1:1'), part('question', question, 'q:choice-1')], tiles: 1 },
  { name: 'widget-followup', truthBasis: shared('widget-followup').cases.at(-1).truth_basis,
    parts: [1, 2, 3, 4].map(version => part('widget', widget('w1', version), `w:w1:${version}`, version)), tiles: 1 },
  { name: 'document-question', truthBasis: documentCase.truth_basis,
    parts: [part('source', source, 'ev:ev1'), part('answer', answer(), 'a:document')], tiles: 0 },
];
