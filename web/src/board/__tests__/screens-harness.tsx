// Synthetic browser harness that renders every workspace screen and state for design review.
// Fixture data only (board test fixtures and a synthetic line packet); never live or course data.
import React from 'react';
import { createRoot } from 'react-dom/client';
import { createBoardStore } from '../store';
import { Workspace } from '../Workspace';
import { AppShellFrame } from '../../shell/AppShellFrame';
import { WorkspaceProvider, type WorkspaceServices } from '../WorkspaceProvider';
import { Start } from '../../conversation/Start';
import { EvidencePanel as Inspector } from '../../evidence/EvidencePanel';
import { createRendererHost } from '../../widgets/host';
import type { AnswerPart, RendererHost, ShellPart, WidgetPart } from '../types';
import type { CellView, FeedbackEvent, WidgetInteractionInteraction } from '../../generated/contracts';import keyPacket from '../../../../tests/fixtures/VW/key_number.json';

type Fixtures = { widget: WidgetPart; answer: AnswerPart; question: Extract<ShellPart, { type: 'data-question' }>['data'];
  progress: Extract<ShellPart, { type: 'data-progress' }>['data']; run: Extract<ShellPart, { type: 'data-run' }>['data'];
  source: Extract<ShellPart, { type: 'data-source' }>['data']; cell: CellView;
  packet: { view: NonNullable<WidgetPart['spec']>['view']; render_tables: WidgetPart['renderTables']; cells: WidgetPart['cells'] } };
declare global { interface Window { screen_: (name: string, fixtures: Fixtures) => void } }

const examples = ['How has rail freight in Austria changed since 2004?', 'Compare passenger-km in Hungary and Austria',
  'Which countries report rail freight for 2024?', 'What can I research?'];
const target = { run_id: '00000000-0000-4000-8000-000000000001', evidence_id: '00000000-0000-4000-8000-000000000002',
  edition_id: '00000000-0000-4000-8000-000000000003', reading_id: '00000000-0000-4000-8000-000000000004',
  fetch_id: '00000000-0000-4000-8000-000000000005', artifact_sha: 'a'.repeat(64) };
const realFetch = window.fetch.bind(window);
window.fetch = async (input, init) => {
  const url = String(input instanceof Request ? input.url : input);
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
  if (url.includes('/api/capabilities')) return json({ examples });
  if (url.startsWith('/api/reports?')) return json({ schema_version: 1, items: [], next_cursor: null });
  if (url.includes('/api/editions/')) return json({ schema_version: 1, target, unavailable: null, window: {
    header: ['geo', 'TIME_PERIOD', 'OBS_VALUE', 'OBS_FLAG'], rows: [['AT', '2023', '92,400', ''], ['AT', '2024', '94,400', 'p'], ['AT', '2025', '96,162', 'p']],
    focus: { r: 2, c: 2 }, source_hash: target.artifact_sha, flags_legend: { p: 'Provisional' } } });
  return realFetch(input, init);
};

let n = 0;
const part = <T extends ShellPart['type']>(type: T, data: Extract<ShellPart, { type: T }>['data'], id = `${type}:${++n}`) =>
  ({ type, data, id, seq: ++n }) as unknown as ShellPart;

function lineWidget(f: Fixtures, id: string, title: string, state: WidgetPart['state'] = 'ready', version = 3): WidgetPart {
  return { ...f.widget, widgetId: id, version, slotId: `slot-${id}`, state,
    spec: { ...f.widget.spec!, title, version, view: f.packet.view },
    renderTables: state === 'ready' ? f.packet.render_tables : { ...f.widget.renderTables },
    cells: state === 'ready' ? f.packet.cells : [],
    diagnostics: state === 'error' ? [{ code: 'SOURCE_FAILED', message: 'The publisher table could not be read.' }] as WidgetPart['diagnostics'] : [] };
}
// A single-number tile shaped like the lead's example: a place code, a quarter code and a unit code.
function keyWidget(f: Fixtures, id: string): WidgetPart {
  const packet = keyPacket as unknown as Fixtures['packet'];
  const row = packet.render_tables.main[0];
  return { ...f.widget, widgetId: id, version: 1, slotId: `slot-${id}`, state: 'ready',
    spec: { ...f.widget.spec!, title: 'Rail passenger-kilometres: AT (2009-Q4)', version: 1, view: packet.view },
    renderTables: { ...packet.render_tables, annotations: [], main: [{ ...row, values: { ...row.values, _vw_series: 'AT', _vw_subject: 'AT', _vw_x: '2009-Q4',
      _vw_label: 'AT · 2009-Q4', _vw_display: '2686', _vw_y: '2686' } }] },
    cells: [{ ...packet.cells[0], value: '2686', display: '2686', unit_label: 'MIO_PKM' }], diagnostics: [] };
}
const interaction = async (w: WidgetPart) => ({ widget_id: w.widgetId, version: w.version, head_version: w.version, render_hash: 'h',
  allowed_presets: ['key_number', 'line', 'bar', 'table'], base_periods: [],
  undo: { turn: { eligible: false, code: null, dependencies: [] }, call: { eligible: true, code: null, dependencies: [] } } }) as unknown as WidgetInteractionInteraction;
