'use client';
import React, { useEffect, useRef, useState } from 'react';
import GridLayout, { useContainerWidth, verticalCompactor, type ResizeHandleAxis } from 'react-grid-layout';
import { useStore } from 'zustand';
import { Tile } from './Tile';
import type { BoardStore } from './store';
import type { RendererHost } from './types';

// Resize grips read as edges you can pull, not as navigation chevrons.
const resizeLabels: Partial<Record<ResizeHandleAxis, string>> = { e: 'Resize tile width', s: 'Resize tile height', se: 'Resize tile' };
const resizeHandle = (axis: ResizeHandleAxis, ref: React.Ref<HTMLElement>) =>
  <span ref={ref as React.Ref<HTMLSpanElement>} className={`tile-resize tile-resize-${axis}`} data-axis={axis}
    title={resizeLabels[axis]} aria-hidden="true"><i /></span>;

export function Board({ store, rendererHost, readOnly }: { readOnly?: boolean; store: BoardStore; rendererHost?: RendererHost }) {
  const state = useStore(store);
  const controlRows = rendererHost?.controls ? 2 : 0;
  const [gridRevision, setGridRevision] = useState(0);
  // The tile being resized keeps a settle class until shortly after release, so the snap to
  // the grid animates once (width/height never animate during the live resize itself).
  const [settling, setSettling] = useState<string | null>(null);
  const settleTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(settleTimer.current), []);
  const { width, containerRef, mounted } = useContainerWidth({ initialWidth: 1280 });
  const children = state.layout.map(item => <div
    key={item.item_id} id={`widget-${item.item_id}`} data-widget-id={item.item_id}
    className={settling === item.item_id ? 'tile-settling' : undefined}>
    {state.widgets[item.item_id] ? <Tile entry={state.widgets[item.item_id]} rendererHost={rendererHost}
      onSelect={widget => state.select({ widgetId: widget.widgetId, version: widget.version })} onDisplay={state.setDisplayed} /> : <article role="status">Saved result {item.item_id} · v{item.widget_version} unavailable</article>}
  </div>);
  return <section className="board-region" aria-label="Report board" ref={containerRef}>
    {Object.entries(state.slots).map(([id, slot]) => <div className="slot" role="status" key={id}>
      <strong>{slot.status === 'waiting' ? 'Waiting for your choice' : slot.label}</strong>
      <span>{(slot.elapsedMs / 1000).toFixed(1)} s</span>
      {slot.completed != null && slot.total != null && <span>{slot.completed} of {slot.total}</span>}
    </div>)}
    {mounted && width >= 700 ? <GridLayout key={gridRevision} width={width} compactor={verticalCompactor}
      gridConfig={{ cols: 12, rowHeight: 72, margin: [12, 12], containerPadding: [12, 12] }}
      dragConfig={{ handle: '.tile-header', cancel: 'button', enabled: !readOnly }}
      resizeConfig={{ enabled: !readOnly, handles: ['e', 's', 'se'], handleComponent: resizeHandle }}
      layout={state.layout.map(item => ({ i: item.item_id,
        x: item.col, y: item.row, w: item.width, h: Math.max(item.height, (state.widgets[item.item_id]?.current.layoutHints.minRows ?? 1) + controlRows),
        minW: state.widgets[item.item_id]?.current.layoutHints.minCols ?? 1,
        minH: (state.widgets[item.item_id]?.current.layoutHints.minRows ?? 1) + controlRows }))}
      onDragStop={(layout, _old, _new, _placeholder, event) => {
        const bounds = containerRef.current?.getBoundingClientRect();
        const pointer = event as MouseEvent;
        if (bounds && (pointer.clientX < bounds.left || pointer.clientX > bounds.right
          || pointer.clientY < bounds.top || pointer.clientY > bounds.bottom)) {
          setGridRevision(value => value + 1);
          return;
        }
        state.changeLayout(layout.map(item => ({ item_id: item.i,
          widget_version: state.displayed[item.i] ?? state.layout.find(i=>i.item_id===item.i)!.widget_version, col: item.x, row: item.y,
          width: item.w, height: item.h, breakpoint: 'desktop' })));
      }}
      onResizeStart={(_layout, item) => { clearTimeout(settleTimer.current); if (item) setSettling(item.i); }}
      onResizeStop={layout => { settleTimer.current = setTimeout(() => setSettling(null), 320); state.changeLayout(layout.map(item => ({ item_id: item.i,
        widget_version: state.displayed[item.i] ?? state.layout.find(i=>i.item_id===item.i)!.widget_version, col: item.x, row: item.y,
        width: item.w, height: item.h, breakpoint: 'desktop' }))); }}>
      {children}
    </GridLayout> : <div className="board-static">{children}</div>}
    {!children.length && !Object.keys(state.slots).length && <div className="board-empty">
      <span aria-hidden="true">▦</span><h2>Your report starts here</h2><p>Ask a question to add a result to the board.</p>
    </div>}
    <div className="sr-only" aria-live="polite">{children.length} results on the board</div>
  </section>;
}
