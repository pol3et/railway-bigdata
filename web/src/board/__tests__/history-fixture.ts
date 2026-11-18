import type { ReportHistory, ReportHistorySnapshot, StreamWidget } from '../../generated/contracts';
import type { LayoutRepository, ReportLayoutPut, WidgetPart } from '../types';
import { ReportError, reportRepository } from '../../reports/repository';
import { widget } from './fixtures';

export const historyWidget = () => {
  const result = widget('w1'); result.spec!.title = 'Rail passengers'; return result;
};
export function wireWidget(w: WidgetPart): StreamWidget {
  return { widget_id:w.widgetId, version:w.version, slot_id:w.slotId, state:w.state, spec:w.spec,
    render_tables:w.renderTables, cells:w.cells, layout_hints:w.spec!.layout_hints, placement:null, diagnostics:[] };
}
export function historyFixture(initial = 1) {
  let head = 0;
  const snapshots = new Map<number, ReportHistorySnapshot>();
  const pointers = new Map<number, { undo:number[]; redo:number[] }>([[0,{undo:[],redo:[]}]]);
  const items: ReportHistory['items'] = [];
  const calls: { kind:string; body:any }[] = [];
  const empty: ReportHistorySnapshot = {schema_version:1,conversation_id:'c1',title:'Rail report',report_version:0,
    layout:[],widgets:[],parts:[],user_messages:[],feedback:[],cursors:{},active_run_ids:[],undo_to:null,redo_to:null};
  snapshots.set(0, empty);
  const snapshot = (version=head) => structuredClone(snapshots.get(version)!);
  const versions = ():ReportHistory => ({schema_version:1,head,undo_to:pointers.get(head)!.undo[0]??null,
    redo_to:pointers.get(head)!.redo[0]??null,items:structuredClone([...items].reverse())});
  function commit(board:ReportHistorySnapshot, origin:ReportHistory['items'][number]['origin'], note:string,
    reason:ReportHistory['items'][number]['reason'], stacks?:{undo:number[];redo:number[]}) {
    const parent=head; const old=pointers.get(head)!; head++;
    const next=stacks??{undo:[parent,...old.undo],redo:[]}; pointers.set(head,next);
    snapshots.set(head,{...structuredClone(board),report_version:head,undo_to:next.undo[0]??null,redo_to:next.redo[0]??null});
    items.push({version:head,parent_version:parent||null,origin,actor:origin==='chat'?'assistant':'person',actor_id:null,
      note,reason,created_at:new Date(Date.now()-1000).toISOString(),item_count:board.layout.length});
    return snapshot();
  }
  function add(w=historyWidget()) {
    const board=snapshot(); board.widgets=[wireWidget(w)];
    board.layout=[{item_id:w.widgetId,widget_version:w.version,col:0,row:0,width:6,height:4,breakpoint:'desktop'}];
    return commit(board,'chat','Added Rail passengers','assistant_edit');
  }
  const check=(expected:number)=>{if(expected!==head)throw new ReportError(409,{code:'STALE_HEAD',expected_head:expected,actual_head:head});};
  const history:Pick<ReturnType<typeof reportRepository>,'versions'|'preview'|'restore'|'removeWidget'>={
    versions:async()=>versions(), preview:async(_id,v)=>snapshot(v),
    removeWidget:async(_id,id,body)=>{calls.push({kind:'remove',body});check(body.expected_head);
      const board=snapshot();board.layout=board.layout.filter(i=>i.item_id!==id);board.widgets=board.widgets.filter(w=>w.widget_id!==id);
      return commit(board,'control','Removed Rail passengers','remove');},
    restore:async(_id,body)=>{calls.push({kind:'restore',body});check(body.expected_head!);
      const before=head, {undo,redo}=pointers.get(head)!;
      if(body.mode==='undo'&&undo[0]!==body.to_version||body.mode==='redo'&&redo[0]!==body.to_version)throw new ReportError(409);
      return commit(snapshot(body.to_version),body.mode,`Restored version ${body.to_version}`,'restore',body.mode==='undo'
        ?{undo:undo.slice(1),redo:[before,...redo]}:body.mode==='redo'?{undo:[before,...undo],redo:redo.slice(1)}:undefined);},
  };
  const layout:LayoutRepository={load:async()=>snapshot(),save:async(_id,body:ReportLayoutPut)=>{
    calls.push({kind:'layout',body});check(body.base_version);return commit({...snapshot(),layout:body.layout},'control','Rearranged','layout');}};
  if(initial)add();
  return {history,layout,calls,snapshot,versions,add,commit};
}
