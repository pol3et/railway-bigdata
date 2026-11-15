// Synthetic UI conformance data, not collected railway facts or evaluation gold.
export const hints = { min_cols: 4, min_rows: 3, pref_cols: 6, pref_rows: 4,
  compact_preset: null, compact_below_cols: null };

export function widget(widgetId = 'w1', version = 1, state = 'ready') {
  return { widgetId, version, slotId: 'slot-1', state,
    spec: { schema_version: 2, title: 'Synthetic comparison', description: '',
      sources: [], params: {}, steps: [], controls: [],
      view: { preset: 'line', slots: {}, ir: { ir_version: 1, layers: [] } } },
    renderTables: { main: { columns: [], rows: [] } }, cells: [], layoutHints: hints,
    placement: { mode: 'append' }, diagnostics: [] };
}

export function answer() {
  return { status: 'completed', reason: null, answerType: 'comparison',
    claims: [{ id: 'c1', relation: 'derived', text: 'The change is {v1}.',
      resolvedText: 'The change is 3.000000000001.', evidenceIds: ['ev1'],
      valueRefs: [{ id: 'v1', value: '3.000000000001', unit: 'EUR',
        display: '3.000000000001', evidenceIds: ['ev1'] }], quoteRefs: [],
      corroboratedBy: [], independence: null }],
    verdicts: [
      { aspect: 'schedule', label: 'not_met', basis: 'originals', provisional: false, note: '' },
      { aspect: 'cost', label: 'met', basis: 'excerpts', provisional: true, note: '' },
      { aspect: 'scope', label: 'insufficient_evidence', basis: 'originals', note: '' }],
    coverage: [], widgetRefs: [{ widgetId: 'w1', version: 1 }],
    limitations: ['Synthetic conformance example.'], nextActions: [], quoteRefs: [],
    provisionalLabel: null, blockedByLinks: [], fetchCandidates: [] };
}

export const question = { questionId: 'choice-1', text: 'Which population should be compared?',
  options: [{ id: 'short', label: 'Use the common period', detail: 'Same annual table.' },
    { id: 'fetch', label: 'Use a second publisher', detail: 'A different definition.' }],
  allowFreeText: false, targetWidgetId: 'w1' };

export function part(type: string, data: unknown, id = type, seq = 1) {
  return { type: `data-${type}`, data, id, seq };
}

export const examples = [
  { name: 'audit', parts: [part('widget', widget(), 'w:w1:1'), part('answer', answer(), 'a:audit')], tiles: 1 },
  { name: 'statistics', parts: [part('progress', { operationId: 'op1', slotId: 'slot-1',
    stage: 'query', status: 'running', label: 'Reading the annual table', elapsedMs: 1200 }, 'op:op1'),
    part('widget', { ...widget(), cells: [{ value: null, missingReason: 'not_observed' }] }, 'w:w1:1'),
    part('question', question, 'q:choice-1')], tiles: 1 },
  { name: 'widget-followup', parts: [1, 2, 3, 4].map(version =>
    part('widget', widget('w1', version), `w:w1:${version}`, version)), tiles: 1 },
  { name: 'document-question', parts: [part('source', { sourceId: 's1', evidenceId: 'ev1',
    kind: 'passage', title: 'Synthetic document', publisher: 'Public body', editionRef: 'edition1',
    knownFrom: '2026-01-01T00:00:00Z', locator: {}, retention: 'original_bytes',
    strength: 'text_layer_verified', publisherUrl: 'https://example.org/document' }, 'ev:ev1'),
    part('answer', answer(), 'a:document')], tiles: 0 },
];
