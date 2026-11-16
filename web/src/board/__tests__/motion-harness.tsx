// Synthetic browser harness for tile motion and layout measurements. No server, no live data.
// Bundle with esbuild and load into a headless browser; see docs in the lane report.
import React from 'react';
import { createRoot } from 'react-dom/client';
import { createBoardStore } from '../store';
import { Workspace } from '../Workspace';
import { createRendererHost } from '../../widgets/host';
import type { RendererHost, WidgetPart } from '../types';

type Packet = { view: NonNullable<WidgetPart['spec']>['view']; render_tables: WidgetPart['renderTables']; cells: WidgetPart['cells'] };
declare global { interface Window { boot: (data: { packet: Packet; spec: NonNullable<WidgetPart['spec']> }, count: number) => void } }

window.boot = ({ packet, spec }, count) => {
  const store = createBoardStore({ reportId: 'motion-harness' });
  const host = createRendererHost({ onSelect() {}, onOpenMark() {}, onEdit: async () => {}, onUndo: async () => {},
    allowedPresets: () => ['line', 'bar', 'table'] });
  // Same size mapping as the production composition in src/stream/services.ts.
  const rendererHost: RendererHost = { ...host, render: (widget, size) => host.render(widget,
    { width: Math.max(180, size.width - 24), height: Math.max(140, Math.min(220, size.height - 170)) }) };
  for (let i = 0; i < count; i++) {
    const widgetId = `00000000-0000-4000-8000-00000000004${i}`;
    store.getState().applyWidget({ widgetId, version: 3, slotId: `slot-${i}`, state: 'ready',
      spec: { ...spec, title: `Rail freight tonnes: AT (2004–2025) · synthetic ${i + 1}`, version: 3, view: packet.view },
      renderTables: packet.render_tables, cells: packet.cells,
      layoutHints: { minCols: 4, minRows: 3, prefCols: 6, prefRows: 4, aspect: null, compactPreset: null, compactBelowCols: null },
      placement: { mode: 'append', anchorWidgetId: null }, diagnostics: [] });
  }
  createRoot(document.getElementById('root')!).render(<Workspace store={store} rendererHost={rendererHost} title="Synthetic motion check" />);
};
