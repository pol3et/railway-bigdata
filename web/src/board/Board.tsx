'use client';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import GridLayout, { useContainerWidth, verticalCompactor, noCompactor, type Layout, type ResizeHandleAxis } from 'react-grid-layout';
import { useStore } from 'zustand';
import { Tile } from './Tile';
import type { BoardStore } from './store';
import type { RendererHost } from './types';
import { UndoNotice } from '../widgets/UndoNotice';

// Resize grips read as edges you can pull, not as navigation chevrons.
const resizeLabels: Partial<Record<ResizeHandleAxis, string>> = { e: 'Resize tile width', s: 'Resize tile height', se: 'Resize tile' };
const resizeHandle = (axis: ResizeHandleAxis, ref: React.Ref<HTMLElement>) =>
  <span ref={ref as React.Ref<HTMLSpanElement>} className={`tile-resize tile-resize-${axis}`} data-axis={axis}
    title={resizeLabels[axis]} aria-hidden="true"><i /></span>;

export function Board({ store, rendererHost, readOnly }: { readOnly?: boolean; store: BoardStore; rendererHost?: RendererHost }) {
  const state = useStore(store);
  const locked=readOnly||state.historyBusy||state.historyLoading||state.historyPreview!==null||Object.values(state.activeRuns).some(Boolean);
  const controlRows = rendererHost?.controls ? 2 : 0;
  const [dragging, setDragging] = useState<string | null>(null);
  const [preview, setPreview] = useState<Layout | null>(null);
  const beforeDrag = useRef<Layout>([]);
  const endDrop = useRef<HTMLDivElement>(null);
  const restoreFrame = useRef(0);
  const resizeFrame = useRef(0);
  const resizePointer = useRef<{ x: number; y: number } | null>(null);
  // The tile being resized keeps a settle class until shortly after release, so the snap to
  // the grid animates once (width/height never animate during the live resize itself).
  const [settling, setSettling] = useState<string | null>(null);
  const settleTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => {
    clearTimeout(settleTimer.current);
    if (restoreFrame.current) cancelAnimationFrame(restoreFrame.current);
    if (resizeFrame.current) cancelAnimationFrame(resizeFrame.current);
  }, []);
  const { width, containerRef, mounted } = useContainerWidth({ initialWidth: 1280 });
  const narrow = width < 700;
  const gridLayout = useMemo(() => {
    let row = 0;
    const items = [...state.layout].sort((a, b) => a.row - b.row || a.col - b.col);
    return items.map(item => {
      const h = Math.max(item.height, (state.widgets[item.item_id]?.current.layoutHints.minRows ?? 1) + controlRows);
      const result = { i: item.item_id, x: narrow ? 0 : item.col, y: narrow ? row : item.row,
        w: narrow ? 12 : item.width, h,
        minW: narrow ? 12 : state.widgets[item.item_id]?.current.layoutHints.minCols ?? 1,
        minH: (state.widgets[item.item_id]?.current.layoutHints.minRows ?? 1) + controlRows };
      row += h;
      return result;
    });
  }, [state.layout, state.widgets, controlRows, narrow]);
  useEffect(() => { setPreview(null); }, [gridLayout]);
  const save = (layout: Layout, keepDesktopColumns = narrow) => state.changeLayout(layout.map(item => {
    const saved = state.layout.find(i => i.item_id === item.i)!;
    return { item_id: item.i, widget_version: state.displayed[item.i] ?? saved.widget_version,
      col: keepDesktopColumns ? saved.col : item.x, row: item.y, width: keepDesktopColumns ? saved.width : item.w,
      height: item.h, breakpoint: saved.breakpoint };
  }),true);
  const stopResizeScroll = () => {
    resizePointer.current = null;
    cancelAnimationFrame(resizeFrame.current); resizeFrame.current = 0;
  };
  // RGL 2.3 already scrolls during dragging. Resize has no controller of its own.
  const resizeScroll = () => {
    const region = containerRef.current, pointer = resizePointer.current;
    if (!region || !pointer) return;
    const bounds = region.getBoundingClientRect();
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (pointer.x >= bounds.left && pointer.x <= bounds.right) {
      const distance = pointer.y < bounds.top + 48 ? pointer.y - bounds.top - 48
        : pointer.y > bounds.bottom - 48 ? pointer.y - bounds.bottom + 48 : 0;
      // Direct manipulation, with smaller increments when motion is reduced; no smooth scroll.
      region.scrollTop += Math.sign(distance) * Math.min(reduced ? 6 : 12, Math.abs(distance) / 4);
    }
    resizeFrame.current = requestAnimationFrame(resizeScroll);
  };
  const pointerFrom = (event: Event) => {
    const touch = 'changedTouches' in event ? (event as TouchEvent).changedTouches[0] : null;
    const pointer = touch ?? event as MouseEvent;
    return { x: pointer.clientX, y: pointer.clientY };
  };
  const children = state.layout.map(item => <div
    key={item.item_id} id={`widget-${item.item_id}`} data-widget-id={item.item_id}
    data-history-static={state.historyQuietWidgets.includes(item.item_id)||undefined}
    data-motion={state.removingItem===item.item_id?'tile-exit':state.historyMotion?.changed.includes(item.item_id)?state.historyMotion.name:undefined}
    className={settling === item.item_id ? 'tile-settling' : undefined}>
    {state.widgets[item.item_id] ? <Tile store={store} entry={state.widgets[item.item_id]} rendererHost={rendererHost}
      readOnly={locked} onRemove={()=>void state.removeItem(item.item_id,window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)}
      historyItems={<UndoNotice history={{canUndo:!locked&&state.history?.undo_to!=null,onBack:()=>state.restore('undo')}}/>}
      menuItems={<button type="button" data-tile-action disabled={locked||!state.history} onClick={()=>void state.removeItem(item.item_id,window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)}>Remove from report</button>}
      onSelect={widget => state.select({ widgetId: widget.widgetId, version: widget.version })} onDisplay={state.setDisplayed} /> : <article role="status">Saved result {item.item_id} · v{item.widget_version} unavailable</article>}
    {state.historyMotion?.changed.includes(item.item_id)&&state.historyMotion.before[item.item_id]&&<div className="history-previous" aria-hidden="true" inert>
      <Tile entry={state.historyMotion.before[item.item_id]} rendererHost={rendererHost?{supports:rendererHost.supports,render:rendererHost.render}:undefined} readOnly/>
    </div>}
  </div>);
  return <section className="board-region" aria-label="Report board" ref={containerRef} data-history-preview={state.historyPreview!==null||undefined}>
    {Object.entries(state.slots).map(([id, slot]) => <div className="slot" role="status" key={id}>
      <strong>{slot.status === 'waiting' ? 'Waiting for your choice' : slot.label}</strong>
      <span>{(slot.elapsedMs / 1000).toFixed(1)} s</span>
      {slot.completed != null && slot.total != null && <span>{slot.completed} of {slot.total}</span>}
    </div>)}
    <div className="board-canvas" style={dragging ? { minHeight: Math.max(0, ...beforeDrag.current.map(i => i.y + i.h)) * 84 + 180 } : undefined}>
    {mounted ? <GridLayout width={width} compactor={dragging||settling?verticalCompactor:noCompactor}
      gridConfig={{ cols: 12, rowHeight: 72, margin: [12, 12], containerPadding: [12, 12] }}
      dragConfig={{ handle: '.tile-header', cancel: 'button:not(.tile-drag)', enabled: !locked }}
      resizeConfig={{ enabled: !locked, handles: narrow ? ['s'] : ['e', 's', 'se'], handleComponent: resizeHandle }}
      layout={preview ?? gridLayout}
      onDragStart={(layout, item) => {
        cancelAnimationFrame(restoreFrame.current);
        beforeDrag.current = layout.map(i => ({ ...i }));
        setDragging(item?.i ?? null);
      }}
      onDragStop={(layout, _old, moved, _placeholder, event) => {
        const bounds = containerRef.current?.getBoundingClientRect();
        const pointer = pointerFrom(event);
        const target = endDrop.current?.getBoundingClientRect();
        setDragging(null);
        if (bounds && (pointer.x < bounds.left || pointer.x > bounds.right
          || pointer.y < bounds.top || pointer.y > bounds.bottom)) {
          // RGL compares controlled layouts deeply. First acknowledge its final geometry,
          // then restore the snapshot on the next paint; keys and view state stay intact.
          setPreview(layout.map(i => ({ ...i })));
          setSettling(moved?.i ?? null);
          restoreFrame.current = requestAnimationFrame(() => {
            setPreview(beforeDrag.current.map(i => ({ ...i })));
            settleTimer.current = setTimeout(() => setSettling(null), 240);
          });
          return;
        }
        if (moved && target && pointer.y >= target.top && pointer.y <= target.bottom) {
          const source = beforeDrag.current.map(item => {
            if (!narrow) return item;
            const saved = state.layout.find(i => i.item_id === item.i)!;
            return { ...item, x: saved.col, y: saved.row, w: saved.width,
              minW: state.widgets[item.i]?.current.layoutHints.minCols ?? 1 };
          });
          const remaining = verticalCompactor.compact(source.filter(i => i.i !== moved.i), 12);
          const last = [...remaining].sort((a, b) => (b.y + b.h) - (a.y + a.h))[0];
          const original = source.find(i => i.i === moved.i)!;
          // Share the deepest tile's columns so vertical compaction cannot backfill an
          // earlier empty half-row and defeat the explicit "place last" operation.
          save([...remaining, { ...original, x: last ? Math.min(last.x, 12 - original.w) : 0,
            y: last ? last.y + last.h : 0 }], false);
        } else save(layout);
      }}
      onResizeStart={(_layout, item) => { clearTimeout(settleTimer.current); if (item) setSettling(item.i); }}
      onResize={(_layout, _old, _new, _placeholder, event) => {
        resizePointer.current = pointerFrom(event);
        if (!resizeFrame.current) resizeFrame.current = requestAnimationFrame(resizeScroll);
      }}
      onResizeStop={layout => { stopResizeScroll(); settleTimer.current = setTimeout(() => setSettling(null), 320); save(layout); }}>
      {children}
    </GridLayout> : <div className="board-static">{children}</div>}
    {state.historyMotion?.layout.filter(item=>!state.layout.some(current=>current.item_id===item.item_id)).map(item=><div
      className="history-departed" data-motion={state.historyMotion!.name} key={item.item_id} aria-hidden="true" inert
      style={{position:'absolute',top:12+item.row*84,left:`calc(${item.col/12*100}% + 12px)`,width:`calc(${item.width/12*100}% - 24px)`,height:item.height*84-12}}>
      {state.historyMotion!.before[item.item_id]&&<Tile entry={state.historyMotion!.before[item.item_id]} readOnly
        rendererHost={rendererHost?{supports:rendererHost.supports,render:rendererHost.render}:undefined}/>}
    </div>)}
    {dragging && <div className="board-end-drop" ref={endDrop}
      style={{ top: Math.max(0, ...beforeDrag.current.map(i => i.y + i.h)) * 84 + 12 }}>Drop here to place last</div>}
    </div>
    {!children.length && !Object.keys(state.slots).length && <div className="board-empty">
      <span aria-hidden="true">▦</span><h2>Your report starts here</h2><p>Ask a question to add a result to the board.</p>
    </div>}
    <div className="sr-only" aria-live="polite">{children.length} result{children.length===1?'':'s'} on the board</div>
  </section>;
}
