'use client';
import React, {useEffect,useRef,useState} from 'react';
import type {WidgetControlEdit,WidgetSpecView,WidgetInteractionInteraction} from '../generated/contracts';
import type {TileControlSlots} from '../board/types';
import {UndoNotice} from './UndoNotice';
export type ControlAction = Pick<WidgetControlEdit,'widget_id'|'kind'|'preset'|'base_period'> & {base_version:number};
export type ControlsProps = {
  widgetId:string;version:number;preset:WidgetSpecView['preset'];allowedPresets:WidgetSpecView['preset'][];
  basePeriod?:string;basePeriods?:string[];disabled?:boolean;interaction?:WidgetInteractionInteraction;
  onEdit:(action:ControlAction)=>Promise<void>;
  onUndo?:(action:{widget_id:string;base_version:number;scope:'turn'|'call'})=>Promise<void>;
  undoScope?:'turn'|'call';layout?:(slots:TileControlSlots)=>React.ReactNode;
};
const labels={key_number:'Key number',line:'Line',bar:'Bar',table:'Table',source_comparison:'Source comparison'};
const paths={line:'M3 15l4-5 4 2 6-8',bar:'M4 16V10M10 16V4M16 16V7',table:'M3 4h14v12H3zM3 8h14M8 4v12',
  key_number:'M7 5l3-2v14M6 17h8',source_comparison:'M3 4h5v12H3zM12 4h5v12h-5z'};
export function Controls(props:ControlsProps) {
  const [pending,setPending]=useState(false),[error,setError]=useState(''),[draft,setDraft]=useState<string>();
  const busy=useRef(false),baseRef=useRef<HTMLSelectElement>(null),restoreFocus=useRef<HTMLElement|null>(null);
  useEffect(()=>{if(!pending&&restoreFocus.current){restoreFocus.current.focus();restoreFocus.current=null;}},[pending]);
  useEffect(()=>{setDraft(undefined);setError('');},[props.widgetId,props.version]);
  async function send(action:()=>Promise<void>,kind:'view'|'base_period'|'undo',trigger:HTMLElement|null) {
    if(busy.current||props.disabled)return;
    busy.current=true;setPending(true);setError('');
    try {await action();if(kind==='base_period')setDraft(undefined);}
    catch(e){const message=e instanceof Error?e.message:'The edit could not be saved.';
      setError(/frozen contract/i.test(message)?(kind==='view'?'This view is not available for this widget.':'The edit could not be saved. Check the selected options.'):message);}
    finally {restoreFocus.current=trigger;busy.current=false;setPending(false);}
  }
  const disabled=pending||props.disabled;
  const view=<div className="vw-view-switch" role="group" aria-label="View" aria-busy={pending}>
    {props.allowedPresets.map(preset=><button key={preset} type="button" aria-label={labels[preset]} title={labels[preset]}
      aria-pressed={props.preset===preset} disabled={disabled} onClick={event=>{
        if(preset!==props.preset)void send(()=>props.onEdit({widget_id:props.widgetId,base_version:props.version,kind:'view',preset,base_period:null}),'view',event.currentTarget);
      }}><svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[preset]}/></svg></button>)}
  </div>;
  const settings=props.basePeriod&&<div className="vw-controls vw-base-controls">
    <label>Base period <select ref={baseRef} aria-label="Base period" value={draft??props.basePeriod} disabled={disabled}
      onChange={e=>{setError('');setDraft(e.target.value===props.basePeriod?undefined:e.target.value);}}>
      {[...new Set([props.basePeriod,...(props.basePeriods??[])])].map(period=><option key={period}>{period}</option>)}
    </select></label>
    {draft&&<><button type="button" disabled={disabled} onClick={()=>void send(()=>props.onEdit({widget_id:props.widgetId,base_version:props.version,kind:'base_period',preset:null,base_period:draft}),'base_period',baseRef.current)}>Apply</button>
      <button type="button" disabled={disabled} onClick={()=>{setDraft(undefined);setError('');baseRef.current?.focus();}}>Discard</button></>}
  </div>;
  const history=props.onUndo&&<UndoNotice undo={props.interaction?.undo} disabled={disabled}
    onUndo={scope=>send(()=>props.onUndo!({widget_id:props.widgetId,base_version:props.version,scope}),'undo',document.activeElement as HTMLElement)}/>;
  const feedback=<>{pending&&<span className="vw-control-pending" aria-hidden="true">Updating…</span>}{error&&<span role="alert" className="vw-control-error">{error}</span>}</>;
  return props.layout?<>{props.layout({view,settings,history,feedback})}</>:<div className="vw-controls" aria-busy={disabled}>{view}{settings}{history}{feedback}</div>;
}
