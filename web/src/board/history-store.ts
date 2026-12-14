import type { ReportHistory, ReportHistorySnapshot } from '../generated/contracts';
import { clientWidget } from '../widgets/actions';
import type { reportRepository } from '../reports/repository';
import type { BoardState } from './store';
import type { WidgetEntry, LayoutItem } from './types';

export type HistoryRepository = Pick<ReturnType<typeof reportRepository>, 'versions'|'preview'|'restore'|'removeWidget'>;
type Mode = 'undo'|'redo'|'revert';
type Intent = {kind:'remove';widgetId:string;title:string;reduced:boolean} | {kind:'restore';mode:Mode;to:number;keyboard:boolean};
export type HistoryState = {
  history: ReportHistory | null;
  historyBusy: boolean; historyLoading: boolean; historyError: string; historyConflict: boolean;
  historyPreview: number | null; historySelected: number; historyAnnouncement: string;
  historyToast: {id:number;message:string;action:'Undo'|'Back'|'Forward';mode:'undo'|'redo'} | null;
  historyMotion: {name:'step-back'|'step-forward';before:Record<string,WidgetEntry>;layout:LayoutItem[];changed:string[]} | null;
  historyQuietWidgets: string[]; removingItem: string | null;
  loadHistory(board?:boolean):Promise<void>;
  previewReport(version:number):Promise<void>;
  backToLatest():Promise<void>;
  restore(mode:Mode,to?:number,keyboard?:boolean):Promise<void>;
  removeItem(id:string,reduced?:boolean):Promise<void>;
  restoreWidget(id:string):Promise<void>;
  retryHistory():Promise<void>;
  resolveHistoryConflict(choice:'theirs'|'mine'):Promise<void>;
  dismissHistoryToast():void;
};
export const changeVersions = (history:ReportHistory|null) => (history?.items??[])
  .filter(item=>!['undo','redo','revert'].includes(item.origin)).sort((a,b)=>b.version-a.version);
const signature = (snapshot:Pick<ReportHistorySnapshot,'layout'|'title'>) => JSON.stringify([snapshot.title,
  [...snapshot.layout].sort((a,b)=>a.item_id.localeCompare(b.item_id))]);

