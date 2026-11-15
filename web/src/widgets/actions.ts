import type {StreamWidget,StreamClientWidget,WidgetInteractionReply,WidgetInteractionEditRequest,WidgetInteractionUndoRequest} from '../generated/contracts';

// Protocol-6 field adapter. Shared WidgetSpec/CellView objects remain canonical.
export function clientWidget(w:StreamWidget):StreamClientWidget{
 const h=w.layout_hints;
 return {widgetId:w.widget_id,version:w.version,slotId:w.slot_id,state:w.state,spec:w.spec,
  renderTables:w.render_tables,cells:w.cells,layoutHints:{minCols:h.min_cols,minRows:h.min_rows,prefCols:h.pref_cols,prefRows:h.pref_rows,
   aspect:h.aspect,compactPreset:h.compact_preset,compactBelowCols:h.compact_below_cols},
  placement:w.placement?{mode:w.placement.mode,anchorWidgetId:w.placement.anchor_widget_id}:null,
  diagnostics:w.diagnostics.map(d=>({code:d.code,message:d.message,rowIds:d.row_ids,affectedCount:d.affected_count,stepId:d.step_id}))};
}
export async function readInteraction(id:string,conversation:string,report:string):Promise<WidgetInteractionReply>{
 const response=await fetch(`/api/widgets/${id}?conversation_id=${conversation}&report_id=${report}`);
 if(!response.ok)throw new Error('The widget could not be read.');return response.json();
}
export async function mutateWidget(id:string,request:WidgetInteractionEditRequest|WidgetInteractionUndoRequest,undo=false):Promise<WidgetInteractionReply>{
 const response=await fetch(`/api/widgets/${id}/${undo?'undo':'edits'}`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(request)});
 const result=await response.json();
 if(typeof result.ok!=='boolean')throw new Error('The edit response was unavailable. Retry the same action.');
 return result;
}
