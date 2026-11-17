// Offline browser acceptance fixture. Bundled by the lane's evidence runner only.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {createBoardStore} from '../board/store';
import {Dock} from '../conversation/Dock';
import {ChartView, TableView} from '../widgets/views';
import type {ViewRendererProps} from '../generated/view-module';
import type {ViewIR} from '../generated/contracts';
import chart from '../../../tests/fixtures/VW/line.json';
import {createServices} from './services';
import {getThemeStore, type Theme} from '../design/theme-store';
import {snapshot, reportId, parts, display} from './agentic-fixtures';

const ir = structuredClone(chart.view.ir) as ViewIR;
ir.layers = ir.layers.filter(layer => layer.mark !== 'line');
ir.layers.find(layer => layer.mark === 'point')!.mark = 'bar';
ir.scales.y!.zero = true;
const tables = structuredClone(chart.render_tables) as ViewRendererProps['tables'];
tables.main[0].values._vw_highlight = 'selected';
for (const layer of ir.layers) if (layer.mark === 'bar') layer.encoding.color = {field: '_vw_highlight', type: 'nominal', unit: null, format: null,
  map: {selected: 'token:accent', other: 'token:missing'}};
for (const row of tables.main.slice(1)) row.values._vw_highlight = 'other';
const root = createRoot(document.getElementById('root')!);
const store = createBoardStore({reportId});
const opened: unknown[] = [];
let stop: (() => void) | undefined;
const services = createServices(data => opened.push(data));
const props: ViewRendererProps = {ir, tables, cells: chart.cells as ViewRendererProps['cells'], tokens: {},
  highlight: [], size: {width: 480, height: 230}, onSelect: () => {}, onOpenMark: mark => opened.push(mark)};
function draw() {
  root.render(<main className="b2-fixture">
    <header><h1>Visible readings and alternatives</h1><p>Synthetic browser fixture · no model or live data</p></header>
    <section className="b2-fixture-grid"><Dock store={store} {...services}/>
      <section className="b2-fixture-chart"><h2>Rail passenger traffic</h2><ChartView {...props}/><h2>Stored rows</h2><TableView {...props}/></section>
    </section>
  </main>);
}
Object.assign(window, {b2Fixture: {
  snapshot: snapshot(), parts: parts(), display, opened,
  async start() {
    const report = await services.loadReport(reportId);
    for (const message of report.userMessages ?? []) store.getState().applyUserMessage(message);
    for (const {part, runId} of report.parts) store.getState().applyPart(part, runId);
    stop = services.subscribe!(reportId, (part, runId) => store.getState().applyPart(part, runId), message => store.getState().applyUserMessage(message));
    draw();
  },
  redraw() {draw();},
  setTheme(theme: Theme) {getThemeStore().setTheme(theme);},
  selectFocus() {props.highlight = [{widget_id: String(tables.main[0].values._vw_widget_id), version: Number(tables.main[0].values._vw_version),
    row_id: tables.main[0].row_id, layer_id: ir.layers.find(layer => layer.mark === 'bar')!.id, column: String(tables.main[0].values._vw_column)}]; draw();},
  longLabel() {
    const part = parts().find(p => p.type === 'data-suggestions')!;
    if (part.type === 'data-suggestions' && 'kind' in part.data) part.data.items[0].label = 'Long alternative '.repeat(120);
    store.getState().applyPart({...part, seq: 99}, '00000000-0000-4000-8000-000000000073');
  },
  dispose() {stop?.(); root.unmount(); store.dispose();},
}});
