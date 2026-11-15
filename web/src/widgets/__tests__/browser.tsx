// Synthetic browser acceptance harness, bundled by the VW pytest runner. No server.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {registry} from '../registry';
import {Empty, Failure} from '../views';
import {Controls} from '../Controls';
import type {ViewIR, ViewRenderTables, CellView, Selection, SelectionMarkKey, WidgetSpecView} from '../../generated/contracts';

type Packet = {view: {preset: WidgetSpecView['preset']; ir: ViewIR}; render_tables: ViewRenderTables;
  cells: CellView[]; allowed_presets: WidgetSpecView['preset'][]};
declare global {interface Window {draw: (packet: Packet, state: string, width: number) => void;
  selected: Selection[]; opened: SelectionMarkKey[]; controlCalls: unknown[];}}
window.selected = []; window.opened = []; window.controlCalls = [];
const root = createRoot(document.getElementById('root')!);
const tokens = {};
window.draw = (packet, state, width) => {
  const module = registry[packet.view.preset];
  window.selected = []; window.opened = [];
  const title = packet.view.preset === 'source_comparison' ? 'What the sources say' : 'Rail passenger traffic';
  root.render(<main style={{width, maxWidth: '100%', margin: '20px auto', boxSizing: 'border-box'}}>
    <div className="test-context">SYNTHETIC VIEW CHECK · {state.replaceAll('_', ' ')}</div>
    <section className="test-tile"><header><h1>{title}</h1><span>{module.label}</span></header>
      <Controls widgetId="00000000-0000-4000-8000-000000000031" version={3} preset={packet.view.preset}
        allowedPresets={packet.allowed_presets} onEdit={async action => {window.controlCalls.push(action);}}/>
      <div className="vw-root" data-state={state} data-preset={module.preset}>
        {state === 'empty' ? <Empty/> : state === 'error' ? <Failure message="The saved result could not be loaded. Try again."/> :
          <module.Renderer key={packet.view.preset + state + width} ir={packet.view.ir} tables={packet.render_tables} cells={packet.cells}
            size={{width: width - 34, height: 220}} tokens={tokens} highlight={[]}
            onSelect={selection => window.selected.push(selection)} onOpenMark={mark => window.opened.push(mark)}/>}
      </div>
    </section><p className="test-footnote">Development fixtures · not live source evidence</p>
  </main>);
};
