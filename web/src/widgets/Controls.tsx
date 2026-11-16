'use client';
import React, { useEffect, useRef, useState } from 'react';
import type { WidgetControlEdit, WidgetSpecView, WidgetInteractionInteraction } from '../generated/contracts';
import {UndoNotice} from './UndoNotice';
export type ControlAction = Pick<WidgetControlEdit, 'widget_id' | 'kind' | 'preset' | 'base_period'> & {base_version: number};
export type ControlsProps = {
  widgetId: string; version: number; preset: WidgetSpecView['preset']; allowedPresets: WidgetSpecView['preset'][];
  basePeriod?: string; basePeriods?: string[]; disabled?: boolean; interaction?: WidgetInteractionInteraction;
  onEdit: (action: ControlAction) => Promise<void>;
  onUndo?: (action: {widget_id: string; base_version: number; scope: 'turn' | 'call'}) => Promise<void>;
  undoScope?: 'turn' | 'call';
};
const labels = {key_number: 'Key number', line: 'Line', bar: 'Bar', table: 'Table', source_comparison: 'Source comparison'};
export function Controls(props: ControlsProps) {
  const [pending,setPending]=useState(false),[error,setError]=useState('');
  const [draft,setDraft]=useState<ControlAction>();const busy=useRef(false);const viewRef=useRef<HTMLSelectElement>(null),baseRef=useRef<HTMLSelectElement>(null);
  const restoreFocus=useRef<HTMLSelectElement|null>(null);
  useEffect(()=>{if(!pending&&restoreFocus.current){restoreFocus.current.focus();restoreFocus.current=null;}},[pending]);
  const focus=()=>{(draft?.kind==='base_period'?baseRef:viewRef).current?.focus();};
  useEffect(()=>{setDraft(undefined);setError('');},[props.widgetId,props.version]);
  async function send(action:()=>Promise<void>){
    if(busy.current||props.disabled)return;busy.current=true;setPending(true);setError('');
    try{await action();restoreFocus.current=(draft?.kind==='base_period'?baseRef:viewRef).current;setDraft(undefined);}catch(e){
      const message=e instanceof Error?e.message:'The edit could not be saved.';
      setError(/frozen contract/i.test(message)?(draft?.kind==='view'?'This view is not available for this widget.':'The edit could not be saved. Check the selected options.'):message);
    }
    finally{busy.current=false;setPending(false);}
  }
  const disabled=pending||props.disabled;
  return <div className="vw-controls" aria-busy={disabled}>
    <label>View <select ref={viewRef} aria-label="View" value={draft?.kind==='view'?draft.preset!:props.preset} disabled={disabled}
      onChange={e=>{setError('');setDraft(e.target.value===props.preset?undefined:{widget_id:props.widgetId,base_version:props.version,kind:'view',preset:e.target.value as WidgetSpecView['preset'],base_period:null});}}>
      {props.allowedPresets.map(preset=><option key={preset} value={preset}>{labels[preset]}</option>)}
    </select></label>
    {props.basePeriod&&<label>Base period <select ref={baseRef} aria-label="Base period" value={draft?.kind==='base_period'?draft.base_period!:props.basePeriod} disabled={disabled}
      onChange={e=>{setError('');setDraft(e.target.value===props.basePeriod?undefined:{widget_id:props.widgetId,base_version:props.version,kind:'base_period',preset:null,base_period:e.target.value});}}>
      {[...new Set([props.basePeriod,...(props.basePeriods??[])])].map(period=><option key={period}>{period}</option>)}
    </select></label>}
    {draft&&<><button type="button" disabled={disabled} onClick={()=>void send(()=>props.onEdit(draft))}>Apply</button>
      <button type="button" disabled={disabled} onClick={()=>{setDraft(undefined);setError('');focus();}}>Discard</button></>}
    {props.onUndo&&<UndoNotice undo={props.interaction?.undo} disabled={disabled} onUndo={scope=>send(()=>props.onUndo!({widget_id:props.widgetId,base_version:props.version,scope}))}/>}
    {pending&&<span role="status">Updating…</span>}{error&&<span role="alert">{error}</span>}
  </div>;
}
