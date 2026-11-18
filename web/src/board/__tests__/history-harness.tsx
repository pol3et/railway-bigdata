import React from 'react';
import {createRoot} from 'react-dom/client';
import {createBoardStore, type BoardStore} from '../store';
import {Workspace} from '../Workspace';
import {WidgetLink} from '../WidgetLink';
import {layoutRepository, reportRepository, request} from '../../reports/repository';
import {createRendererHost} from '../../widgets/host';
import {getThemeStore} from '../../design/theme-store';
import type {ReportHistorySnapshot} from '../../generated/contracts';
import type {Display} from '../../stream/types';

const root=createRoot(document.getElementById('root')!);
let store:BoardStore;
let reportId='';
let linkId='';
const displays=new Map<string,Display>();
async function load(){
  const snapshot=await request<ReportHistorySnapshot>(`/api/reports/${reportId}`);
  for(const message of snapshot.user_messages)store.getState().applyUserMessage({...message,runId:message.run_id});
  for(const item of snapshot.parts){
    store.getState().applyPart({...item.part,seq:item.seq},item.run_id);
    if(item.display)displays.set(item.run_id,{claims:item.display.claims.map(claim=>({...claim,segments:claim.segments.map(segment=>{
      if(segment.kind!=='value')return segment;
      const {cell,...rest}=segment;return {...rest,...('display' in cell?{cell}:{})};
    })}))});
  }
  await store.getState().loadLayout();
  linkId=snapshot.layout[0]?.item_id??linkId;
}
function Proof(){return <><div className="history-proof-actions">
  <span>Scripted course-data history check</span>
  <button onClick={()=>void request('/fixture/add','POST',{}).then(load).then(draw)}>Add results</button>
  {linkId&&<WidgetLink store={store} widgetId={linkId} title="Locate rail passengers"/>}
  </div><Workspace store={store} title="Rail passenger history" displayFor={run=>displays.get(run)} rendererHost={createRendererHost({onSelect:()=>{},onOpenMark:()=>{}})}/></>;}
function draw(){root.render(<Proof/>);}
(window as any).historyProof={
  async mount(id:string){reportId=id;store=createBoardStore({reportId:id,layoutRepository:layoutRepository(),historyRepository:reportRepository(),draftStorage:localStorage});await load();draw();},
  state:()=>({layout:store.getState().layout,head:store.getState().reportVersion,history:store.getState().history,
    activeRuns:store.getState().activeRuns,loading:store.getState().historyLoading,busy:store.getState().historyBusy,save:store.getState().saveState,error:store.getState().historyError}),
  theme:(theme:'light'|'dark')=>getThemeStore().setTheme(theme),
};
