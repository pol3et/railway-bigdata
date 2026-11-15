'use client';
import React, { useState } from 'react';
import GridLayout, { useContainerWidth, verticalCompactor } from 'react-grid-layout';
import { useStore } from 'zustand';
import { Tile } from './Tile';
import type { BoardStore } from './store';
import type { RendererHost } from './types';

export function Board({ store, rendererHost, readOnly }: { readOnly?: boolean; store: BoardStore; rendererHost?: RendererHost }) {
  const state = useStore(store);
  const [gridRevision, setGridRevision] = useState(0);
  const { width, containerRef, mounted } = useContainerWidth({ initialWidth: 1280 });
  const children = state.layout.filter(item => state.widgets[item.item_id]).map(item => <div
    key={item.item_id} id={`widget-${item.item_id}`} data-widget-id={item.item_id}>
    <Tile entry={state.widgets[item.item_id]} rendererHost={rendererHost}
      onSelect={widget => state.select({ widgetId: widget.widgetId, version: widget.version })} />
  </div>);
  return <section className="board-region" aria-label="Report board" ref={containerRef}>
    {Object.entries(state.slots).map(([id, slot]) => <div className="slot" role="status" key={id}>
      <strong>{slot.status === 'waiting' ? 'Waiting for your choice' : slot.label}</strong>
      <span>{(slot.elapsedMs / 1000).toFixed(1)} s</span>
      {slot.completed != null && slot.total != null && <span>{slot.completed} of {slot.total}</span>}
    </div>)}
    {mounted && !(readOnly && width < 700) ? <GridLayout key={gridRevision} width={width} compactor={verticalCompactor}
      gridConfig={{ cols: 12, rowHeight: 72, margin: [12, 12], containerPadding: [12, 12] }}
      dragConfig={{ handle: '.tile-header', cancel: 'button', enabled: !readOnly }}
      resizeConfig={{ enabled: !readOnly, handles: ['e', 's', 'se'] }}
      layout={state.layout.filter(i => state.widgets[i.item_id]).map(item => ({ i: item.item_id,
        x: item.col, y: item.row, w: item.width, h: readOnly ? Math.max(item.height, state.widgets[item.item_id].current.layoutHints.prefRows + 2) : item.height,
        minW: state.widgets[item.item_id].current.layoutHints.minCols,
        minH: state.widgets[item.item_id].current.layoutHints.minRows + (readOnly ? 2 : 0) }))}
      onDragStop={(layout, _old, _new, _placeholder, event) => {
        const bounds = containerRef.current?.getBoundingClientRect();
        const pointer = event as MouseEvent;
        if (bounds && (pointer.clientX < bounds.left || pointer.clientX > bounds.right
          || pointer.clientY < bounds.top || pointer.clientY > bounds.bottom)) {
          setGridRevision(value => value + 1);
          return;
        }
        state.changeLayout(layout.map(item => ({ item_id: item.i,
          widget_version: state.widgets[item.i].current.version, col: item.x, row: item.y,
          width: item.w, height: item.h, breakpoint: 'desktop' })));
      }}
      onResizeStop={layout => state.changeLayout(layout.map(item => ({ item_id: item.i,
        widget_version: state.widgets[item.i].current.version, col: item.x, row: item.y,
        width: item.w, height: item.h, breakpoint: 'desktop' })))}>
      {children}
    </GridLayout> : <div className="board-static">{children}</div>}
    {!children.length && !Object.keys(state.slots).length && <div className="board-empty">
      <span aria-hidden="true">▦</span><h2>Your report starts here</h2><p>Ask a question to add a result to the board.</p>
    </div>}
    <div className="sr-only" aria-live="polite">{children.length} results on the board</div>
  </section>;
}