const host = (): RendererHost => {
  const base = createRendererHost({ onSelect() {}, onOpenMark() {}, onUndo: async () => {}, interaction: interaction as never,
    // The edit fails the way the lead saw it, to show how a control error reads.
    onEdit: async () => { throw new Error('Input does not match the frozen contract.'); },
    allowedPresets: () => ['line', 'bar', 'table'] });
  return { ...base, render: (w, size) => base.render(w, { width: Math.max(180, size.width - 24), height: Math.max(140, Math.min(220, size.height - 170)) }) };
};
const feedback = async (request: { polarity: FeedbackEvent['polarity'] }) => ({ ...request, id: 'f1', created_at: '2026-11-17T00:00:00Z' }) as unknown as FeedbackEvent;

function report(f: Fixtures, kind: string) {
  const store = createBoardStore({ reportId: `screens-${kind}` });
  const run = 'run-1';
  const s = store.getState();
  const bindings = { value: () => ({ ...f.cell, display: '3,232', unit_label: 'thousand tonnes' }), quote: () => undefined };
  if (kind === 'report' || kind === 'evidence') {
    s.applyUserMessage({ id: 'm1', text: 'How has rail freight in Austria changed since 2004?', runId: run });
    s.applyPart(part('data-progress', { ...f.progress, status: 'done', label: 'Read the annual freight table', slotId: null }), run);
    s.applyWidget(lineWidget(f, 'w1', 'Rail freight tonnes: AT (2004–2025)'));
    s.applyPart(part('data-source', f.source), run);
    s.applyPart(part('data-answer', { ...f.answer, verdicts: [], claims: [{ ...f.answer.claims[0], text: 'Rail freight changed by {v1} over the loaded period.' }],
      limitations: ['Values for 2024 and 2025 are provisional.'] }), run);
    s.applyPart(part('data-coverage', { gaps: [{ subject: 'Austria 2026', needed: 'Not yet published by the source' }] } as never), run);
    s.applyPart(part('data-run', { ...f.run, status: 'completed' }), run);
    s.applyWidget(lineWidget(f, 'w2', 'Rail passenger-km: AT (2004–2025)'));
    s.applyWidget(keyWidget(f, 'w5'));
    s.applyWidget(lineWidget(f, 'w3', 'Rail freight tonnes: HU', 'loading'));
    s.applyWidget(lineWidget(f, 'w4', 'Rail freight tonnes: SK', 'error'));
  }
  if (kind === 'audit') {
    s.applyUserMessage({ id: 'm1', text: 'Did the programme meet its schedule and cost promises?', runId: run });
    s.applyPart(part('data-answer', { ...f.answer, limitations: ['Synthetic audit example: verdicts are illustrative.'] }), run);
    s.applyPart(part('data-question', f.question), run);
  }
  if (kind === 'refusal') {
    s.applyUserMessage({ id: 'm1', text: 'Predict freight volumes for 2030', runId: run });
    s.applyPart(part('data-answer', { ...f.answer, status: 'refused', answerType: 'coverage', claims: [], verdicts: [], widgetRefs: [],
      coverage: [{ scope: 'Forecasts', state: 'refused', detail: 'The workspace reports published observations only; it does not forecast.' },
        { scope: 'Rail freight, Austria', state: 'covered', detail: 'Annual values 2004–2025 are loaded.' }] as never,
      limitations: ['Ask about a published period instead, for example 2004–2025.'] }), run);
    s.applyPart(part('data-error', { message: 'The second publisher could not be reached.', traceRef: 'trace-7f3a' } as never), run);
    s.applyPart(part('data-run', { ...f.run, status: 'partial' }), run);
  }
  if (kind === 'streaming') {
    s.applyUserMessage({ id: 'm1', text: 'Compare passenger-km in Hungary and Austria', runId: run });
    s.applyPart(part('data-progress', { ...f.progress, status: 'running', label: 'Reading the passenger table', slotId: 'slot-a', elapsedMs: 3400 }), run);
  }
  const services: Partial<WorkspaceServices> = {};
  return <Workspace store={store} rendererHost={host()} title={kind === 'empty' ? 'New report' : 'Rail freight in Austria'}
    answerBindings={bindings} onFeedback={feedback as never} onSend={async () => {}} onEvidence={() => {}} onRetry={async () => {}}
    onStop={async () => {}} onAnswer={async () => {}} {...services} />;
}

window.screen_ = (name, f) => {
  const root = createRoot(document.getElementById('root')!);
  const render = (children: React.ReactNode) => root.render(<AppShellFrame pathname={name.startsWith('start') ? '/' : '/r/fixture'} navigate={() => {}}>{children}</AppShellFrame>);
  if (name === 'start') {
    const services = { startReport: () => new Promise<string>(() => {}) } as unknown as WorkspaceServices;
    render(<WorkspaceProvider value={services}><Start /></WorkspaceProvider>);
    return;
  }
  if (name === 'start-offline') { render(<WorkspaceProvider value={null}><Start /></WorkspaceProvider>); return; }
  if (name === 'evidence') {
    render(<>{report(f, 'evidence')}<Inspector onClose={() => {}} data={{ calculation: { formula: 'b - a', arguments: { from_period: '2004', to_period: '2025' } },
      captures: [{ publisher: 'Statistical office', title: 'Rail freight transport by country, annual', artifact_available: true,
        captured_at: '2026-11-10T08:00:00Z', requested_uri: 'https://example.org/table', record_id: 'rec-1', reading_id: target.reading_id,
        fetch_id: target.fetch_id, source_target: target,
        observation: { metric: 'Rail freight', geo: 'AT', period_key: '2025', value_num: '96162', unit: 'THS_T', status: 'provisional' } }] }} /></>);
    return;
  }
  render(report(f, name));
};
