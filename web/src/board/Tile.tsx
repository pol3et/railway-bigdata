'use client';
import React, { useEffect, useId, useRef, useState } from 'react';
import type { RendererHost, TileControlSlots, WidgetEntry, WidgetPart } from './types';
import { annotationText } from '../widgets/format';
import {TileContext} from './TileContext';
import {TileMenu} from './TileMenu';
import {Provenance} from './Provenance';

export function Tile({ entry, rendererHost, onSelect, onDisplay, menuItems, historyItems, onRemove, readOnly }: { entry: WidgetEntry; rendererHost?: RendererHost;
  onSelect?: (widget: WidgetPart) => void; onDisplay?: (id: string, version?: number) => void;
  onRemove?:()=>void;readOnly?:boolean;
  /** Working actions supplied by later owners, such as P4's Remove. */
  menuItems?: React.ReactNode;historyItems?:React.ReactNode }) {
  const widget = entry.current;
  const [showPrevious, setShowPrevious] = useState(false);
  const [valuesOpen,setValuesOpen]=useState(false),[captionOpen,setCaptionOpen]=useState(false);
  const titleId=useId();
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
    const observer = typeof ResizeObserver==='undefined'?undefined:new ResizeObserver(queue);
    observer?.observe(body);
    return () => { observer?.disconnect(); if (frame) cancelAnimationFrame(frame); };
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
  const caption=(shown.renderTables.annotations??[]).filter(row=>row.values._vw_kind!=='reference_line').map(row=>annotationText(row.values)).join(' ');
  const chart=(shown.spec?.view.preset==='line'||shown.spec?.view.preset==='bar')&&supported&&visible&&shown.renderTables.main.length>0;
  const content=({view,settings,history,feedback}:TileControlSlots={})=><article className={`tile tile-${updating ? 'updating' : widget.state}`} data-tile-state={widget.state} aria-labelledby={titleId}>
    <header className="tile-header" tabIndex={0} onKeyDown={event=>{
      if(event.key==='Delete'&&event.target===event.currentTarget&&!readOnly&&onRemove){event.preventDefault();onRemove();}
    }}>
      <span className="tile-drag" aria-label="Drag tile">⠿</span>
      <h2 className="tile-title" id={titleId}>{shown.spec?.title ?? 'Result'}</h2>
      <div className="tile-view-controls">{view}</div>
      {(onSelect||chart||settings||menuItems||view)&&<TileMenu label="Widget menu">
        <div className="tile-compact-views">{view}</div>
        {onSelect&&<button type="button" data-tile-action onClick={()=>onSelect(shown)}>Ask about this widget</button>}
        {chart&&<button type="button" data-tile-action onClick={()=>setValuesOpen(true)}>Show values and sources</button>}
        {settings}{menuItems}
      </TileMenu>}
    </header>
    <div className="tile-control-feedback">{feedback}</div>
    {(!!missing || partial) && <div className="tile-badges">
      <span className="badge"><span aria-hidden="true">▧ </span>{missing?`Partial: ${missing} of ${cells.length} values missing`:'Partial coverage'}{missing&&partial?' · Some values cover only part of the group':''}</span>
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
          {entry.lastGood && <div className="status-actions"><button title={`Version ${entry.lastGood.version}`} onClick={() => setShowPrevious(!showPrevious)}>Last available result · {showPrevious ? 'Hide' : 'Show'}</button></div>}
          {entry.lastGood && showPrevious && <div className="previous-render">{render()}</div>}</div>
        : render()}
    </div>
    {caption&&<button type="button" className="tile-caption" aria-expanded={captionOpen} aria-label={`${captionOpen?'Collapse':'Expand'} chart caption`} onClick={()=>setCaptionOpen(!captionOpen)}>
      <span className="tile-caption-text">{caption.split(' ').map((word,index)=><React.Fragment key={index}><span>{word}</span>{' '}</React.Fragment>)}</span>
      <span className="tile-caption-action" aria-hidden="true">{captionOpen?'Less':'More'}</span>
    </button>}
    <footer className="tile-footer">
      <Provenance widget={shown} host={rendererHost}/>
      {chart?<button type="button" className="tile-chip" aria-label="Show values and sources" aria-expanded={valuesOpen} onClick={()=>setValuesOpen(!valuesOpen)}>{cells.length} value{cells.length===1?'':'s'}</button>
        :<span className="tile-chip">{cells.length} value{cells.length===1?'':'s'}</span>}
      <TileMenu label={`Version ${shown.version} actions`} trigger={<>History <span aria-hidden="true">⌄</span></>}>
        <p>Current version: {shown.version}</p>{historyItems??history}
      </TileMenu>
    </footer>
  </article>;
  return <TileContext.Provider value={{valuesOpen,setValuesOpen}}>{rendererHost?.controls&&!readOnly?rendererHost.controls(widget,content):content()}</TileContext.Provider>;
}