/** The server owns undo/redo stacks. Only board pins are replaced; chat stays live. */
export function createHistoryState(port: {
  reportId:string; repository?:HistoryRepository; get:()=>BoardState; set:(patch:Partial<BoardState>)=>void;
  flush:()=>Promise<void>; discard:()=>void; disposed:()=>boolean;
}): {state:HistoryState;dispose:()=>void} {
  const {get,set,repository,reportId}=port;
  let generation=0,reading=0,toastId=0;
  let retry:{intent:Intent;requestId:string;head:number}|undefined;
  const cache=new Map<number,ReportHistorySnapshot>();
  const delays=new Map<ReturnType<typeof setTimeout>,()=>void>();
  let motionTimer:ReturnType<typeof setTimeout>|undefined;
  const active=()=>Object.values(get().activeRuns).some(Boolean);
  const allowed=()=>!!repository&&!port.disposed()&&!get().historyBusy&&!active();
  const snapshot=async(version:number)=>{
    if(!cache.has(version))cache.set(version,await repository!.preview(reportId,version));
    return cache.get(version)!;
  };
  const selected=async(board:ReportHistorySnapshot,history:ReportHistory)=>{
    if(changeVersions(history).some(v=>v.version===board.report_version)||board.report_version===0)return board.report_version;
    // Restores are immutable receipts, hidden in the menu. Match their pinned state,
    // rather than interpreting human notes or inventing a local undo stack.
    for(const item of changeVersions(history))if(signature(await snapshot(item.version))===signature(board))return item.version;
    return 0;
  };
  const apply=(board:ReportHistorySnapshot,preserveSelection=false)=>{
    const widgets=Object.fromEntries(board.widgets.map(w=>[w.widget_id,{current:clientWidget(w)}]));
    const pin=get().selection;
    const selection=preserveSelection&&pin&&widgets[pin.widgetId]?.current.version===pin.version?pin:null;
    set({widgets,layout:board.layout.map(i=>({...i})),displayed:{},selection,historyQuietWidgets:Object.keys(widgets)});
  };
  const delay=(ms:number)=>new Promise<void>(resolve=>{
    const timer=setTimeout(()=>{delays.delete(timer);resolve();},ms);delays.set(timer,resolve);
  });
  const fail=(error:unknown)=>{
    if(port.disposed())return;
    const runActive=(error as {code?:string}).code==='RUN_ACTIVE';
    const conflict=!runActive&&((error as {status?:number}).status===409||get().saveState==='conflict');
    set({historyConflict:conflict,historyError:runActive?'Available when the answer finishes':conflict?'':"The change could not be saved. Try again.",removingItem:null});
  };
  async function perform(intent:Intent, reused?:typeof retry) {
    if(!allowed()||get().historyPreview!==null&&!(intent.kind==='restore'&&intent.mode==='revert'))return;
    generation++;set({historyBusy:true,historyLoading:false,historyError:'',historyConflict:false,removingItem:intent.kind==='remove'?intent.widgetId:null});
    const exited=intent.kind==='remove'&&!intent.reduced?delay(140):Promise.resolve();
    try {
      retry=reused??{intent,requestId:crypto.randomUUID(),head:get().reportVersion};
      await port.flush();
      if(port.disposed())return;
      const head=get().reportVersion;
      if(get().history?.head!==head)set({history:await repository!.versions(reportId)});
      // Flush may have written the pending rearrangement. Its pointers are now current.
      if(!reused&&intent.kind==='restore'&&intent.mode!=='revert'){
        const target=intent.mode==='undo'?get().history?.undo_to:get().history?.redo_to;
        if(target==null){retry=undefined;return;}
        intent={...intent,to:target};
      }
      if(!reused)retry={...retry,intent,head};
      const before=get().widgets,layout=get().layout;
      const target=intent.kind==='restore'?await snapshot(intent.to):undefined;
      const reply=intent.kind==='remove'
        ?await repository!.removeWidget(reportId,intent.widgetId,{client_request_id:retry.requestId,expected_head:retry.head})
        :await repository!.restore(reportId,{client_request_id:retry.requestId,expected_head:retry.head,to_version:intent.to,mode:intent.mode});
      await exited;
      if(port.disposed())return;
      retry=undefined;port.discard();cache.set(reply.report_version,reply);apply(reply);
      set({reportVersion:reply.report_version,saveState:'saved',historyPreview:null,removingItem:null});
      const history=await repository!.versions(reportId);
      if(port.disposed())return;
      const current=await selected(target??reply,history);
      if(port.disposed())return;
      set({history,historySelected:current});
      if(intent.kind==='remove'){
        set({historyToast:{id:++toastId,message:`Removed '${intent.title}'.`,action:'Undo',mode:'undo'}});
      }else{
        const note=changeVersions(history).find(v=>v.version===current)?.note??'Empty report';
        const direction=intent.mode==='undo'?'Back':intent.mode==='redo'?'Forward':'Restored';
        const announcement=`${direction} to version ${current}: ${note}`;
        set({historyAnnouncement:announcement,historyToast:{id:++toastId,message:announcement,action:intent.mode==='undo'?'Forward':'Back',mode:intent.mode==='undo'?'redo':'undo'}});
        if(!intent.keyboard&&intent.mode!=='revert'){
          const changed=[...new Set([...layout.map(i=>i.item_id),...reply.layout.map(i=>i.item_id)])].filter(id=>
            JSON.stringify(layout.find(i=>i.item_id===id))!==JSON.stringify(reply.layout.find(i=>i.item_id===id)));
          set({historyMotion:{name:intent.mode==='undo'?'step-back':'step-forward',before,layout,changed}});
          clearTimeout(motionTimer);motionTimer=setTimeout(()=>{if(!port.disposed())set({historyMotion:null});},160);
        }else set({historyMotion:null});
      }
    } catch(error){fail(error);} finally {if(!port.disposed())set({historyBusy:false,removingItem:null});}
  }
  return {state:{
    history:null,historyBusy:false,historyLoading:false,historyError:'',historyConflict:false,historyPreview:null,
    historySelected:0,historyAnnouncement:'',historyToast:null,historyMotion:null,historyQuietWidgets:[],removingItem:null,
    async loadHistory(board=false){
      if(!repository||port.disposed()||get().historyBusy)return;
      const request=generation,read=++reading;set({historyLoading:true});
      try{
        const history=await repository.versions(reportId);
        const head=board?await snapshot(history.head):undefined;
        const current=head?await selected(head,history):get().historySelected;
        if(port.disposed()||request!==generation||read!==reading||history.head<get().reportVersion)return;
        set({history,reportVersion:history.head,historyError:''});
        if(head&&get().historyPreview===null){apply(head,true);
          // Board versions are cached; run activity is not immutable. A failed
          // turn may keep the same board version. Never revive a run whose live
          // terminal/question receipt has already made it idle.
          const activeRuns={...get().activeRuns};
          for(const id of head.active_run_ids)activeRuns[id]??=true;
          set({historySelected:current,activeRuns});}
        else if(get().historyPreview===null&&changeVersions(history).some(v=>v.version===history.head))set({historySelected:history.head});
      }catch{if(!port.disposed()&&request===generation&&read===reading)set({historyError:'History could not be loaded. Try again.'});}
      finally{if(!port.disposed()&&request===generation&&read===reading)set({historyLoading:false});}
    },
    async previewReport(version){
      if(!allowed())return;
      const request=++generation;set({historyLoading:true,historyError:''});
      try{
        await port.flush();
        if(port.disposed()||request!==generation)return;
        set({historyLoading:true});
        const board=await snapshot(version);
        if(port.disposed()||request!==generation||active())return;
        apply(board);set({historyPreview:version,historyMotion:null});
      }catch{if(!port.disposed()&&request===generation)set({historyError:'This version could not be loaded. Try again.'});}
      finally{if(!port.disposed()&&request===generation)set({historyLoading:false});}
    },
    async backToLatest(){
      if(!repository||port.disposed())return;
      const request=++generation;set({historyBusy:true,historyLoading:true,historyError:''});
      try{
        const history=await repository.versions(reportId),board=await snapshot(history.head),current=await selected(board,history);
        if(port.disposed()||request!==generation)return;
        apply(board);set({history,historySelected:current,historyPreview:null,reportVersion:history.head,historyMotion:null});
      }catch{if(!port.disposed()&&request===generation)set({historyError:'The latest version could not be loaded. Try again.'});}
      finally{if(!port.disposed()&&request===generation)set({historyBusy:false,historyLoading:false});}
    },
    async restore(mode,to,keyboard=false){
      const target=to??(mode==='undo'?get().history?.undo_to:mode==='redo'?get().history?.redo_to:get().historyPreview);
      if(target==null)return;
      await perform({kind:'restore',mode,to:target,keyboard});
    },
    async removeItem(widgetId,reduced=false){
      if(!allowed()||!get().layout.some(i=>i.item_id===widgetId))return;
      const title=get().widgets[widgetId]?.current.spec?.title??'Result';
      if(!window.confirm(`Remove “${title}” from this report? Its saved data and previous report versions remain available. You can undo this removal.`))return;
      await perform({kind:'remove',widgetId,title,reduced});
    },
    async restoreWidget(id){
      if(!allowed()||get().historyPreview!==null)return;
      set({historyBusy:true,historyError:''});
      let target:number|undefined;
      try{
        const history=await repository!.versions(reportId);
        for(const item of history.items){if((await snapshot(item.version)).layout.some(i=>i.item_id===id)){target=item.version;break;}}
        if(target===undefined)throw new Error('No stored version contains this widget');
      }catch{if(!port.disposed())set({historyError:'This result could not be restored. Try again.'});}
      finally{if(!port.disposed())set({historyBusy:false});}
      if(target!==undefined)await get().restore('revert',target);
    },
    async retryHistory(){if(retry)await perform(retry.intent,retry);else if(get().historyPreview!==null)await get().backToLatest();else await get().loadHistory(true);},
    async resolveHistoryConflict(choice){
      if(!repository||!allowed())return;
      if(choice==='theirs'){retry=undefined;port.discard();set({historyConflict:false,historyError:'',saveState:'saved',historyPreview:null});await get().loadHistory(true);return;}
      try{
        const history=await repository.versions(reportId);if(port.disposed())return;
        set({history,reportVersion:history.head,historyConflict:false});
        if(retry){const intent=retry.intent;retry=undefined;
          if(get().saveState==='conflict'){get().applyDraft();await port.flush();}else port.discard();
          await perform(intent);}
        else{get().applyDraft();await port.flush();}
      }catch(error){fail(error);}
    },
    dismissHistoryToast(){set({historyToast:null});},
  },dispose(){generation++;clearTimeout(motionTimer);for(const [timer,resolve] of delays){clearTimeout(timer);resolve();}delays.clear();cache.clear();}};
}
