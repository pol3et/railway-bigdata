'use client';
import React, { useEffect, useRef, useState } from 'react';
import type { RendererHost, WidgetEntry, WidgetPart } from './types';
import { presetLabel } from '../widgets/format';

export function Tile({ entry, rendererHost, onSelect, onDisplay }: { entry: WidgetEntry; rendererHost?: RendererHost;
  onSelect?: (widget: WidgetPart) => void; onDisplay?: (id: string, version?: number) => void }) {
  const widget = entry.current;
  const [showPrevious, setShowPrevious] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const body = bodyRef.current;
    if (!body) return;
    let frame = 0;
    const measure = () => {
      frame = 0;
      const width = Math.round(body.clientWidth), height = Math.round(body.clientHeight);
      setSize(current => current.width === width && current.height === height ? current : { width, height });
    };
    // Coalesce observer bursts during a drag or resize to one React update per frame.
    const queue = () => { if (!frame) frame = requestAnimationFrame(measure); };
    measure();
    const observer = new ResizeObserver(queue);
    observer.observe(body);
    return () => { observer.disconnect(); if (frame) cancelAnimationFrame(frame); };
  }, []);
  const preset = widget.spec?.view.preset ?? 'unknown';
  const updating = widget.state === 'previous_version' || (widget.state === 'loading' && !!entry.lastGood);
  const shown = (showPrevious || updating) && entry.lastGood ? entry.lastGood : widget;
  const visible = shown.state === 'ready' || (shown !== widget && !!shown.spec);
  useEffect(() => { onDisplay?.(widget.widgetId,visible?shown.version:undefined); return ()=>onDisplay?.(widget.widgetId,undefined); },[onDisplay,widget.widgetId,shown.version,visible]);
  const cells = shown.cells ?? [];
  const missing = cells.filter(c => c.value === null && c.missing_reason !== 'not_applicable').length;
  const partial = cells.some(c => c.cell_flags.includes('partial'));
  const supported = shown.spec && rendererHost?.supports(shown.spec.view.preset, shown.spec.view.ir.ir_version);
  const render = () => supported ? rendererHost!.render(shown, size)
    : <div className="empty-view" role="status">This view needs a newer app</div>;
  return <article className={`tile tile-${updating ? 'updating' : widget.state}`} data-tile-state={widget.state}>
    <header className="tile-header">
      <span className="tile-drag" aria-label="Drag tile">⠿</span>
      <button className="tile-title" onClick={() => onSelect?.(shown)}>{widget.spec?.title ?? 'Result'}</button>
      <span className="tile-meta"><span className="tile-subtitle" data-preset={preset}>{presetLabel(preset)}</span>
        <span className="version" data-version={shown.version} title={`Version ${shown.version} of this result`}>Version {shown.version}</span></span>
    </header>
    {(!!missing || partial) && <div className="tile-badges">
      {!!missing && <span className="badge" title={`${missing} value${missing === 1 ? '' : 's'} missing in this view`}>▧ gap {missing}</span>}
      {partial && <span className="badge" title="Some values cover only part of the group">◐ Partial coverage</span>}
    </div>}
    <div className="tile-body" ref={bodyRef}>
      {updating ? <><div role="status" className="update-label">Previous version · Updating</div><div className="previous-render">{render()}</div></>
        : widget.state === 'loading' ? <div className={`skeleton skeleton-${preset}`} role="status" aria-label="Loading view">
          {rendererHost?.skeleton?.(widget) ?? <><span /><span /><span /></>}</div>
        : widget.state === 'empty' ? <div className="status-note tile-state" data-tone="neutral" role="status"><span className="status-icon" aria-hidden="true">○</span>
          <strong>No observations match this view.</strong>
          {widget.diagnostics?.map((d, i) => <p key={i}>{d.message}</p>)}</div>
        : widget.state === 'error' ? <div className="status-note tile-state" data-tone="critical" role="alert"><span className="status-icon" aria-hidden="true">!</span>
          <strong>This view could not be read.</strong>
          {widget.diagnostics?.map((d, i) => <p key={i}>{d.message}</p>)}
          {entry.lastGood && <div className="status-actions"><button onClick={() => setShowPrevious(!showPrevious)}>Last good: v{entry.lastGood.version} · {showPrevious ? 'Hide' : 'Show'}</button></div>}
          {entry.lastGood && showPrevious && <div className="previous-render">{render()}</div>}</div>
        : render()}
    </div>
    {rendererHost?.controls && <div className="tile-controls">{rendererHost.controls(widget)}</div>}
    {/* Plain status text, not a control: how many stored queries this tile was built from. */}
    <footer className="tile-footer">Built from {widget.spec?.sources.length ?? 0} stored quer{widget.spec?.sources.length === 1 ? 'y' : 'ies'}</footer>
  </article>;
}
