// Offline, synthetic shell acceptance. Not source data or an evaluation result.
import React from 'react';
import { createRoot } from 'react-dom/client';
import { Workspace } from './Workspace';
import { createBoardStore } from './store';
import type { WidgetPart } from './types';
import fixtureManifest from '../../../contracts/examples/manifest.json';
import type { WidgetSpec } from '../generated/contracts';
import { WorkingLine, type WorkingStep } from '../design/WorkingLine';

const saves: unknown[] = [];
const store = createBoardStore({ reportId: 'shell-fixture', layoutRepository: {
  load: async () => ({report_version:0,layout:[]}),
  save: async (_id, request) => { saves.push(request); return { report_version: request.base_version + 1, layout: request.layout }; },
} });
for (let i = 0; i < 4; i++) {
  const id = `tile-${i}`;
  const spec = structuredClone(fixtureManifest.examples.find(example => example.name === 'widget' && example.valid)!.instance) as WidgetSpec;
  spec.title = `Synthetic widget ${i + 1}`;
  const widget: WidgetPart = { widgetId: id, version: 1, slotId: id, state: 'ready', spec,
    renderTables: { main: [], gaps: [], annotations: [], endpoints: [], nodes: [], links: [], bands: [] }, cells: [],
    layoutHints: { minCols: 4, minRows: 3, prefCols: 12, prefRows: 5, aspect: null, compactPreset: null, compactBelowCols: null },
    placement: { mode: 'append', anchorWidgetId: null }, diagnostics: [] };
  store.getState().applyPart({ type: 'data-widget', id: `w:${id}`, seq: i + 1, data: widget }, 'fixture');
}
store.setState({ layout: store.getState().layout.map((item, i) => ({ ...item, col: 0, row: i * 5, width: 12, height: 5 })) });
for (let i = 0; i < 35; i++) store.getState().applyUserMessage({ id: `message-${i}`, runId: `turn-${i}`, text: `Synthetic conversation turn ${i + 1}. The board and this history scroll independently.` });
const root = createRoot(document.getElementById('root')!);
root.render(<Workspace store={store} title="Synthetic scroll acceptance" rendererHost={{ supports: () => true,
  render: widget => <div><p>Synthetic widget {widget.widgetId}</p><input aria-label={`Draft ${widget.widgetId}`} defaultValue="Retained view state" /></div> }} />);
const demo = document.createElement('section');
demo.style.cssText = 'display:none;padding:32px;max-width:600px;background:var(--surface);margin:32px;border:1px solid var(--hairline);border-radius:var(--radius-tile)';
document.body.appendChild(demo);
const demoRoot = createRoot(demo);
Object.assign(window, { shellFixture: { store, saves,
  working(steps: WorkingStep[]) {
    document.getElementById('root')!.style.display = 'none'; demo.style.display = 'block';
    demoRoot.render(<><h1>Working line</h1><p style={{margin:'12px 0'}}>Synthetic step events · component acceptance</p><WorkingLine steps={steps} /></>);
  },
} });
