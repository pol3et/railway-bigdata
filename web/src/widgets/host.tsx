'use client';
import React, {useEffect,useState,useSyncExternalStore} from 'react';
import type {ViewRendererProps} from '../generated/view-module';
import type { RendererHost, TileControlSlots } from '../board/types';
import type { Selection, SelectionMarkKey, StreamClientWidget, ViewThemeTokens, WidgetSpecView, WidgetInteractionInteraction } from '../generated/contracts';
import { registry } from './registry';
import { Controls, type ControlAction } from './Controls';
import { Empty, Failure, Skeleton } from './views';
import {markFor,selectionFor} from './selection';

export type HostOptions = {
  onSelect: (selection: Selection) => void; onOpenMark: (mark: SelectionMarkKey) => void;
  onEdit?: (action: ControlAction) => Promise<void>;
  onUndo?: (action: {widget_id:string;base_version:number;scope:'turn'|'call'})=>Promise<void>;
  interaction?: (widget:StreamClientWidget)=>Promise<WidgetInteractionInteraction>;
  busy?: ()=>boolean;
  allowedPresets?: (widget: StreamClientWidget) => WidgetSpecView['preset'][];
  highlight?: SelectionMarkKey[]; tokens?: ViewThemeTokens;
};
const noTokens: ViewThemeTokens = {};
const noHighlight: SelectionMarkKey[] = [];
export function createRendererHost(options: HostOptions): RendererHost & {setHighlight:(marks:SelectionMarkKey[])=>void} {
  let highlights=options.highlight??noHighlight;
  const listeners=new Set<()=>void>();
  const subscribe=(listener:()=>void)=>{listeners.add(listener);return ()=>{listeners.delete(listener);};};
  const snapshot=()=>highlights;
  function HighlightedView({Renderer,...props}:ViewRendererProps & {Renderer:React.ComponentType<ViewRendererProps>}) {
    const highlight=useSyncExternalStore(subscribe,snapshot,snapshot);
    return <Renderer {...props} highlight={highlight}/>;
  }
  return {
    setHighlight(marks){highlights=marks;listeners.forEach(listener=>listener());},
    supports: (preset, version = 1) => preset in registry && version === 1,
    skeleton: () => <Skeleton/>,
    render(widget, size) {
      if (widget.state === 'error') return <Failure message={widget.diagnostics.map(d => d.message).join(' ') || 'The stored result could not be loaded.'}/>;
      if (widget.state === 'empty') return <Empty/>;
      if (!widget.spec) return <Skeleton/>;
      const module = registry[widget.spec.view.preset];
      if (!module) return <Failure message="This view is not available in this build."/>;
      return <div className="vw-root"><HighlightedView Renderer={module.Renderer} ir={widget.spec.view.ir} tables={widget.renderTables} cells={widget.cells}
        size={size} tokens={options.tokens ?? noTokens} highlight={highlights}
        onSelect={options.onSelect} onOpenMark={options.onOpenMark}/></div>;
    },
    controls(widget, layout) {
      if (!widget.spec || !options.onEdit) return layout?.({}) ?? null;
      return <EditableControls key={widget.widgetId} widget={widget} options={options} layout={layout}/>;
    },
    sourceAction(widget,evidenceId) {
      const row=widget.renderTables.main.find(row=>row.evidence_ids.includes(evidenceId)||Object.entries(row.values).some(([key,index])=>
        key.startsWith('_vw_cell_')&&typeof index==='number'&&widget.cells[index]?.citations.some(c=>c.evidence_id===evidenceId)));
      if(!row)return;
      try {
        const field=typeof row.values._vw_column==='string'?row.values._vw_column:null;
        const selection=selectionFor(row,field?'cell':'row',field), mark=markFor(row,'main',field);
        return ()=>{options.onSelect(selection);options.onOpenMark(mark);};
      } catch {return;}
    },
  };
}

function EditableControls({widget,options,layout}:{widget:StreamClientWidget;options:HostOptions;layout?:(slots:TileControlSlots)=>React.ReactNode}){
 const [interaction,setInteraction]=useState<WidgetInteractionInteraction>();const [error,setError]=useState('');
 useEffect(()=>{let active=true;setInteraction(undefined);setError('');
  void options.interaction?.(widget).then(value=>{if(active&&value.version===widget.version)setInteraction(value);}).catch(()=>{if(active)setError('Controls are unavailable. Reopen the report to retry.');});
  return ()=>{active=false;};},[widget.widgetId,widget.version,options]);
 const spec=widget.spec!;const step=spec.steps.find(s=>s.op==='rescale'&&s.as===spec.view.slots.y);
 const base=spec.params.find(p=>p.binds.some(b=>b.field==='base_period'&&b.item_id===step?.id));
 return <>{error&&<span role="alert">{error}</span>}<Controls widgetId={widget.widgetId} version={widget.version} preset={spec.view.preset}
  allowedPresets={interaction?.allowed_presets??options.allowedPresets?.(widget)??[spec.view.preset]}
  basePeriod={typeof base?.value==='string'?base.value:undefined} basePeriods={interaction?.base_periods??[]}
  disabled={options.busy?.()||!!options.interaction&&!interaction} interaction={interaction}
  onEdit={options.onEdit!} onUndo={options.onUndo} layout={layout}/></>;
}
