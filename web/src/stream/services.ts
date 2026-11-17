import type {BoardStore} from '../board/store';
import {clientWidget,readInteraction,mutateWidget} from '../widgets/actions';
import type { WorkspaceServices } from '../board/WorkspaceProvider';
import type { ShellPart, UserMessage, WidgetPart } from '../board/types';
import type { Selection, SelectionMarkKey } from '../generated/contracts';
import { request } from '../reports/repository';
import type { FeedbackEvent } from '../generated/contracts';
import { newer } from '../reports/feedback';
import { layoutRepository } from '../reports/repository';
import { createRendererHost } from '../widgets/host';
import { readStream } from './transport';
import type { Display, Inspection, Segment, Snapshot } from './types';

async function json(url:string, payload?:unknown, signal?:AbortSignal){
  const response=await fetch(url,payload===undefined?{signal}:{signal,method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)});
  if(!response.ok)throw new Error(`Request failed (${response.status})`);
  return response.json();
}
export function createServices(inspect:(data:Inspection)=>void):WorkspaceServices{
  let board:BoardStore|undefined;
  const attempts=new Map<string,{id:string;hash:string}>();
  const reports=new Map<string,Snapshot>();
  const starts=new Map<string,{requestId:string;boot?:{report_id:string;conversation_id:string}}>();
  const pending=new Map<string,{client_request_id:string;message:{id:string;text:string}}>();
  const displays=new Map<string,Display>();const widgets=new Map<string,{widget:WidgetPart;run:string}>();
  const sourceRuns=new Map<string,string>();
  const sinks=new Map<string,{part:(p:ShellPart,r:string)=>void;user:(u:UserMessage)=>void;start:(run:string)=>void}>();
  const selections=new Map<string,Selection>();
  const webRequests=new Map<string,string>();
  async function webRequest(url:string,payload?:Record<string,unknown>){
    const response=await fetch(url,payload?{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)}:{});
    const data=await response.json();if(!response.ok)throw new Error(data.error?.message??'Web search unavailable.');return data;
  }
  function webIdentity(reportId:string,key:string){
    const report=reports.get(reportId);if(!report)throw new Error('Report unavailable');
    if(!webRequests.has(key))webRequests.set(key,crypto.randomUUID());
    return {conversation_id:report.conversation_id,report_id:reportId,client_request_id:webRequests.get(key)!};
  }
  let inspectionRequest=0;let inspectionAbort:AbortController|undefined;
  async function open(ids:string[],run:string,calculation?:unknown){
    const request=++inspectionRequest;inspectionAbort?.abort();const controller=new AbortController();inspectionAbort=controller;
    const values=await Promise.allSettled(ids.map(id=>json(`/api/evidence/${id}?run_id=${run}`,undefined,controller.signal)));
    if(request!==inspectionRequest||controller.signal.aborted)return;
    inspect({captures:values.flatMap(v=>v.status==='fulfilled'?v.value.captures:[]),calculation,
      documents:values.flatMap(v=>v.status==='fulfilled'?(v.value.documents??[]):[]),
      unavailableSources:values.filter(v=>v.status==='rejected').length});
  }
  function remember(part:ShellPart,run:string){
    if(part.type==='data-source')sourceRuns.set(part.data.evidenceId,run);
    if(part.type==='data-widget'&&part.data.version>=(widgets.get(part.data.widgetId)?.widget.version??0))widgets.set(part.data.widgetId,{widget:part.data,run});
  }
  async function submit(reportId:string,text:string,selected:Selection[]=[],answerTo:string|null=null){
    const report=reports.get(reportId);if(!report)throw new Error('Report unavailable');
    const key=JSON.stringify([reportId,text,selected,answerTo]);
    const attempt=pending.get(key)??{client_request_id:crypto.randomUUID(),message:{id:crypto.randomUUID(),text}};
    pending.set(key,attempt);const message=attempt.message;
    const response=await fetch('/api/chat',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({
      conversation_id:report.conversation_id,report_id:reportId,client_request_id:attempt.client_request_id,message,selection:selected,answer_to:answerTo})});
    if(!response.ok)throw new Error('Question unavailable');
    const run=response.headers.get('x-run-id');if(!run)throw new Error('Missing run');
    void response.body?.cancel();pending.delete(key);
    report.active_run_ids.push(run);report.cursors[run]=0;
    const user={...message,run_id:run};report.user_messages.push(user);
    sinks.get(reportId)?.user({...message,runId:run});sinks.get(reportId)?.start(run);
  }
  function mark(mark:SelectionMarkKey){
    const hit=widgets.get(mark.widget_id);
    if(!hit||hit.widget.version!==mark.version)return;
    const row=Object.values(hit.widget.renderTables).flat().find(r=>r.row_id===mark.row_id);
    if(row?.evidence_ids.length)void open(row.evidence_ids,hit.run);
  }
  async function change(action:{widget_id:string;base_version:number;kind?:'view'|'base_period';preset?:any;base_period?:string|null;scope?:'turn'|'call'}){
    if(!board)throw new Error('Report unavailable');const reportId=board.getState().reportId,report=reports.get(reportId)!;
    const key=JSON.stringify([reportId,action]);let attempt=attempts.get(key);
    if(!attempt){
      const current=await readInteraction(action.widget_id,report.conversation_id,reportId);
      if(!current.ok)throw new Error(current.error.message);
      if(current.widget.version!==action.base_version)throw new Error('The widget changed. Reload before editing.');
      attempt={id:crypto.randomUUID(),hash:current.interaction.render_hash};attempts.set(key,attempt);
    }
    const common={conversation_id:report.conversation_id,report_id:reportId,client_request_id:attempt.id,base_version:action.base_version,render_hash:attempt.hash};
    const reply=await mutateWidget(action.widget_id,action.scope?{...common,scope:action.scope}:{...common,kind:action.kind!,preset:action.preset??null,base_period:action.base_period??null},!!action.scope);
    attempts.delete(key);
    if(!reply.ok)throw new Error(reply.error.message+(reply.error.allowed_values.length?' Available: '+reply.error.allowed_values.join(', '):''));
    const next=clientWidget(reply.widget);board.getState().applyWidget(next);
    const previous=widgets.get(next.widgetId);if(previous&&next.version>=previous.widget.version)widgets.set(next.widgetId,{...previous,widget:next});
    selections.delete(next.widgetId);
  }
  const renderer=createRendererHost({onSelect:selection=>{selections.set(selection.widget_id,selection);board?.getState().select({widgetId:selection.widget_id,version:selection.version});},onOpenMark:mark,
    onEdit:change,onUndo:change,busy:()=>Object.values(board?.getState().activeRuns??{}).some(Boolean),
    interaction:async widget=>{if(!board)throw new Error('Report unavailable');const rid=board.getState().reportId,report=reports.get(rid)!;
      const reply=await readInteraction(widget.widgetId,report.conversation_id,rid);if(!reply.ok)throw new Error(reply.error.message);return reply.interaction;}});
  return {
    readOnly:false,
    async onReadWebSearch(reportId,offerId){
      const report=reports.get(reportId);if(!report)throw new Error('Report unavailable');
      return webRequest(`/api/web-search/offers/${offerId}?conversation_id=${report.conversation_id}&report_id=${reportId}`);
    },
    async onWebSearch(reportId,offerId,offerVersion){return webRequest('/api/web-search',{
      ...webIdentity(reportId,`search:${reportId}:${offerId}:${offerVersion}`),offer_id:offerId,offer_version:offerVersion});},
    async onKeepLead(reportId,leadId){return webRequest('/api/web-search/keep',{
      ...webIdentity(reportId,`keep:${reportId}:${leadId}`),lead_id:leadId});},
    feedbackFor:run=>[...reports.values()].flatMap(r=>r.feedback??[]).find(f=>f.run_id===run),
    async onFeedback(body){
      const reply=await request<FeedbackEvent>('/api/feedback','POST',body);
      const fresh=await request<Snapshot>(`/api/reports/${body.report_id}`);
      const report=reports.get(body.report_id);if(report)report.feedback=fresh.feedback;
      return newer(reply,fresh.feedback?.find(f=>f.run_id===body.run_id)??reply);
    },
    rendererHost:{...renderer,attach:store=>{board=store;for(const w of reports.get(store.getState().reportId)?.widgets??[])store.getState().applyWidget(clientWidget(w));return ()=>{if(board===store)board=undefined;};},render:(widget,size)=>renderer.render(widget,{width:Math.max(180,size.width-24),height:Math.max(140,Math.min(220,size.height-170))})},
    layoutRepository:layoutRepository(),
    async loadReport(reportId){const report:Snapshot=await json(`/api/reports/${reportId}`);reports.set(reportId,report);
      for(const p of report.parts){remember(p.part,p.run_id);if(p.display)displays.set(p.run_id,p.display);}
      for(const w of report.widgets??[]){const previous=widgets.get(w.widget_id);if(previous&&w.version>=previous.widget.version)widgets.set(w.widget_id,{...previous,widget:clientWidget(w)});}
      return {title:report.title,parts:report.parts.map(p=>({part:{...p.part,seq:p.seq},runId:p.run_id})),userMessages:report.user_messages.map(m=>({id:m.id,text:m.text,runId:m.run_id})),cursors:report.cursors};},
    async startReport(question){const start=starts.get(question)??{requestId:crypto.randomUUID()};starts.set(question,start);
      const boot=start.boot??await json('/api/conversations',{client_request_id:start.requestId,title:question.slice(0,120)});start.boot=boot;
      reports.set(boot.report_id,{report_version:0,layout:[],feedback:[],title:question,conversation_id:boot.conversation_id,user_messages:[],parts:[],cursors:{},active_run_ids:[]});
      await submit(boot.report_id,question);starts.delete(question);return boot.report_id;},
    subscribe(reportId,receive,receiveUserMessage){
      const report=reports.get(reportId)!;const controller=new AbortController();const following=new Set<string>();
      async function follow(run:string){
        if(following.has(run))return;following.add(run);
        let ended=false;
        while(!controller.signal.aborted&&!ended){
          try{
            const response=await fetch(`/api/runs/${run}/events?after_seq=${report.cursors[run]??0}`,{signal:controller.signal});
            await readStream(response,report.cursors[run]??0,async(part,seq)=>{
              if(part.type==='data-answer')displays.set(run,await json(`/api/runs/${run}/display`));
              remember(part,run);receive({...part,seq},run);
              if(part.type==='data-run')ended=true;
            },seq=>{report.cursors[run]=seq;});
          }catch{if(!controller.signal.aborted)await new Promise(r=>setTimeout(r,500));}
        }
      }
      sinks.set(reportId,{part:receive,user:receiveUserMessage,start:run=>void follow(run)});
      report.active_run_ids.forEach(run=>void follow(run));
      return ()=>{controller.abort();sinks.delete(reportId);};
    },
    async onSend(req){const selected=req.selection.map(s=>{
      const hit=widgets.get(s.widgetId);if(!hit||hit.widget.version!==s.version)throw new Error('Stale selection');
      const selection=selections.get(s.widgetId);
      return selection??{kind:'widget' as const,widget_id:s.widgetId,version:s.version,render_hash:String(hit.widget.renderTables.main[0]?.values._vw_render_hash ?? ''),row_ids:[],keys:{},column:null,range:null,passage_id:null,char_span:null};
    });await submit(req.reportId,req.text,selected);},
    async onAnswer(req){if(!board)throw new Error('Report unavailable');await submit(board.getState().reportId,req.answerTo.choiceId,[],req.answerTo.questionId);},
    displayFor:run=>displays.get(run),
    onEvidence:(id,run)=>{const selected=run??sourceRuns.get(id);if(selected)void open([id],selected);},
    onBoundValue:(segment,run)=>{if(segment.evidence_ids?.length)void open(segment.evidence_ids,run,segment.calculation);},
    async onStop(run){await json(`/api/runs/${run}/cancel`,{});},
    async onRetry(run,reportId){const previous=reports.get(reportId)?.user_messages.find(m=>m.run_id===run);if(previous)await submit(reportId,previous.text);},
  };
}
