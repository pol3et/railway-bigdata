import type {WidgetPart} from '../board/types';
import type {Segment} from './types';
import {markFor,selectionFor} from '../widgets/selection';

/** Locate only the pinned widget's matching cell. No matching by formatted number. */
export function boundMark(segment:Segment,widgets:WidgetPart[]) {
 if(segment.kind!=='value'||!segment.ref||typeof segment.ref!=='object')return undefined;
 const ref=segment.ref as Record<string,unknown>,rowId=ref.row_id??ref.rowId;
 if(typeof ref.handle!=='string'||typeof rowId!=='string'||typeof ref.column!=='string')return undefined;
 const column=ref.column;
 const hits=widgets.filter(w=>w.spec?.sources.some(s=>s.handle===ref.handle)).flatMap(widget=>widget.renderTables.main.filter(row=>row.row_id===rowId).map(row=>({widget,row})));
 if(hits.length!==1)return undefined;
 const {widget,row}=hits[0],cell=widget.cells[Number(row.values['_vw_cell_'+column])];
 if(!cell||!segment.cell||cell.value!==segment.cell.value||cell.unit_label!==segment.cell.unit_label)return undefined;
 try{return {selection:selectionFor(row,'cell',column),marks:widget.spec!.view.ir.layers.filter(layer=>['point','bar','line','text','cell'].includes(layer.mark)).map(layer=>markFor(row,layer.id,column))};}
 catch{return undefined;}
}
